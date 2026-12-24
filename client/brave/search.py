from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from client.apple_tv.item import AppleTVItem
from client.apple_tv.scoring import AppleTVScorer, candidate_country
from client.apple_tv.search_utils import normalize_url, strip_accents
from client.brave.parser import parse_brave_item
from client.search import SearchEngine, SearchHTTPClient, SearchUsage

if TYPE_CHECKING:
    import requests

    from models.target import Target
    from services.provider.apple import AppleProvider

ENDPOINT = "https://api.search.brave.com/res/v1/web/search"
logger = logging.getLogger(__name__)


class BraveSearchEngine(SearchEngine):
    name = "brave"

    def __init__(
        self,
        api_key: str,
        country_weights: Mapping[str, int],
        scorer: AppleTVScorer,
        *,
        session: requests.Session | None = None,
        min_interval_s: float = 0.5,
        timeout_s: float = 20.0,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("Brave Search API key is required.")
        if not country_weights or any(
            type(weight) is not int or not 1 <= weight <= 10
            for weight in country_weights.values()
        ):
            raise ValueError("Brave storefront weights must be integers from 1 to 10.")
        self.scorer = scorer
        self.http = SearchHTTPClient(self.name, session, min_interval_s)
        self.timeout_s = timeout_s
        self.api_key = api_key
        self.country_weights = dict(country_weights)

    @staticmethod
    def _build_query(titles: Iterable[str]) -> str:
        seen: set[str] = set()
        phrases: list[str] = []
        for title in titles:
            title = " ".join(title.replace('"', " ").split())
            title = strip_accents(title, compatibility=False)
            if title and title not in seen:
                seen.add(title)
                phrases.append(f'"{title}"')
        return " OR ".join(phrases)

    def query(
        self,
        target: Target,
        usage: SearchUsage | None = None,
        *,
        apple_provider: AppleProvider | None = None,
    ) -> dict[str, AppleTVItem | None]:
        usage = usage if usage is not None else SearchUsage()
        countries = tuple(
            country for country in target.countries if country in self.country_weights
        )
        if not countries:
            return {}

        payload = self._request_candidates(target, countries, usage)
        if payload is None:
            return {}

        candidates_by_country = self._parse_candidates(
            payload, countries, target.entity, usage
        )
        if candidates_by_country is None:
            return {}

        return self._score_candidates(candidates_by_country, target)

    def _request_candidates(
        self, target: Target, countries: tuple[str, ...], usage: SearchUsage
    ) -> dict | None:
        query = self._build_query(
            target.localized_titles[country] for country in countries
        )
        if not query:
            return None
        if len(query) > 600 or len(query.split()) > 75:
            usage.errors.append("brave: localized titles exceed the query size limit")
            return None

        rules = [
            f"|https://tv.apple.com/{country}/{target.entity}/$boost={self.country_weights[country]}"
            for country in countries
        ]
        params = {
            "q": query,
            "country": target.country.upper(),
            "goggles": "\n".join([*rules, "$discard"]),
            "result_filter": "web",
            "count": 20,
            "text_decorations": "false",
            "extra_snippets": "false",
        }
        return self.http.request_json(
            usage,
            lambda: self.http.session.get(
                ENDPOINT,
                headers={"X-Subscription-Token": self.api_key},
                params=params,
                timeout=self.timeout_s,
                allow_redirects=False,
            ),
            scope=",".join(countries),
        )

    @staticmethod
    def _parse_candidates(
        payload: dict, countries: tuple[str, ...], entity: str, usage: SearchUsage
    ) -> dict[str, list[AppleTVItem]] | None:
        web = payload.get("web", {})
        results = web.get("results", []) if isinstance(web, dict) else None
        if not isinstance(results, list):
            usage.errors.append("brave: invalid web results")
            return None

        candidates_by_country: dict[str, list[AppleTVItem]] = {
            country: [] for country in countries
        }
        for position, result in enumerate(results, start=1):
            if not isinstance(result, dict):
                continue
            item = parse_brave_item(result)
            if item is None:
                continue
            country = candidate_country(item.url, entity)
            logger.info(
                "Candidate #%d title=%r year=%s directors=%s country=%s",
                position,
                item.title,
                item.release_year,
                item.directors,
                country,
            )
            if country in candidates_by_country:
                candidates_by_country[country].append(item)
        return candidates_by_country

    def _score_candidates(
        self, candidates_by_country: dict[str, list[AppleTVItem]], target: Target
    ) -> dict[str, AppleTVItem | None]:
        matches: dict[str, AppleTVItem | None] = {}
        for country, candidates in candidates_by_country.items():
            item = self.scorer.best_match(candidates, target, country)
            matches[country] = (
                replace(item, url=normalize_url(item.url, country=country)) if item else None
            )
            if item is not None:
                logger.info(
                    "Best match title=%r year=%s directors=%s country=%s",
                    item.title,
                    item.release_year,
                    item.directors,
                    country,
                )
        return matches
