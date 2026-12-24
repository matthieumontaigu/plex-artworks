# services/tests/test_recently_added_task.py
from __future__ import annotations

import json
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, call, patch

import requests

from client.tmdb.api import TMDBAPIRequester
from services.tasks.recently_added_task import RecentlyAddedTask
from storage.movies_cache import MoviesCache


class TestRecentlyAddedTask(unittest.TestCase):
    @patch("services.tasks.recently_added_task.time.sleep", return_value=None)
    def test_run_recently_added(self, _mock_sleep):
        # --- arrange ---------------------------------------------------------
        plex_manager = Mock()
        artworks_updater = Mock()
        metadata_updater = Mock()

        # Use MagicMock so magic method __contains__ is available
        recent_cache = MagicMock(
            spec_set=["load", "save", "add", "clear", "__contains__"]
        )
        missing_cache = MagicMock(spec_set=["load", "save", "add"])

        # Ensure we don't skip processing due to membership checks
        recent_cache.__contains__.return_value = False

        recently_added_movies = [
            {"title": "Movie 1", "plex_movie_id": 1},
            {"title": "Movie 2", "plex_movie_id": 2},
            {"title": "Movie 3", "plex_movie_id": 3},
            {"title": "Movie 4", "plex_movie_id": 4},  # unmatched → skipped
            {"title": "Movie 5", "plex_movie_id": 5},
        ]
        plex_manager.get_recently_added_movies.return_value = recently_added_movies

        plex_manager.get_tmdb_id.side_effect = [
            "1111",  # Movie 1
            "2222",  # Movie 2
            "3333",  # Movie 3
            None,  # Movie 4 (unmatched)
            "5555",  # Movie 5
        ]

        # ArtworksUpdater.update returns (status, artworks, search_count)
        artworks_updater.update.side_effect = [
            ("success", ["artwork1"], 2),  # Movie 1
            ("imperfect_artworks", ["artwork2"], 2),  # Movie 2
            ("upload_failed", ["artwork3"], 1),  # Movie 3
            ("empty_artworks", None, 2),  # Movie 5
        ]

        task = RecentlyAddedTask(
            plex_manager=plex_manager,
            artworks_updater=artworks_updater,
            metadata_updater=metadata_updater,
            recently_added_cache=recent_cache,
            missing_artworks_cache=missing_cache,
            sleep_interval=0.0,
        )

        # --- act -------------------------------------------------------------
        task.run()

        # --- assert ----------------------------------------------------------
        plex_manager.get_recently_added_movies.assert_called_once()

        plex_manager.get_tmdb_id.assert_has_calls(
            [
                call(recently_added_movies[0]["plex_movie_id"]),
                call(recently_added_movies[1]["plex_movie_id"]),
                call(recently_added_movies[2]["plex_movie_id"]),
                call(recently_added_movies[3]["plex_movie_id"]),
                call(recently_added_movies[4]["plex_movie_id"]),
            ],
            any_order=False,
        )

        # Artworks updater called for first three (matched)
        self.assertEqual(artworks_updater.update.call_count, 4)
        artworks_updater.update.assert_has_calls(
            [
                call(recently_added_movies[0], None),
                call(recently_added_movies[1], None),
                call(recently_added_movies[2], None),
                call(recently_added_movies[4], None),
            ],
            any_order=False,
        )

        # recently_added_cache.add called for success and imperfect only
        recent_added_calls = [c.args[0] for c in recent_cache.add.call_args_list]
        self.assertIn(recently_added_movies[0], recent_added_calls)  # success
        self.assertIn(recently_added_movies[1], recent_added_calls)  # imperfect
        self.assertNotIn(recently_added_movies[2], recent_added_calls)  # upload_failed
        self.assertNotIn(recently_added_movies[3], recent_added_calls)  # unmatched
        self.assertIn(recently_added_movies[4], recent_added_calls)  # empty

        # missing_artworks_cache.add called twice for the imperfect and empty cases
        missing_calls = missing_cache.add.call_args_list
        self.assertEqual(len(missing_calls), 2)

        # First call should be Movie 2 (imperfect_artworks)
        first_call_args = missing_calls[0].args[0]
        self.assertEqual(first_call_args["title"], "Movie 2")
        self.assertEqual(first_call_args["plex_movie_id"], 2)
        self.assertEqual(first_call_args["artworks"], ["artwork2"])

        # Second call should be Movie 5 (empty_artworks)
        second_call_args = missing_calls[1].args[0]
        self.assertEqual(second_call_args["title"], "Movie 5")
        self.assertEqual(second_call_args["plex_movie_id"], 5)
        self.assertEqual(second_call_args["artworks"], None)

        # recent cache clear called with last movie
        recent_cache.clear.assert_called_once_with(recently_added_movies[-1])

        # both caches were loaded and saved
        recent_cache.load.assert_called_once()
        missing_cache.load.assert_called_once()
        recent_cache.save.assert_called_once()
        missing_cache.save.assert_called_once()

        # metadata updater should be called for matched movies only and not upload failed
        self.assertEqual(metadata_updater.update_release_date.call_count, 3)
        metadata_updater.update_release_date.assert_has_calls(
            [
                call(recently_added_movies[0]),
                call(recently_added_movies[1]),
                call(recently_added_movies[4]),
            ],
            any_order=False,
        )


