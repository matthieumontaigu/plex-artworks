from __future__ import annotations

import math
import random
import time
from collections.abc import Callable
from threading import Lock
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

from client.apple_tv.attributes import parse_attributes
from client.apple_tv.extract import get_background_url, get_logo_url, get_poster_url
from client.apple_tv.item import AppleTVItem
from client.apple_tv.search_utils import normalize_url, parse_release_year
from client.search import SearchUsage
from models.artworks import ARTWORK_SLOTS, ArtworkSlot
from utils.parsing import parse_html
from utils.requests_utils import get_request


class AppleProvider:
    name = "apple"

    def __init__(
        self, fetch_page: Callable[[str], BeautifulSoup | None] | None = None, *,
        min_interval_s: float = 0.0, jitter_s: float = 0.0,
    ) -> None:
        for name, value in (("min_interval_s", min_interval_s), ("jitter_s", jitter_s)):
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f"Apple TV {name} must be a finite non-negative number of seconds.")
        self.fetch_page = fetch_page if fetch_page is not None else self._fetch_page
        self.min_interval_s = min_interval_s
        self.jitter_s = jitter_s
        self._request_lock = Lock()
        self._last_request_started_at: float | None = None

    @staticmethod
    def _fetch_page(url: str) -> BeautifulSoup | None:
        response = get_request(url, timeout=20, raise_on_http_error=True)
        return parse_html(response.text) if response is not None else None

    def _wait_for_page_fetch(self) -> None:
        if not (self.min_interval_s or self.jitter_s):
            return

        with self._request_lock:
            if self._last_request_started_at is not None:
                interval = self.min_interval_s
                if self.jitter_s:
                    interval += random.uniform(0.0, self.jitter_s)
                elapsed = time.monotonic() - self._last_request_started_at
                if interval > elapsed:
                    time.sleep(interval - elapsed)
            self._last_request_started_at = time.monotonic()

    def _get_page(
        self, url: str, usage: SearchUsage, *, is_crew: bool = False
    ) -> BeautifulSoup | None:
        if urlsplit(url).netloc != "tv.apple.com" or not url.startswith("https://"):
            return None
        self._wait_for_page_fetch()
        if is_crew:
            usage.apple_crew_pages += 1
        else:
            usage.apple_title_pages += 1
        try:
            return self.fetch_page(url)
        except requests.HTTPError as error:
            status = error.response.status_code if error.response is not None else None
            if status not in (404, 410):
                usage.errors.append(f"Apple TV ({url}): HTTP {status}")
        except requests.RequestException as error:
            usage.errors.append(f"Apple TV ({url}): {type(error).__name__}")
        return None

    def _load_title_page(self, item: AppleTVItem, usage: SearchUsage) -> None:
        if item.page is None and not item.page_unavailable:
            item.url = normalize_url(item.url)
            item.page = self._get_page(item.url, usage)
            item.page_unavailable = item.page is None

    def enrich(self, item: AppleTVItem, usage: SearchUsage) -> AppleTVItem | None:
        """Attach the title page and project its metadata for scoring."""
        if item.attributes is not None:
            return item
        self._load_title_page(item, usage)
        attributes = parse_attributes(item.page) if item.page is not None else None
        if not attributes:
            return None

        title = attributes.get("name")
        directors = attributes.get("director")
        if isinstance(directors, dict):
            directors = [directors]
        if not isinstance(directors, list):
            directors = []

        item.attributes = attributes
        item.title = title if isinstance(title, str) else None
        item.directors = tuple(
            director["name"]
            for director in directors
            if isinstance(director, dict)
            and isinstance(director.get("name"), str)
            and director["name"].strip()
        )
        item.release_year = parse_release_year(attributes.get("datePublished"))
        return item

    def get_artworks(
        self, item: AppleTVItem, usage: SearchUsage
    ) -> dict[ArtworkSlot, str | None]:
        """Fill every artwork slot for this item, caching absent artwork as None."""
        if item.artworks is None:
            item.artworks = {}
        missing: list[ArtworkSlot] = [slot for slot in ARTWORK_SLOTS if slot not in item.artworks]
        if not missing:
            return item.artworks

        self._load_title_page(item, usage)
        page = item.page
        try:
            for slot in missing:
                if page is None:
                    item.artworks[slot] = None
                elif slot == "poster":
                    item.artworks[slot] = get_poster_url(
                        page, item.url, fetch_collection=lambda url: self._get_page(url, usage, is_crew=True)
                    )
                elif slot == "background":
                    item.artworks[slot] = get_background_url(page)
                else:
                    item.artworks[slot] = get_logo_url(page)
            if page is not None and not item.title and any(item.artworks.values()):
                attributes = parse_attributes(page)
                title = attributes.get("name") if attributes else None
                if isinstance(title, str) and title.strip():
                    item.title = title
        finally:
            item.page = None
        return item.artworks
