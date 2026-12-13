import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, patch

import requests

from client.search import SearchHTTPClient, SearchUsage
from services.search_quota import SearchQuota, search_quota_scope
from services.tasks.missing_artworks_task import MissingArtworksTask
from services.tasks.recently_added_task import RecentlyAddedTask


class TestSearchQuota(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "quota.sqlite3"

    def test_usage_survives_restart_and_each_attempt_expires_individually(self):
        quota = SearchQuota(self.path, brave=2, agent_search=3)
        start = 1_000_000_000
        day = 24 * 60 * 60
        with patch("services.search_quota.time.time", return_value=start) as clock:
            quota.record_success("brave", "recently_added")
            clock.return_value += 10
            quota.record_success("brave", "missing_artworks")
            reopened = SearchQuota(self.path, brave=2, agent_search=3)
            self.assertEqual(reopened.remaining(), {"brave": 0, "agent_search": 3})

            clock.return_value = start + day
            self.assertEqual(reopened.remaining(), {"brave": 1, "agent_search": 3})
            clock.return_value += 10
            self.assertEqual(reopened.remaining(), {"brave": 2, "agent_search": 3})

    def test_flush_resets_persisted_usage_for_both_engines_and_tasks(self):
        quota = SearchQuota(self.path, brave=2, agent_search=3)
        quota.record_success("brave", "recently_added")
        quota.record_success("agent_search", "missing_artworks")
        self.assertEqual(quota.remaining(), {"brave": 1, "agent_search": 2})

        quota.flush()

        reopened = SearchQuota(self.path, brave=2, agent_search=3)
        self.assertEqual(reopened.remaining(), {"brave": 2, "agent_search": 3})

    @patch("client.search.time.sleep")
    def test_missing_artworks_finishes_searches_and_retries_before_deferring_next_movie(self, sleep):
        quota = SearchQuota(self.path, brave=1, agent_search=1)
        agent = SearchHTTPClient("agent_search", None, 0)
        brave = SearchHTTPClient("brave", None, 0)
        usage = SearchUsage()
        ok = Mock(status_code=200, spec=requests.Response)
        ok.json.return_value = {}
        send = Mock(side_effect=[ok, Mock(status_code=429, spec=requests.Response), ok, ok])
        plex = Mock()
        plex.exists.return_value = True
        updater = Mock()
        cache = Mock()
        cache.items.return_value = [
            (1, {"title": "First", "added_date": 0}),
            (2, {"title": "Second", "added_date": 0}),
        ]

        def update(movie, current_artworks):
            self.assertEqual(brave.request_json(usage, send, scope="fr"), {})
            self.assertEqual(agent.request_json(usage, send, scope="fr"), {})
            self.assertEqual(agent.request_json(usage, send, scope="us"), {})
            return "success", None, usage.queries.total()

        def verify_usage_before_reset():
            self.assertEqual(quota.remaining(), {"brave": 0, "agent_search": 0})
            # A larger budget on the same ledger reveals how many successes were recorded.
            self.assertEqual(
                SearchQuota(self.path, brave=2, agent_search=3).remaining(),
                {"brave": 1, "agent_search": 1},
            )

        updater.update.side_effect = update
        cache.save.side_effect = verify_usage_before_reset
        MissingArtworksTask(plex, updater, cache, sleep_interval=0, search_quota=quota).run()

        updater.update.assert_called_once()
        self.assertEqual(updater.update.call_args.args[0]["title"], "First")
        self.assertEqual(dict(usage.attempts), {"brave": 1, "agent_search": 3})
        self.assertEqual(quota.remaining(), {"brave": 1, "agent_search": 1})

    def test_missing_artworks_preserves_quota_if_cache_save_fails(self):
        quota = SearchQuota(self.path)
        quota.record_success("brave", "recently_added")
        cache = Mock()
        cache.items.return_value = []
        cache.save.side_effect = OSError("Cache save failed")

        with self.assertRaises(OSError):
            MissingArtworksTask(Mock(), Mock(), cache, search_quota=quota).run()

        self.assertEqual(quota.remaining(), {"brave": 32, "agent_search": 100})

    def test_http_and_response_errors_do_not_charge_quota(self):
        quota = SearchQuota(self.path, brave=1, agent_search=1)
        brave = SearchHTTPClient("brave", None, 0)
        bad_http = requests.Response()
        bad_http.status_code = 403
        bad_json = Mock(status_code=200, spec=requests.Response)
        bad_json.json.side_effect = ValueError("Invalid JSON")
        api_error = Mock(status_code=200, spec=requests.Response)
        api_error.json.return_value = {"error": {}}
        send = Mock(side_effect=[bad_http, requests.Timeout, bad_json, api_error])

        with search_quota_scope(quota, "missing_artworks"):
            for _ in range(4):
                usage = SearchUsage()
                self.assertIsNone(brave.request_json(usage, send, scope="fr"))
                self.assertEqual(usage.attempts["brave"], 1)
                self.assertEqual(quota.remaining(), {"brave": 1, "agent_search": 1})

    @patch("client.search.time.sleep")
    def test_recently_added_can_retry_past_limit_and_consumes_missing_artworks_budget(self, sleep):
        quota = SearchQuota(self.path, brave=1, agent_search=2)
        plex = Mock()
        plex.get_recently_added_movies.return_value = [
            {"title": "New", "plex_movie_id": 1},
        ]
        plex.get_tmdb_id.return_value = 10
        plex.exists.return_value = True
        recent_cache = MagicMock()
        recent_cache.__contains__.return_value = False
        missing_cache = Mock()
        updater = Mock()
        usage = SearchUsage()
        brave = SearchHTTPClient("brave", None, 0)
        agent = SearchHTTPClient("agent_search", None, 0)
        ok = Mock(status_code=200, spec=requests.Response)
        ok.json.return_value = {}
        send = Mock(side_effect=[Mock(status_code=429, spec=requests.Response), ok, ok, ok])

        def update(movie, current_artworks):
            brave.request_json(usage, send, scope="fr")
            brave.request_json(usage, send, scope="us")
            agent.request_json(usage, send, scope="fr")
            return "success", None, usage.queries.total()

        updater.update.side_effect = update
        RecentlyAddedTask(
            plex, updater, Mock(), recent_cache, missing_cache, search_quota=quota
        ).run()

        self.assertEqual(dict(usage.attempts), {"brave": 3, "agent_search": 1})
        self.assertEqual(quota.remaining(), {"brave": 0, "agent_search": 1})

        missing_cache.items.return_value = [
            (2, {"title": "Cached", "added_date": 0, "apple_tv_url": "https://tv.apple.com/fr/movie/example/umc.cmc.example"}),
        ]
        MissingArtworksTask(plex, updater, missing_cache, search_quota=quota).run()
        updater.update.assert_called_once()
        self.assertEqual(send.call_count, 4)
        self.assertEqual(quota.remaining(), {"brave": 1, "agent_search": 2})