class TestNetflixOnlyArtworkFilter(unittest.TestCase):
    def setUp(self):
        cache_dir = self.enterContext(TemporaryDirectory())
        self.movie = {"title": "Movie", "plex_movie_id": 1, "added_date": 100}
        plex_manager = Mock()
        plex_manager.get_tmdb_id.return_value = 123
        plex_manager.get_recently_added_movies.return_value = [self.movie]
        self.artworks_updater = Mock()
        self.artworks_updater.update.return_value = ("success", None, 1)
        self.metadata_updater = Mock()
        self.recent_cache = MoviesCache(cache_dir, "recently_added")
        self.missing_cache = Mock()
        self.task = RecentlyAddedTask(
            plex_manager=plex_manager,
            artworks_updater=self.artworks_updater,
            metadata_updater=self.metadata_updater,
            recently_added_cache=self.recent_cache,
            missing_artworks_cache=self.missing_cache,
            sleep_interval=0,
            tmdb_requester=TMDBAPIRequester("dummy-key"),
            countries=("fr", "us", "gb", "be"),
        )
        self.netflix_only = {
            "FR": {
                "link": "https://www.themoviedb.org/movie/123/watch?locale=FR",
                "flatrate": [{"provider_id": 8}],
            },
            "US": {"flatrate": [{"provider_id": 8}, {"provider_id": 1796}]},
            "GB": {"flatrate": [{"provider_id": 8}], "buy": []},
            "BE": {"flatrate": [{"provider_id": 1796}]},
        }

    @staticmethod
    def _response(results: dict) -> requests.Response:
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({"results": results}).encode()
        return response

    @patch("client.tmdb.api.requests.get")
    def test_caches_netflix_only_movie_after_updating_release_date(self, request):
        request.return_value = self._response(self.netflix_only)

        def update_release_date(movie):
            self.assertNotIn(movie, self.recent_cache)

        self.metadata_updater.update_release_date.side_effect = update_release_date

        self.task.run()
        self.task.run()

        request.assert_called_once_with(
            "https://api.themoviedb.org/3/movie/123/watch/providers",
            params={"api_key": "dummy-key"},
            headers={"accept": "application/json"},
            timeout=10,
        )
        self.artworks_updater.update.assert_not_called()
        self.assertIn(self.movie, self.recent_cache)
        self.missing_cache.add.assert_not_called()
        self.metadata_updater.update_release_date.assert_called_once_with(self.movie)

    @patch("client.tmdb.api.requests.get")
    def test_searches_when_netflix_is_not_the_only_provider_in_every_country(self, request):
        for belgium in (
            None,
            {"link": "https://www.themoviedb.org/movie/123/watch?locale=BE"},
            {"flatrate": [{"provider_id": 9}]},
            {"flatrate": [{"provider_id": 8}, {"provider_id": 9}]},
            {"flatrate": [{"provider_id": 8}], "ads": [{"provider_id": 10}]},
            {"flatrate": [{"provider_id": 8}], "buy": [{"provider_id": 2}]},
            {"flatrate": [{"provider_id": 8}, {}]},
        ):
            with self.subTest(belgium=belgium):
                results = self.netflix_only.copy()
                if belgium is None:
                    del results["BE"]
                else:
                    results["BE"] = belgium
                request.return_value = self._response(results)
                self.artworks_updater.update.reset_mock()

                self.task.process_movie(self.movie)

                self.artworks_updater.update.assert_called_once_with(self.movie, None)

    @patch("client.tmdb.api.requests.get", side_effect=requests.exceptions.Timeout)
    def test_searches_when_provider_lookup_times_out(self, _request):
        self.task.process_movie(self.movie)

        self.artworks_updater.update.assert_called_once_with(self.movie, None)


if __name__ == "__main__":
    unittest.main()
