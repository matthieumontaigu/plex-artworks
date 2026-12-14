import json
import unittest
from dataclasses import replace
from unittest.mock import ANY, Mock, call, patch

import requests

from client.apple_tv.scoring import AppleTVScorer
from client.brave.search import BraveSearchEngine
from client.google.agent_search import AgentSearchEngine
from client.search import SearchUsage
from models.artworks import ARTWORK_SLOTS
from models.target import Target
from services.artworks.retriever import ArtworksRetriever
from services.provider.apple import AppleProvider
from utils.parsing import parse_html

FR = "https://tv.apple.com/fr/movie/exemple/umc.cmc.example"
US = "https://tv.apple.com/us/movie/example/umc.cmc.example"
GB = "https://tv.apple.com/gb/movie/example/umc.cmc.example"
REMAKE = FR.replace("cmc.example", "cmc.remake")
QUERIED = Target({"fr":"Exemple", "us":"Example", "gb":"Example"}, ["Jane Doe"], 2024, "fr", "movie")


def response(payload, status=200):
    result = requests.Response()
    result.status_code = status
    result.url = "https://example.com"
    result._content = json.dumps(payload).encode()
    return result


def agent_response(*hits):
    return response({"results": [
        {"document": {"derivedStructData": {"link": url, "title": title}}}
        for url, title in hits
    ]})


def brave_hit(url, title, *, release="Jan 01, 2024", directors=("Jane Doe",)):
    return {"url": url, "movie": {
        "name": title, "release": release, "directors": [{"name": name} for name in directors],
    }}


def title_page(title, *, logo=True, year=2024):
    logo_markup = '<picture class="picture"><source srcset="https://example.com/logo.png 1x"></picture>' if logo else ''
    metadata = json.dumps({
        "@type":"Movie", "name":title,"datePublished":str(year),"director":{"name":"Jane Doe"},
    })
    return parse_html(f"""
        <script id="schema:movie" type="application/ld+json">{metadata}</script>
        <a class="person-lockup" href="https://tv.apple.com/fr/person/jane/umc.cpc.jane"></a>
        <picture class="svelte"><source srcset="https://example.com/bg.jpg 1x"></picture>
        {logo_markup}
    """)


