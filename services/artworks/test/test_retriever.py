import unittest
from unittest.mock import Mock

from client.apple_tv.item import AppleTVItem
from client.search import SearchUsage
from models.artworks import ARTWORK_SLOTS
from models.target import Target
from services.artworks.retriever import ArtworksRetriever
from services.artworks.selector import ArtworksSelector
from services.localizer.localizer import Localizer


def match(country, **artworks):
    return AppleTVItem(
        f"https://tv.apple.com/{country}/movie/example/umc.cmc.example",
        artworks={slot: artworks.get(slot) for slot in ARTWORK_SLOTS},
    )


class TestArtworksRetriever(unittest.TestCase):
    def setUp(self):
        self.provider = Mock(name="apple")
        self.provider.name = "apple"
        self.localizer = Mock()
        self.localizer.get_localized_titles.return_value = {"fr": "Exemple", "us": "Example"}
        self.brave = Mock()
        self.brave.name = "brave"
        self.agent = Mock()
        self.agent.name = "agent_search"
        self.movie = {
            "title": "Exemple", "metadata_country": "fr", "year": 2024,
            "director": ["Jane Doe"], "tmdb_id": 1,
        }

    def retrieve(self, *, primary=None, secondary=None, **options):
        return ArtworksRetriever(
            self.provider, self.localizer, ["fr", "us"], primary or self.brave,
            secondary_search=secondary, **options,
        ).retrieve(self.movie)

    def test_artwork_slots_use_country_priority_and_cached_artwork(self):
        self.brave.query.return_value = {
            "fr": match("fr", poster="fr-poster", background="fr-bg", logo=None),
            "us": match("us", poster="us-poster", logo="us-logo"),
        }
        artworks, _, matched_url = self.retrieve(secondary=self.agent)
        self.assertEqual(matched_url, self.brave.query.return_value["fr"].url)
        self.brave.query.assert_called_once()
        self.agent.query.assert_not_called()
        self.provider.get_artworks.assert_not_called()
        self.assertEqual(artworks["poster"]["country"], "fr")
        self.assertEqual(artworks["background"]["url"], "fr-bg")
        self.assertEqual(artworks["logo"], {
            "country": "us", "title": "Example", "url": "us-logo", "source": "apple",
        })

    def test_localization_reuses_one_translation_for_shared_language(self):
        tmdb = Mock()
        tmdb.get_movie_title.return_value = "Example"
        titles = Localizer(tmdb).get_localized_titles(self.movie, ["fr", "us", "gb", "au"])

        self.assertEqual(titles, {"fr": "Exemple", "us": "Example", "gb": "Example", "au": "Example"})
        tmdb.get_movie_title.assert_called_once_with(1, "en")

    def test_fallback_searches_one_storefront_when_only_one_missed(self):
        def brave_query(target, usage, *, apple_provider):
            usage.queries["brave"] += 1
            return {"fr": None, "us": match("us", poster=None, background="us-bg", logo="us-logo")}

        def agent_query(target, usage, *, apple_provider):
            self.assertEqual(target.localized_titles, {"fr": "Exemple"})
            self.assertIs(apple_provider, self.provider)
            usage.queries["agent_search"] += 1
            return {"fr": match("fr", poster="fr-poster", background=None, logo=None)}

        self.brave.query.side_effect = brave_query
        self.agent.query.side_effect = agent_query
        artworks, count, matched_url = self.retrieve(secondary=self.agent)
        self.assertEqual(count, 2)
        self.assertEqual(matched_url, match("fr").url)
        self.assertEqual(artworks["poster"]["url"], "fr-poster")
        self.assertEqual(artworks["logo"]["url"], "us-logo")
        self.provider.get_artworks.assert_not_called()

    def test_fallback_does_not_replace_a_matched_priority_storefront_with_a_later_miss(self):
        titles = {"fr": "Exemple", "us": "Example", "gb": "Example"}
        target = Target(titles, ["Jane Doe"], 2024, "fr", "movie")
        primary_fr = match("fr", poster="fr-poster")
        self.brave.query.return_value = {"gb": None, "us": None, "fr": primary_fr}
        fallback_us = match("us", poster="us-poster", background="us-bg")
        self.agent.query.return_value = {"us": fallback_us}
        usage = SearchUsage()
        retriever = ArtworksRetriever(
            self.provider, self.localizer, list(titles), self.brave, secondary_search=self.agent
        )

        artworks, matches = retriever.retrieve_target(target, usage)

        self.agent.query.assert_called_once_with(
            Target({"us": "Example"}, ["Jane Doe"], 2024, "us", "movie"),
            usage, apple_provider=self.provider,
        )
        self.assertEqual(matches, {"gb": None, "us": fallback_us, "fr": primary_fr})
        self.assertEqual(artworks["poster"]["url"], "fr-poster")
        self.assertEqual(artworks["background"]["url"], "us-bg")
        self.assertIsNone(artworks["logo"])

    def test_fallback_searches_both_priority_storefronts_when_both_miss(self):
        target = Target({"fr": "Exemple", "us": "Example", "gb": "Example"}, [], 2024, "fr", "movie")
        self.brave.query.return_value = {"gb": None, "us": None, "fr": None}
        self.agent.query.return_value = {}
        usage = SearchUsage()
        retriever = ArtworksRetriever(
            self.provider, self.localizer, ["fr", "us", "gb"], self.brave,
            secondary_search=self.agent,
        )

        retriever.retrieve_target(target, usage)

        self.agent.query.assert_called_once_with(
            Target({"fr": "Exemple", "us": "Example"}, [], 2024, "fr", "movie"),
            usage, apple_provider=self.provider,
        )

    def test_agent_pass_finishes_before_brave_fallback(self):
        ordered = Mock()
        ordered.attach_mock(self.agent.query, "agent")
        ordered.attach_mock(self.brave.query, "brave")
        self.agent.query.return_value = {
            "fr": None, "us": match("us", poster="us-poster", background="us-bg", logo="us-logo"),
        }
        self.brave.query.return_value = {
            "fr": match("fr", poster="fr-poster", background=None, logo=None),
        }
        artworks, _, _ = self.retrieve(primary=self.agent, secondary=self.brave)
        self.assertEqual([entry[0] for entry in ordered.mock_calls], ["agent", "brave"])
        self.assertEqual(self.brave.query.call_args.args[0].countries, ("fr",))
        self.assertEqual(artworks["poster"]["url"], "fr-poster")
        self.assertEqual(artworks["logo"]["url"], "us-logo")

    def test_search_error_is_distinct_from_a_completed_miss(self):
        def fail(target, usage, *, apple_provider):
            usage.errors.append("brave: HTTP 403")
            return {}

        self.brave.query.side_effect = fail
        with self.assertLogs("services.artworks.retriever", level="WARNING") as logs:
            artworks, _, matched_url = self.retrieve(secondary=self.agent)
        self.assertIn("HTTP 403", logs.output[0])
        self.assertTrue(all(value is None for value in artworks.values()))
        self.assertIsNone(matched_url)
        self.agent.query.assert_not_called()

    def test_fallback_logo_and_selector_keep_poster_title_checks(self):
        self.brave.query.return_value = {
            "fr": match("fr", poster="fr-poster", background="fr-bg", logo=None),
            "us": match("us", logo="us-logo"),
        }
        logo_provider = Mock()
        logo_provider.name = "tmdb"
        logo_provider.get_logo.return_value = "fr-logo"
        artworks, _, _ = self.retrieve(fallback_logo_provider=logo_provider)
        logo_provider.get_logo.assert_called_once_with(1, "fr")
        self.assertEqual(artworks["fallback_logo"]["title"], "Exemple")
        self.assertEqual(ArtworksSelector(match_logo_poster=True).select(
            artworks, self.movie
        )["logo"]["url"], "fr-logo")
