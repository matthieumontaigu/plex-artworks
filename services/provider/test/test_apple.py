import unittest
from unittest.mock import Mock, call, patch

import requests

from client.apple_tv.item import AppleTVItem
from client.search import SearchUsage
from services.provider.apple import AppleProvider
from utils.parsing import parse_html

URL = "https://tv.apple.com/us/movie/example/umc.cmc.example"
CREW_URL = "https://tv.apple.com/us/collection/movies/uts.col.movies_of_person?ctx_person=umc.cpc.director"
TITLE_PAGE = """<script id="schema:movie" type="application/ld+json">
{"@type":"Movie", "name":"Example", "datePublished":"2024-01-01",
 "director":[{"name":"Jane Doe"},{"name":"John Doe"}]}
</script>
<a class="person-lockup" href="https://tv.apple.com/us/person/example/umc.cpc.director"></a>
<picture class="picture"><source srcset="https://example.com/200x100.png 1x"></picture>
"""
CREW_PAGE = """<a href="/us/movie/example/umc.cmc.example"><picture>
<source srcset="https://example.com/300x400.jpg 1x"></picture></a>"""


class TestAppleProvider(unittest.TestCase):
    @patch("services.provider.apple.get_request")
    def test_enrichment_decodes_raw_utf8_even_with_wrong_response_encoding(self, request):
        response = requests.Response()
        response.encoding = "ISO-8859-1"
        response._content = (TITLE_PAGE.replace("Example", "À voix basse — 東京")
                             .replace("Jane Doe", "Michaël Cohen").encode("utf-8"))
        request.return_value = response

        item = AppleProvider().enrich(AppleTVItem(URL), SearchUsage())

        self.assertEqual(item.title, "À voix basse — 東京")
        self.assertEqual(item.directors, ("Michaël Cohen", "John Doe"))

    def test_title_and_crew_fetches_share_interval_and_jitter(self):
        now = 0.0
        fetches = []

        def sleep(delay):
            nonlocal now
            now += delay

        def fetch(url):
            fetches.append((url, now))
            return parse_html(CREW_PAGE if url == CREW_URL else TITLE_PAGE)

        provider = AppleProvider(fetch, min_interval_s=1.0, jitter_s=0.5)
        item = AppleTVItem(URL)
        usage = SearchUsage()
        other_url = URL.replace("/us/", "/fr/")
        with (
            patch("services.provider.apple.time.monotonic", side_effect=lambda: now),
            patch("services.provider.apple.time.sleep", side_effect=sleep) as sleeper,
            patch("services.provider.apple.random.uniform", return_value=0.25) as uniform,
        ):
            provider.enrich(item, usage)
            provider.get_artworks(item, usage)
            provider.get_artworks(item, usage)
            now += 0.5
            provider.enrich(AppleTVItem(other_url), SearchUsage())
            now += 5.0
            provider.enrich(AppleTVItem(URL), SearchUsage())

        self.assertEqual(fetches, [
            (URL, 0.0), (CREW_URL, 1.25), (other_url, 2.5), (URL, 7.5),
        ])
        self.assertEqual(sleeper.call_args_list, [call(1.25), call(0.75)])
        self.assertEqual(uniform.call_args_list, [call(0.0, 0.5)] * 3)
        self.assertEqual((usage.apple_title_pages, usage.apple_crew_pages), (1, 1))

    def test_failed_fetch_still_counts_toward_the_minimum_interval(self):
        fetch = Mock(side_effect=requests.Timeout)
        usage = SearchUsage()
        provider = AppleProvider(fetch, min_interval_s=1.0)
        with (
            patch("services.provider.apple.time.monotonic", side_effect=[0.0, 0.25, 1.0]),
            patch("services.provider.apple.time.sleep") as sleeper,
            patch("services.provider.apple.random.uniform") as uniform,
        ):
            provider.enrich(AppleTVItem(URL), usage)
            provider.enrich(AppleTVItem(URL), usage)

        sleeper.assert_called_once_with(0.75)
        uniform.assert_not_called()
        self.assertEqual(usage.apple_title_pages, 2)

    def test_metadata_and_individual_artwork_slots_share_one_title_page(self):
        fetch = Mock(side_effect=[parse_html(TITLE_PAGE), parse_html(CREW_PAGE)])
        usage = SearchUsage()
        provider = AppleProvider(fetch)
        item = AppleTVItem(URL + "?l=es&ctx_at=1")

        self.assertIs(provider.enrich(item, usage), item)
        self.assertIsNotNone(item.page)
        self.assertEqual(item.attributes["name"], "Example")
        self.assertEqual(item.directors, ("Jane Doe", "John Doe"))
        self.assertEqual(item.release_year, 2024)
        self.assertIs(provider.enrich(item, usage), item)
        self.assertEqual(
            provider.get_artworks(item, usage),
            {
                "logo": "https://example.com/2400x900.png", "background": None,
                "poster": "https://example.com/2000x0w.jpg",
            },
        )
        self.assertIsNone(item.page)
        self.assertEqual(item.attributes["name"], "Example")
        self.assertIs(provider.get_artworks(item, usage), item.artworks)
        self.assertEqual(fetch.call_args_list, [call(URL + "?l=es"), call(CREW_URL)])
        self.assertEqual((usage.apple_title_pages, usage.apple_crew_pages), (1, 1))

    def test_page_is_scoped_to_item_and_keeps_country_and_language(self):
        fetch = Mock(return_value=parse_html(TITLE_PAGE))
        provider = AppleProvider(fetch)
        usage = SearchUsage()
        urls = (URL, URL + "?l=es", URL.replace("/us/", "/fr/"), URL)
        for url in urls:
            provider.enrich(AppleTVItem(url), usage)
        self.assertEqual(fetch.call_args_list, [call(url) for url in urls])

    def test_failed_title_page_is_counted_once_and_reported(self):
        fetch = Mock(side_effect=requests.Timeout)
        usage = SearchUsage()
        provider = AppleProvider(fetch)
        item = AppleTVItem(URL)
        self.assertIsNone(provider.enrich(item, usage))
        self.assertIsNone(provider.enrich(item, usage))
        self.assertEqual(provider.get_artworks(item, usage), {
            "poster": None, "background": None, "logo": None,
        })
        fetch.assert_called_once_with(URL)
        self.assertEqual(usage.apple_title_pages, 1)
        self.assertIn("Timeout", usage.errors[0])
