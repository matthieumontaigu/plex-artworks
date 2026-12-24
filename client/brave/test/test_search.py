import json
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import requests

from client.apple_tv.scoring import AppleTVScorer
from client.brave.parser import parse_brave_item
from client.brave.search import BraveSearchEngine
from client.search import SearchUsage
from models.target import Target
from services.artworks.retriever import ArtworksRetriever
from services.provider.apple import AppleProvider
from utils.parsing import parse_html


FIXTURE = Path(__file__).with_name("fixtures") / "masters_of_the_universe_response.txt"
MOVIE_URL = "https://tv.apple.com/us/movie/masters-of-the-universe/umc.cmc.3uk5t0cl12ftu03kv47z7jhf3"
TARGET = Target(
    {"fr": "Les Maîtres de l’univers", "us": "Masters of the Universe"},
    ["Travis Knight"],
    2026,
    "fr",
    "movie",
)


class TestBraveSearch(unittest.TestCase):
    def setUp(self):
        self.sample = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.session = Mock(spec=requests.Session)
        self.response = self.session.get.return_value
        self.response.status_code = 200
        self.response.json.return_value = {"web": {"results": [self.sample]}}
        self.engine = BraveSearchEngine(
            "test-key", {"fr": 10, "us": 3}, AppleTVScorer(),
            session=self.session, min_interval_s=0,
        )

    def test_parses_movie_metadata_from_sample(self):
        item = parse_brave_item(self.sample)

        self.assertIsNotNone(item)
        self.assertEqual(item.url, MOVIE_URL)
        self.assertEqual(item.title, "Masters of the Universe")
        self.assertEqual(item.release_year, 2026)
        self.assertEqual(item.directors, ("Travis Knight",))

    def test_returns_us_match_for_french_first_query_without_fetching_apple(self):
        provider = Mock(spec=AppleProvider)
        usage = SearchUsage()

        matches = self.engine.query(TARGET, usage, apple_provider=provider)

        self.assertEqual(list(matches), ["fr", "us"])
        self.assertIsNone(matches["fr"])
        self.assertEqual(matches["us"].url, MOVIE_URL)
        self.assertIsNone(matches["us"].artworks)
        self.assertEqual(usage.queries["brave"], 1)
        self.assertEqual(usage.attempts["brave"], 1)
        self.assertEqual(usage.apple_title_pages, 0)
        self.assertEqual(usage.errors, [])
        self.assertEqual(provider.mock_calls, [])
        self.session.get.assert_called_once()
        params = self.session.get.call_args.kwargs["params"]
        self.assertEqual(params["country"], "FR")
        self.assertEqual(params["q"], '"Les Maitres de l’univers" OR "Masters of the Universe"')

    def test_strips_query_accents_before_deduplicating_titles(self):
        target = replace(TARGET, localized_titles={
            "fr": "La Bataille de Gaulle : L’Âge de fer",
            "us": "De Gaulle: Résistance",
            "gb": "De Gaulle: Resistance",
        })
        engine = BraveSearchEngine(
            "test-key", {"fr": 10, "us": 3, "gb": 2}, AppleTVScorer(), session=self.session,
        )

        engine.query(target)

        self.session.get.assert_called_once()
        self.assertEqual(
            self.session.get.call_args.kwargs["params"]["q"],
            '"La Bataille de Gaulle : L’Age de fer" OR "De Gaulle: Resistance"',
        )
        self.assertEqual(target.localized_titles["fr"], "La Bataille de Gaulle : L’Âge de fer")

    def test_fetches_and_retains_us_match_without_spanish_override(self):
        url = "https://tv.apple.com/us/movie/the-weight/umc.cmc.1tcg4kjcm3liehzk4et1sh7lp"
        movie = {
            "title": "Les Contrebandiers", "metadata_country": "fr",
            "year": 2026, "director": ["Padraic McKinley"],
        }
        self.response.json.return_value = {"web": {"results": [{
            "url": url + "?l=es",
            "movie": {
                "name": "The Weight", "release": "2026",
                "directors": [{"name": "Padraic McKinley"}],
            },
        }]}}
        localizer = Mock()
        localizer.get_localized_titles.return_value = {"fr": movie["title"], "us": "The Weight"}
        fetch = Mock(return_value=parse_html("<html></html>"))
        retriever = ArtworksRetriever(AppleProvider(fetch), localizer, ["fr", "us"], self.engine)

        _, _, retained_url = retriever.retrieve(movie)

        fetch.assert_called_once_with(url)
        self.assertEqual(retained_url, url)

    def test_preserves_punctuation_while_stripping_query_accents(self):
        self.assertEqual(self.engine._build_query(["Ça… (déjà-vu)"]), '"Ca… (deja-vu)"')

    def test_rejects_a_same_title_match_for_a_different_release_or_director(self):
        for target in (replace(TARGET, year=1987), replace(TARGET, directors=["Gary Goddard"])):
            with self.subTest(target=target):
                matches = self.engine.query(target)

                self.assertEqual(matches, {"fr": None, "us": None})

    def test_does_not_use_web_page_date_as_movie_release(self):
        del self.sample["movie"]["release"]
        item = parse_brave_item(self.sample)

        self.assertIsNone(item.release_year)
        self.assertEqual(item.directors, ("Travis Knight",))

    def test_logs_candidates_in_response_order_before_storefront_grouping(self):
        french = {
            **self.sample,
            "url": MOVIE_URL.replace("/us/", "/fr/"),
            "movie": {**self.sample["movie"], "name": TARGET.localized_titles["fr"]},
        }
        self.response.json.return_value = {"web": {"results": [self.sample, french]}}

        with self.assertLogs("client.brave.search", level="DEBUG") as logs:
            self.engine.query(TARGET)

        self.assertEqual([record.getMessage() for record in logs.records], [
            "Candidate #1 title='Masters of the Universe' year=2026 directors=('Travis Knight',) country=us",
            "Candidate #2 title='Les Maîtres de l’univers' year=2026 directors=('Travis Knight',) country=fr",
            "Best match title='Les Maîtres de l’univers' year=2026 directors=('Travis Knight',) country=fr",
            "Best match title='Masters of the Universe' year=2026 directors=('Travis Knight',) country=us",
        ])
        self.assertEqual([record.levelname for record in logs.records[2:]], ["INFO", "INFO"])