class SearchTest(unittest.TestCase):
    def setUp(self):
        self.scorer = AppleTVScorer()
        self.session = Mock(spec=requests.Session)
        self.brave = BraveSearchEngine(
            "brave-key", {"fr":10,"us":3,"gb":2}, self.scorer,
            session=self.session, min_interval_s=0,
        )
        self.agent = AgentSearchEngine(
            "agent-key", "project", "app", self.scorer, session=self.session, min_interval_s=0,
        )

    def test_brave_uses_one_query_with_no_apple_fetch_and_returns_all_storefronts(self):
        self.session.get.return_value = response({"web": {"results": [
            brave_hit(US, "Example"),
            brave_hit(REMAKE, "Exemple", release="Jan 01, 1991"),
            brave_hit(FR + "?ctx_at=1", "Exemple", directors=("Other", "Jane Doe")),
            brave_hit(GB, "Example", release=None, directors=()),
        ]}})
        fetch = Mock()
        usage = SearchUsage()
        matches = self.brave.query(QUERIED, usage, apple_provider=AppleProvider(fetch))

        self.assertEqual(list(matches), ["fr", "us", "gb"])
        self.assertEqual(matches["fr"].url, FR)
        self.assertEqual(matches["us"].url, US)
        self.assertIsNone(matches["fr"].artworks)
        self.assertIsNone(matches["gb"])
        self.assertEqual(dict(usage.queries), {"brave": 1})
        self.assertEqual(dict(usage.attempts), {"brave": 1})
        self.assertEqual(usage.apple_title_pages, 0)
        fetch.assert_not_called()
        params = self.session.get.call_args.kwargs["params"]
        self.assertEqual(params["q"], '"Exemple" OR "Example"')
        self.assertEqual(params["country"], "FR")
        self.assertEqual(params["goggles"].splitlines(), [
            "|https://tv.apple.com/fr/movie/$boost=10",
            "|https://tv.apple.com/us/movie/$boost=3",
            "|https://tv.apple.com/gb/movie/$boost=2", "$discard",
        ])

    @patch("services.provider.apple.get_poster_url", side_effect=["fr-poster", "us-poster"])
    def test_agent_stops_after_lower_storefront_completes_artwork(self, poster):
        self.session.post.side_effect = [
            agent_response(
                (REMAKE, "Exemple"), (FR, "Exemple"), (FR + "?l=en", "Exemple")
            ),
            agent_response((US, "Example - \u200eApple TV")),
        ]
        fetch = Mock(side_effect=[
            title_page("Exemple", year=1991), title_page("Exemple", logo=False), title_page("Example"),
        ])
        usage = SearchUsage()
        retriever = ArtworksRetriever(AppleProvider(fetch), Mock(), ["fr", "us", "gb"], self.agent)
        artworks, matches = retriever.retrieve_target(QUERIED, usage)

        self.assertEqual(list(matches), ["fr", "us"])
        self.assertEqual(matches["fr"].url, FR)
        self.assertEqual(set(matches["us"].artworks), set(ARTWORK_SLOTS))
        self.assertEqual(matches["us"].artworks["poster"], "us-poster")
        self.assertEqual(artworks["poster"]["url"], "fr-poster")
        self.assertEqual(artworks["logo"]["country"], "us")
        self.assertEqual(matches["fr"].attributes["name"], "Exemple")
        self.assertIsNone(matches["fr"].page)
        self.assertIsNone(matches["us"].page)
        self.assertEqual(poster.call_count, 2)
        self.assertEqual(fetch.call_args_list, [call(REMAKE), call(FR), call(US)])
        self.assertEqual(usage.apple_title_pages, 3)
        self.assertEqual(dict(usage.queries), {"agent_search": 2})
        self.assertEqual([
            (entry.kwargs["json"]["query"], entry.kwargs["json"]["filter"])
            for entry in self.session.post.call_args_list
        ], [("Exemple",'siteSearch:"https://tv.apple.com/fr/movie"'),
              ("Example",'siteSearch:"https://tv.apple.com/us/movie"')])

    @patch("services.provider.apple.get_poster_url", return_value="poster")
    def test_real_engine_order_finishes_agent_pass_before_brave_targets_france(self, poster):
        self.session.post.side_effect = [agent_response(), agent_response((US, "Example"))]
        self.session.get.return_value = response({"web":{"results":[
            brave_hit(US, "Example"), brave_hit(FR, "Exemple"),
        ]}})
        fetch = Mock(side_effect=[title_page("Example"), title_page("Exemple")])
        usage = SearchUsage()
        retriever = ArtworksRetriever(
            AppleProvider(fetch), Mock(), ["fr", "us", "gb"], self.agent,
            secondary_search=self.brave,
        )
        artworks, matches = retriever.retrieve_target(QUERIED, usage)

        self.assertEqual([entry[0] for entry in self.session.mock_calls], ["post", "post", "get"])
        params = self.session.get.call_args.kwargs["params"]
        self.assertEqual(params["q"], '"Exemple"')
        self.assertEqual(params["goggles"], "|https://tv.apple.com/fr/movie/$boost=10\n$discard")
        self.assertEqual(artworks["poster"]["country"], "fr")
        self.assertEqual(set(matches), {"fr", "us"})
        self.assertEqual(dict(usage.queries), {"agent_search": 2, "brave": 1})
        self.assertEqual(fetch.call_args_list, [call(US), call(FR)])

    @patch("client.search.time.sleep")
    def test_retries_count_as_attempts_and_failure_is_not_a_miss(self, sleep):
        self.session.post.side_effect = [response({}, 429), response({}, 403)]
        usage = SearchUsage()
        result = self.agent.query(QUERIED.for_country("fr"), usage, apple_provider=AppleProvider())
        self.assertEqual(result, {})
        self.assertEqual(dict(usage.queries), {"agent_search": 1})
        self.assertEqual(dict(usage.attempts), {"agent_search": 2})
        self.assertEqual(usage.errors, ["agent_search (fr): HTTP 403"])

    def test_invalid_result_lists_are_reported_as_errors(self):
        self.session.get.return_value = response({"web": {"results": "invalid"}})
        self.session.post.return_value = response({"results": {"unexpected": True}})
        for engine in (self.brave, self.agent):
            with self.subTest(engine=engine.name):
                usage = SearchUsage()
                fetch = Mock()
                matches = engine.query(
                    QUERIED.for_country("fr"), usage, apple_provider=AppleProvider(fetch)
                )
                self.assertEqual(matches, {})
                self.assertEqual(len(usage.errors), 1)
                fetch.assert_not_called()

    def test_brave_does_not_fetch_apple_to_rescue_a_different_title(self):
        self.session.get.return_value = response({"web":{"results":[
            brave_hit(US + "?l=es", "Película"),
        ]}})
        fetch = Mock(return_value=title_page("Example"))
        usage = SearchUsage()
        matches = self.brave.query(QUERIED.for_country("us"), usage, apple_provider=AppleProvider(fetch))
        self.assertIsNone(matches["us"])
        fetch.assert_not_called()

    @patch("services.provider.apple.get_poster_url", return_value="poster")
    def test_agent_scores_only_first_three_distinct_exact_titles_in_search_order(self, poster):
        second = FR.replace("cmc.example", "cmc.alternative")
        third = FR.replace("cmc.example", "cmc.third")
        fourth = FR.replace("cmc.example", "cmc.fourth")
        self.session.post.return_value = agent_response(
            (REMAKE, "Exemple 2 - Apple TV"),
            (FR, None),
            (f"[Apple TV]({FR}?l=en&ctx_at=1)", "\u200eExemple - Apple TV"),
            (second, "Exemple"),
            (FR, "Exemple"),
            (FR.replace("/exemple/", "/example/") + "?l=fr", "Exemple"),
            (third, "Exemple"),
            (fourth, "Exemple"),
        )
        fetch = Mock(side_effect=[
            title_page("Exemples", year=2022),
            title_page("Exemple", year=2022),
            title_page("Exemple", year=2022),
        ])
        usage = SearchUsage()
        matches = self.agent.query(QUERIED.for_country("fr"), usage, apple_provider=AppleProvider(fetch))
        self.assertEqual(matches["fr"].url, second)
        self.assertEqual(fetch.call_args_list, [call(FR), call(second), call(third)])
        self.assertEqual(usage.apple_title_pages, 3)

    @patch("services.provider.apple.get_poster_url", return_value="poster")
    def test_agent_stops_at_the_first_strong_score_with_or_without_directors(self, poster):
        self.session.post.return_value = agent_response((FR, "Exemple"), (REMAKE, "Exemple"))
        target = QUERIED.for_country("fr")
        for directors in (target.directors, []):
            with self.subTest(directors=directors):
                fetch = Mock(return_value=title_page("Exemple"))
                usage = SearchUsage()
                matches = self.agent.query(
                    replace(target, directors=directors), usage, apple_provider=AppleProvider(fetch)
                )
                self.assertEqual(matches["fr"].url, FR)
                fetch.assert_called_once_with(FR)
                self.assertEqual(usage.apple_title_pages, 1)

    @patch("services.provider.apple.get_poster_url", return_value="poster")
    def test_agent_scores_each_page_before_fetching_the_next(self, poster):
        third = FR.replace("cmc.example", "cmc.third")
        self.session.post.return_value = agent_response(
            (FR, "Exemple"), (REMAKE, "Exemple"), (third, "EXEMPLE")
        )
        target = QUERIED.for_country("fr")
        usage = SearchUsage()
        fetch = Mock(side_effect=[title_page("Exemple", year=2022), title_page("Exemple")])
        operations = Mock()
        operations.attach_mock(fetch, "fetch")
        with (
            patch.object(self.scorer, "compute", wraps=self.scorer.compute) as score,
            self.assertLogs("client.google.agent_search", level="DEBUG") as logs,
        ):
            operations.attach_mock(score, "score")
            matches = self.agent.query(target, usage, apple_provider=AppleProvider(fetch))

        self.assertEqual(matches["fr"].url, REMAKE)
        self.assertEqual(operations.mock_calls, [
            call.fetch(FR), call.score(ANY, target, "fr"),
            call.fetch(REMAKE), call.score(ANY, target, "fr"),
        ])
        self.assertEqual([entry.args[0].url for entry in score.call_args_list], [FR, REMAKE])
        self.assertEqual(usage.apple_title_pages, 2)
        self.assertEqual([record.getMessage() for record in logs.records], [
            "Found candidate title='Exemple' country=fr",
            "Found candidate title='Exemple' country=fr",
            "Found candidate title='EXEMPLE' country=fr",
            "Enriched candidate title='Exemple' year=2022 directors=('Jane Doe',) country=fr",
            "Enriched candidate title='Exemple' year=2024 directors=('Jane Doe',) country=fr",
            "Best match title='Exemple' year=2024 directors=('Jane Doe',) country=fr",
        ])
        self.assertEqual(logs.records[-1].levelname, "INFO")
