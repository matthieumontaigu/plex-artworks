import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import requests

from client.search import SearchHTTPClient, SearchUsage
from services.search_quota import SearchQuota, search_quota_scope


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
