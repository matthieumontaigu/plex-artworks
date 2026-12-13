import io
import logging
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import quote

import requests

from client.tmdb.api import TMDBAPIRequester
from utils.logger import setup_logging


class TestCredentialRedaction(unittest.TestCase):
    def test_console_and_file_redact_credentials_in_debug_logs_and_exceptions(self):
        root = logging.getLogger()
        original_handlers = root.handlers[:]
        original_level = root.level
        console = io.StringIO()
        with TemporaryDirectory() as directory, redirect_stderr(console):
            try:
                setup_logging(directory, "DEBUG")
                logging.getLogger("urllib3.connectionpool").debug(
                    '%s "GET %s HTTP/1.1" 200 None',
                    "https://api.themoviedb.org",
                    "/3/movie/123?api_key=dummy-tmdb-key&language=fr",
                )
                logging.getLogger("client.plex.api").debug(
                    "Request headers %r",
                    {
                        "X-Plex-Token": "dummy-plex-token",
                        "X-Subscription-Token": "dummy-brave-key",
                        "X-Goog-Api-Key": "dummy-agent-key",
                    },
                )
                logging.getLogger(__name__).debug("Authorization: Bearer dummy-bearer-token")
                nested_url = quote(
                    "https://example.test/image?X-Amz-Signature=dummy-signature&width=500",
                    safe="",
                )
                logging.getLogger(__name__).debug("Artwork upload /posters?url=%s", nested_url)
                try:
                    raise ValueError("Request to https://example.test/?access_token=dummy-trace-token")
                except ValueError:
                    logging.getLogger(__name__).exception("Request failed")
                logging.getLogger(__name__).debug("Proxy https://test-user:dummy-password@example.test")
            finally:
                for handler in root.handlers:
                    handler.close()
                root.handlers = original_handlers
                root.setLevel(original_level)

            for output in (console.getvalue(), (Path(directory) / "app.log").read_text()):
                self.assertNotIn("dummy-", output)
                self.assertNotIn("test-user", output)
                self.assertIn("/3/movie/123?api_key=[REDACTED]&language=fr", output)
                self.assertIn("Authorization: [REDACTED]", output)
                self.assertIn("X-Amz-Signature%3D[REDACTED]%26width%3D500", output)
                self.assertIn("access_token=[REDACTED]", output)
                self.assertIn("Traceback", output)

    def test_tmdb_http_error_logs_status_without_prepared_url(self):
        api_key = "dummy-tmdb-key"
        response = requests.Response()
        response.status_code = 403
        response.url = f"https://api.themoviedb.org/3/movie/123?api_key={api_key}"
        client = TMDBAPIRequester(api_key)

        with patch("client.tmdb.api.requests.get", return_value=response):
            with self.assertLogs("client.tmdb.api", level="ERROR") as logs:
                self.assertEqual(client.get_movie_details(123, "fr"), {})

        self.assertIn("movie/123 failed (HTTP 403)", logs.output[0])
        self.assertNotIn(api_key, logs.output[0])
