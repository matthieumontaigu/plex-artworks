import unittest
from unittest.mock import Mock, call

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
