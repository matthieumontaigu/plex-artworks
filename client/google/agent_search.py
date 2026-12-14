from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import replace
from itertools import islice
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from client.apple_tv.scoring import AppleTVScorer
from client.apple_tv.search_utils import normalize_url
from client.google.parser import parse_agent_search_item
from client.search import SearchEngine, SearchHTTPClient, SearchUsage
from models.artworks import ARTWORK_SLOTS

if TYPE_CHECKING:
    import requests

    from client.apple_tv.item import AppleTVItem
    from models.target import Target
    from services.provider.apple import AppleProvider

logger = logging.getLogger(__name__)


class AgentSearchEngine(SearchEngine):
    """Discovery Engine SearchLite client for a global Basic website search app."""

    name = "agent_search"

    def __init__(
        self,
        api_key: str,
        project_id: str,
        app_id: str,
        scorer: AppleTVScorer,
        *,
        session: requests.Session | None = None,
        min_interval_s: float = 0.5,
        timeout_s: float = 20.0,
    ) -> None:
        if not all(value and value.strip() for value in (api_key, project_id, app_id)):
            raise ValueError(
                "Agent Search API key, project ID, and app ID are required."
            )
        self.scorer = scorer
        self.http = SearchHTTPClient(self.name, session, min_interval_s)
        self.timeout_s = timeout_s
        self.api_key = api_key
        self.serving_config = (
            f"projects/{project_id}/locations/global/collections/default_collection"
            f"/engines/{app_id}/servingConfigs/default_search"
        )
        self.endpoint = f"https://discoveryengine.googleapis.com/v1/{self.serving_config}:searchLite"

    def query(
        self,
        target: Target,
        usage: SearchUsage | None = None,
        *,
        apple_provider: AppleProvider | None = None,
    ) -> dict[str, AppleTVItem | None]:
        if apple_provider is None:
            raise ValueError("Agent Search requires an Apple provider.")
        usage = usage if usage is not None else SearchUsage()
        matches: dict[str, AppleTVItem | None] = {}
        needed = set(ARTWORK_SLOTS)
        for country, candidates in self._search_candidates_by_country(target, usage):
            errors_before = len(usage.errors)
            item = self.scorer.best_match(
                self._enrich_candidates(
                    candidates, target, country, apple_provider, usage
                ),
                target,
                country,
                stop_at_strong_score=True,
            )
            if item is None:
                if len(usage.errors) == errors_before:
                    matches[country] = None
                continue

            logger.info(
                "Best match title=%r year=%s directors=%s country=%s",
                item.title,
                item.release_year,
                item.directors,
                country,
            )
            artworks = apple_provider.get_artworks(item, usage)
            matches[country] = item
            needed.difference_update(slot for slot, url in artworks.items() if url)
            if not needed:
                break
        return matches

    def _enrich_candidates(
        self,
        candidates: list[AppleTVItem],
        target: Target,
        country: str,
        apple_provider: AppleProvider,
        usage: SearchUsage,
    ) -> Iterator[AppleTVItem]:
        for url, candidate in islice(
            self._iter_exact_title_matches(candidates, target, country), 3
        ):
            item = apple_provider.enrich(replace(candidate, url=url), usage)
            if item is not None:
                logger.info(
                    "Enriched candidate title=%r year=%s directors=%s country=%s",
                    item.title,
                    item.release_year,
                    item.directors,
                    country,
                )
                yield item

    def _iter_exact_title_matches(
        self, candidates: list[AppleTVItem], target: Target, country: str
    ) -> Iterator[tuple[str, AppleTVItem]]:
        matches_by_id: dict[str, tuple[str, AppleTVItem]] = {}
        for candidate in candidates:
            if not self.scorer.exact_title_match(candidate, target, country):
                continue
            url = normalize_url(
                candidate.url,
                keep_language=not (country == "us" and candidate.language == "es"),
            )
            parts = urlsplit(url)
            content_id = parts.path.rsplit("/", 1)[-1]
            previous = matches_by_id.get(content_id)
            # Keep the first content ID's rank, preferring its default storefront URL.
            if previous is None or (not parts.query and urlsplit(previous[0]).query):
                matches_by_id[content_id] = url, candidate
        yield from matches_by_id.values()

    def _search_candidates_by_country(
        self, target: Target, usage: SearchUsage
    ) -> Iterator[tuple[str, list[AppleTVItem]]]:
        for country in target.countries:
            body = {
                "servingConfig": self.serving_config,
                "query": target.localized_titles[country],
                "pageSize": 10,
                "filter": f'siteSearch:"https://tv.apple.com/{country}/{target.entity}"',
            }
            payload = self.http.request_json(
                usage,
                lambda: self.http.session.post(
                    self.endpoint,
                    headers={"X-Goog-Api-Key": self.api_key},
                    json=body,
                    timeout=self.timeout_s,
                    allow_redirects=False,
                ),
                scope=country,
            )
            if payload is None:
                continue

            candidates = self._parse_candidates(payload)
            if candidates is None:
                usage.errors.append(f"agent_search ({country}): invalid results")
                continue

            for candidate in candidates:
                logger.info(
                    "Found candidate title=%r country=%s", candidate.title, country
                )
            yield country, candidates

    @staticmethod
    def _parse_candidates(payload: dict) -> list[AppleTVItem] | None:
        results = payload.get("results", [])
        if not isinstance(results, list):
            return None

        candidates = []
        for result in results:
            item = parse_agent_search_item(result)
            if item is not None:
                candidates.append(item)
        return candidates
