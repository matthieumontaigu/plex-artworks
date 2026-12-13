from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import requests

from services.search_quota import record_search_success

if TYPE_CHECKING:
    from client.apple_tv.item import AppleTVItem
    from models.target import Target
    from services.provider.apple import AppleProvider


@dataclass(slots=True)
class SearchUsage:
    queries: Counter[str] = field(default_factory=Counter)
    attempts: Counter[str] = field(default_factory=Counter)
    apple_title_pages: int = 0
    apple_crew_pages: int = 0
    errors: list[str] = field(default_factory=list)


class SearchEngine(ABC):
    name: str

    @abstractmethod
    def query(
        self, target: Target, usage: SearchUsage | None = None, *,
        apple_provider: AppleProvider | None = None,
    ) -> dict[str, AppleTVItem | None]:
        """Return the best result per searched country, with None for a confirmed miss."""


class SearchHTTPClient:
    def __init__(
        self, name: str, session: requests.Session | None, min_interval_s: float
    ) -> None:
        self.name = name
        self.session = session if session is not None else requests.Session()
        self.min_interval_s = min_interval_s
        self._last_call_ts = 0.0

    def request_json(
        self, usage: SearchUsage, send: Callable[[], requests.Response], *, scope: str
    ) -> dict | None:
        usage.queries[self.name] += 1
        backoff = 0.6
        for attempt in range(4):
            wait = self.min_interval_s - (time.monotonic() - self._last_call_ts)
            if wait > 0:
                time.sleep(wait)
            usage.attempts[self.name] += 1
            try:
                response = send()
                retry = response.status_code in {429, 500, 502, 503, 504} and attempt < 3
                if not retry:
                    response.raise_for_status()
                    payload = response.json()
                    if (
                        200 <= response.status_code < 300
                        and isinstance(payload, dict)
                        and "error" not in payload
                    ):
                        record_search_success(self.name)
                        return payload
                    detail = "invalid search response"
            except requests.HTTPError as error:
                retry = False
                detail = (
                    f"HTTP {error.response.status_code}"
                    if error.response is not None
                    else "HTTP error"
                )
            except (requests.RequestException, ValueError) as error:
                retry = False
                detail = type(error).__name__
            finally:
                self._last_call_ts = time.monotonic()

            if retry:
                time.sleep(backoff)
                backoff *= 1.6
                continue
            usage.errors.append(f"{self.name} ({scope}): {detail}")
            return None
        return None
