from __future__ import annotations

import os
from collections.abc import Mapping
from typing import NotRequired, TypedDict

from client.apple_tv.scoring import AppleTVScorer
from client.brave.search import BraveSearchEngine
from client.google.agent_search import AgentSearchEngine
from client.search import SearchEngine
from models.countries import get_language_code


class RetrieverConfig(TypedDict):
    countries: list[str] | dict[str, int]
    primary_search: str
    secondary_search: NotRequired[str | None]


def parse_storefronts(countries: list[str] | dict[str, int]) -> dict[str, int]:
    if isinstance(countries, list):
        if any(not isinstance(country, str) for country in countries):
            raise ValueError("Artwork storefronts must be country codes.")
        if len(set(countries)) != len(countries):
            raise ValueError("Artwork storefronts must be unique.")
        countries = {country: max(1, 10 - rank) for rank, country in enumerate(countries)}
    if not isinstance(countries, dict) or not countries:
        raise ValueError("Configure at least one artwork storefront.")
    for country, weight in countries.items():
        get_language_code(country)
        if type(weight) is not int or not 1 <= weight <= 10:
            raise ValueError(f"Storefront weight for {country} must be an integer from 1 to 10.")
    return countries


def build_search_engine(
    backend: str, config: Mapping, storefronts: Mapping[str, int], scorer: AppleTVScorer
) -> SearchEngine:
    if backend == "brave":
        settings = config.get("brave_search", {})
        return BraveSearchEngine(
            _setting(settings, "api_key", "brave_search"), storefronts, scorer
        )
    if backend == "agent_search":
        settings = config.get("agent_search", {})
        return AgentSearchEngine(
            _setting(settings, "api_key", backend),
            _setting(settings, "project_id", backend),
            _setting(settings, "app_id", backend),
            scorer,
        )
    raise ValueError(f"Unknown artwork search backend: {backend!r}.")


def _setting(settings: Mapping, key: str, section: str) -> str:
    if not isinstance(settings, Mapping):
        raise ValueError(f"Configure {section} as an object.")
    value = settings.get(key)
    env_name = settings.get(f"{key}_env")
    if not value and env_name:
        if not isinstance(env_name, str):
            raise ValueError(f"Configure {section}.{key}_env as an environment variable name.")
        value = os.getenv(env_name)
        if not value:
            raise ValueError(f"Set {env_name} for {section}.{key}.")
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Configure {section}.{key} or {section}.{key}_env.")
    return value.strip()
