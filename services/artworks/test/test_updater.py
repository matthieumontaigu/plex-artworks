import unittest
from unittest.mock import MagicMock, Mock, patch

import requests

from client.apple_tv.item import AppleTVItem
from models.artworks import Artworks, build_image
from services.artworks.retriever import ArtworksRetriever
from services.artworks.selector import ArtworksSelector
from services.artworks.updater import ArtworksUpdater
from services.provider.apple import AppleProvider
from utils.parsing import parse_html


class TestArtworksUpdaterAreBetter(unittest.TestCase):
    """Test cases for the are_better method of ArtworksUpdater."""

    def setUp(self):
        """Set up test fixtures."""
        self.retriever = MagicMock()
        self.selector = MagicMock()
        self.uploader = MagicMock()

        self.updater = ArtworksUpdater(
            artworks_retriever=self.retriever,
            artworks_selector=self.selector,
            artworks_uploader=self.uploader,
        )

    def test_are_better_with_identical_artworks(self):
        """Should return False when artworks are identical."""
        artworks: Artworks = {
            "poster": {
                "url": "https://example.com/poster.jpg",
                "country": "us",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": None,
        }

        result = self.updater.are_better(artworks, artworks)

        self.assertFalse(result)

    def test_are_better_with_no_current_artworks(self):
        """Should return True when current_artworks is None."""
        new_artworks: Artworks = {
            "poster": {
                "url": "https://example.com/poster.jpg",
                "country": "us",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": None,
        }

        result = self.updater.are_better(new_artworks, None)

        self.assertTrue(result)

    def test_are_better_with_no_current_poster(self):
        """Should return True when current poster is None."""
        new_artworks: Artworks = {
            "poster": {
                "url": "https://example.com/poster.jpg",
                "country": "us",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": None,
        }

        current_artworks: Artworks = {
            "poster": None,
            "background": None,
            "logo": None,
        }

        result = self.updater.are_better(new_artworks, current_artworks)

        self.assertTrue(result)

    def test_are_better_with_no_new_poster(self):
        """Should return False when new poster is None but current poster exists."""
        new_artworks: Artworks = {
            "poster": None,
            "background": None,
            "logo": None,
        }

        current_artworks: Artworks = {
            "poster": {
                "url": "https://example.com/poster.jpg",
                "country": "us",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": None,
        }

        result = self.updater.are_better(new_artworks, current_artworks)

        self.assertFalse(result)

    def test_are_better_with_higher_priority_country(self):
        """Should return True when new poster has higher priority country (lower rank)."""
        self.retriever.get_country_rank.side_effect = lambda country: {
            "fr": 0,  # Higher priority (lower rank)
            "us": 1,  # Lower priority (higher rank)
        }[country]

        new_artworks: Artworks = {
            "poster": {
                "url": "https://example.com/poster-fr.jpg",
                "country": "fr",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": None,
        }

        current_artworks: Artworks = {
            "poster": {
                "url": "https://example.com/poster-us.jpg",
                "country": "us",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": None,
        }

        result = self.updater.are_better(new_artworks, current_artworks)

        self.assertTrue(result)
        self.retriever.get_country_rank.assert_any_call("us")
        self.retriever.get_country_rank.assert_any_call("fr")

    def test_are_better_with_lower_priority_country(self):
        """Should return False when new poster has lower priority country (higher rank)."""
        self.retriever.get_country_rank.side_effect = lambda country: {
            "fr": 0,  # Higher priority (lower rank)
            "us": 1,  # Lower priority (higher rank)
        }[country]

        new_artworks: Artworks = {
            "poster": {
                "url": "https://example.com/poster-us.jpg",
                "country": "us",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": None,
        }

        current_artworks: Artworks = {
            "poster": {
                "url": "https://example.com/poster-fr.jpg",
                "country": "fr",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": None,
        }

        result = self.updater.are_better(new_artworks, current_artworks)

        self.assertFalse(result)
        self.retriever.get_country_rank.assert_any_call("fr")
        self.retriever.get_country_rank.assert_any_call("us")

    def test_are_better_with_equal_priority_country(self):
        """Should return True when new poster has equal priority country (same rank)."""
        self.retriever.get_country_rank.side_effect = lambda country: {
            "us": 1,
        }[country]

        new_artworks: Artworks = {
            "poster": {
                "url": "https://example.com/poster-new.jpg",
                "country": "us",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": None,
        }

        current_artworks: Artworks = {
            "poster": {
                "url": "https://example.com/poster-old.jpg",
                "country": "us",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": None,
        }

        result = self.updater.are_better(new_artworks, current_artworks)

        self.assertTrue(result)
        self.retriever.get_country_rank.assert_any_call("us")

    def test_are_better_with_different_backgrounds_same_poster(self):
        """Should return True when backgrounds differ and posters are identical."""
        self.retriever.get_country_rank.side_effect = lambda country: {
            "us": 1,
        }[country]

        artworks_with_background: Artworks = {
            "poster": {
                "url": "https://example.com/poster.jpg",
                "country": "us",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": {
                "url": "https://example.com/background.jpg",
                "country": "us",
                "title": "Test Movie",
                "source": "apple",
            },
            "logo": None,
        }

        artworks_without_background: Artworks = {
            "poster": {
                "url": "https://example.com/poster.jpg",
                "country": "us",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": None,
        }

        result = self.updater.are_better(
            artworks_with_background, artworks_without_background
        )

        self.assertTrue(result)

    def test_are_better_both_posters_none(self):
        """Should return False when both new and current posters are None."""
        new_artworks: Artworks = {
            "poster": None,
            "background": None,
            "logo": None,
        }

        current_artworks: Artworks = {
            "poster": None,
            "background": None,
            "logo": None,
        }

        result = self.updater.are_better(new_artworks, current_artworks)

        self.assertFalse(result)

    def test_are_better_with_different_logo_sources_same_highest_priority_country(self):
        """Should return True when logos have different sources but same highest priority country."""
        self.retriever.get_country_rank.side_effect = lambda country: {
            "fr": 0,  # Highest priority
        }[country]

        new_artworks: Artworks = {
            "poster": {
                "url": "https://example.com/poster.jpg",
                "country": "fr",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": {
                "url": "https://example.com/logo-apple.png",
                "country": "fr",
                "title": "Test Movie",
                "source": "apple",
            },
        }

        current_artworks: Artworks = {
            "poster": {
                "url": "https://example.com/poster.jpg",
                "country": "fr",
                "title": "Test Movie",
                "source": "apple",
            },
            "background": None,
            "logo": {
                "url": "https://example.com/logo-tmdb.png",
                "country": "fr",
                "title": "Test Movie",
                "source": "tmdb",
            },
        }

        result = self.updater.are_better(new_artworks, current_artworks)

        self.assertTrue(result)
        self.retriever.get_country_rank.assert_any_call("fr")


class TestCachedAppleTVRetry(unittest.TestCase):
    apple_url = "https://tv.apple.com/fr/movie/example/umc.cmc.example"

    def setUp(self):
        self.movie = {
            "title": "Example", "metadata_country": "fr", "year": 2024,
            "director": ["Jane Doe"], "tmdb_id": 1,
        }
        self.fetch = Mock(return_value=parse_html("<html></html>"))
        self.localizer = Mock()
        self.localizer.get_localized_titles.return_value = {"fr": "Example", "us": "Example"}
        self.search = Mock()
        self.search.query.return_value = {}
        self.uploader = Mock()
        self.uploader.upload.return_value = True
        self.updater = ArtworksUpdater(
            ArtworksRetriever(AppleProvider(self.fetch), self.localizer, ["fr", "us"], self.search),
            ArtworksSelector(match_logo_poster=True), self.uploader,
        )

    @patch("services.provider.apple.get_logo_url", return_value="https://example.com/fr-logo.png")
    def test_partial_cached_page_skips_search_and_keeps_other_artwork(self, extract_logo):
        self.movie["apple_tv_url"] = self.apple_url
        current = {
            "poster": build_image("https://example.com/poster.jpg", "fr", "Example", "apple"),
            "background": build_image("https://example.com/us-bg.jpg", "us", "Example", "apple"),
            "logo": None,
        }

        status, artworks, search_count = self.updater.update(self.movie, current)

        self.fetch.assert_called_once_with(self.apple_url)
        self.search.query.assert_not_called()
        self.assertEqual(self.localizer.mock_calls, [])
        self.assertEqual((status, search_count), ("imperfect_artworks", 0))
        self.assertEqual(artworks["poster"], current["poster"])
        self.assertEqual(artworks["background"], current["background"])
        self.assertEqual(artworks["logo"]["country"], "fr")
        self.assertEqual(self.movie["apple_tv_url"], self.apple_url)

    @patch("services.provider.apple.get_logo_url", return_value="https://example.com/fr-logo.png")
    def test_cached_page_in_another_storefront_uses_its_page_title(self, extract_logo):
        self.movie["metadata_country"] = "us"
        self.fetch.return_value = parse_html(
            '<script type="application/ld+json">{"@type":"Movie","name":"Exemple"}</script>'
        )

        artworks, search_count, _ = self.updater.retriever.retrieve_from_url(
            self.movie, self.apple_url
        )

        self.assertEqual(artworks["logo"]["title"], "Exemple")
        self.assertEqual(search_count, 0)
        self.fetch.assert_called_once_with(self.apple_url)
        self.search.query.assert_not_called()
        self.assertEqual(self.localizer.mock_calls, [])

    @patch("services.provider.apple.get_logo_url", return_value="https://example.com/us-logo.png")
    def test_cached_us_page_drops_spanish_override_before_fetching_and_saving(self, extract_logo):
        self.updater.retriever.countries_priority = ["us", "fr"]
        url = self.apple_url.replace("/fr/", "/us/")
        self.movie["apple_tv_url"] = url + "?l=es"

        self.updater.update(self.movie, None)

        self.fetch.assert_called_once_with(url)
        self.search.query.assert_not_called()
        self.assertEqual(self.movie["apple_tv_url"], url)

    def test_empty_cached_page_falls_back_to_search_and_saves_match_without_upload(self):
        self.movie["apple_tv_url"] = self.apple_url
        replacement = self.apple_url.replace("cmc.example", "cmc.new")
        current = {"poster": None, "background": None, "logo": None}
        self.search.query.return_value = {"fr": AppleTVItem(replacement, artworks=current.copy())}

        status, _, _ = self.updater.update(self.movie, current)

        self.fetch.assert_called_once_with(self.apple_url)
        self.search.query.assert_called_once()
        self.uploader.upload.assert_not_called()
        self.assertEqual(status, "unchanged_artworks")
        self.assertEqual(self.movie["apple_tv_url"], replacement)

    def test_cached_page_request_error_falls_back_to_search(self):
        self.movie["apple_tv_url"] = self.apple_url
        self.fetch.side_effect = requests.Timeout
        current = {"poster": None, "background": None, "logo": None}

        def search_without_match(target, usage, *, apple_provider):
            usage.queries["brave"] += 1
            return {}

        self.search.query.side_effect = search_without_match
        with self.assertLogs("services.artworks.retriever", level="WARNING"):
            status, _, search_count = self.updater.update(self.movie, current)

        self.fetch.assert_called_once_with(self.apple_url)
        self.search.query.assert_called_once()
        self.uploader.upload.assert_not_called()
        self.assertEqual((status, search_count), ("unchanged_artworks", 1))
        self.assertEqual(self.movie["apple_tv_url"], self.apple_url)

    @patch("services.provider.apple.get_logo_url", side_effect=ValueError("Invalid image URL"))
    def test_cached_page_extraction_error_falls_back_to_search(self, extract_logo):
        self.movie["apple_tv_url"] = self.apple_url

        with self.assertLogs("services.artworks.retriever", level="WARNING") as logs:
            self.updater.update(self.movie, None)

        self.fetch.assert_called_once_with(self.apple_url)
        self.search.query.assert_called_once()
        self.assertIn("Apple TV artwork extraction: ValueError", logs.output[0])

    def test_normal_retrieve_ignores_cached_url_and_returns_search_match_url(self):
        self.movie["apple_tv_url"] = self.apple_url
        matched_url = self.apple_url.replace("cmc.example", "cmc.new")
        self.search.query.return_value = {
            "fr": AppleTVItem(matched_url, artworks={"poster": None, "background": None, "logo": None})
        }

        artworks, search_count, apple_tv_url = self.updater.retriever.retrieve(self.movie)

        self.search.query.assert_called_once()
        self.fetch.assert_not_called()
        self.assertEqual(artworks, {"poster": None, "background": None, "logo": None})
        self.assertEqual(search_count, 0)
        self.assertEqual(apple_tv_url, matched_url)

    def test_nonpreferred_cached_url_uses_search_without_fetching_it(self):
        us_url = self.apple_url.replace("/fr/", "/us/")
        self.movie["apple_tv_url"] = us_url
        self.search.query.return_value = {
            "us": AppleTVItem(us_url, artworks={"poster": None, "background": None, "logo": None}),
            "fr": AppleTVItem(self.apple_url, artworks={"poster": None, "background": None, "logo": None}),
        }

        self.updater.update(self.movie, None)

        self.search.query.assert_called_once()
        self.fetch.assert_not_called()
        self.assertEqual(self.movie["apple_tv_url"], self.apple_url)


if __name__ == "__main__":
    unittest.main()
