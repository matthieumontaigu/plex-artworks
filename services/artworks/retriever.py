from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from client.apple_tv.item import AppleTVItem
from client.apple_tv.scoring import candidate_country
from client.apple_tv.search_utils import normalize_url
from client.search import SearchUsage
from models.artworks import ARTWORK_SLOTS, Artworks, Image, build_image
from models.target import Target
from services.artworks.fallback_logo import FallbackLogoProvider

if TYPE_CHECKING:
    from client.search import SearchEngine
    from models.movie import Movie
    from services.localizer.localizer import Localizer
    from services.provider.apple import AppleProvider
    from services.provider.logo.base import LogoProvider

logger = logging.getLogger(__name__)


class ArtworksRetriever:
    def __init__(
        self,
        provider: AppleProvider,
        localizer: Localizer,
        countries_priority: list[str],
        primary_search: SearchEngine,
        *,
        secondary_search: SearchEngine | None = None,
        fallback_logo_provider: LogoProvider | None = None,
    ) -> None:
        if not countries_priority:
            raise ValueError("At least one country must be specified.")
        if (
            secondary_search is not None
            and primary_search.name == secondary_search.name
        ):
            raise ValueError("Primary and secondary artwork search must be different.")

        self.provider = provider
        self.localizer = localizer
        self.countries_priority = countries_priority
        self.primary_search = primary_search
        self.secondary_search = secondary_search
        self.fallback_logo_provider = (
            FallbackLogoProvider(fallback_logo_provider)
            if fallback_logo_provider
            else None
        )

    def get_country_rank(self, country: str) -> int:
        try:
            return self.countries_priority.index(country)
        except ValueError:
            return len(self.countries_priority)

    def retrieve(self, movie: Movie) -> tuple[Artworks, int, str | None]:
        """Run a normal search and include the best storefront's matched URL."""
        usage = SearchUsage()
        artworks, matched_url = self._search(movie, usage)
        return self._finish_retrieval(movie, artworks, usage, matched_url)

    def is_preferred_apple_url(self, url: str) -> bool:
        return candidate_country(url, "movie") == self.countries_priority[0]

    def retrieve_from_url(
        self, movie: Movie, url: str
    ) -> tuple[Artworks, int, str | None]:
        """Try the preferred storefront URL before falling back to normal search."""
        if not self.is_preferred_apple_url(url):
            return self.retrieve(movie)

        country = self.countries_priority[0]
        usage = SearchUsage()
        item = AppleTVItem(
            normalize_url(url, country=country),
            title=movie["title"] if country == movie["metadata_country"] else None,
        )
        try:
            slots = self.provider.get_artworks(item, usage)
        except Exception as error:
            usage.errors.append(f"Apple TV artwork extraction: {type(error).__name__}")
        else:
            if any(slots.values()):
                title = item.title or movie["title"]
                artworks: Artworks = {"poster": None, "background": None, "logo": None}
                for slot in ARTWORK_SLOTS:
                    image = build_image(slots.get(slot), country, title, self.provider.name)
                    self.update_image(artworks, slot, image)
                return self._finish_retrieval(movie, artworks, usage, item.url)

        retained_url = item.url if usage.errors or not item.page_unavailable else None
        artworks, matched_url = self._search(movie, usage)
        return self._finish_retrieval(
            movie, artworks, usage, matched_url or retained_url
        )

    def _search(self, movie: Movie, usage: SearchUsage) -> tuple[Artworks, str | None]:
        titles = self.localizer.get_localized_titles(movie, self.countries_priority)
        target = Target(
            titles,
            movie["director"],
            movie["year"],
            self.countries_priority[0],
            "movie",
        )
        artworks, matches = self.retrieve_target(target, usage)
        return artworks, self._preferred_match_url(target, matches)

    @staticmethod
    def _preferred_match_url(
        target: Target, matches: dict[str, AppleTVItem | None]
    ) -> str | None:
        for country in target.countries:
            item = matches.get(country)
            if item is not None:
                return item.url
        return None

    def _finish_retrieval(
        self,
        movie: Movie,
        artworks: Artworks,
        usage: SearchUsage,
        retained_url: str | None,
    ) -> tuple[Artworks, int, str | None]:
        if self.fallback_logo_provider:
            fallback_logo = self.fallback_logo_provider.get_logo(movie, artworks)
            self.update_image(artworks, "fallback_logo", fallback_logo)

        for error in usage.errors:
            logger.warning("Artwork retrieval for %r: %s", movie["title"], error)
        logger.info(
            "Artwork retrieval for %r: search queries=%s attempts=%s Apple title pages=%d crew pages=%d",
            movie["title"],
            dict(usage.queries),
            dict(usage.attempts),
            usage.apple_title_pages,
            usage.apple_crew_pages,
        )
        return artworks, usage.queries.total(), retained_url

    def retrieve_target(
        self, target: Target, usage: SearchUsage
    ) -> tuple[Artworks, dict[str, AppleTVItem | None]]:
        matches = self.primary_search.query(target, usage, apple_provider=self.provider)
        self._run_secondary_search(target, matches, usage)
        return self._extract_artworks(target, matches, usage), matches

    def _run_secondary_search(
        self, target: Target, matches: dict[str, AppleTVItem | None], usage: SearchUsage
    ) -> None:
        if self.secondary_search is None:
            return

        missing_countries = [
            country
            for country in self.countries_priority[:2]
            if country in target.localized_titles
            and country in matches
            and matches[country] is None
        ]
        if not missing_countries:
            return

        fallback_target = replace(
            target,
            localized_titles={
                country: target.localized_titles[country]
                for country in missing_countries
            },
            country=missing_countries[0],
        )
        fallback = self.secondary_search.query(
            fallback_target, usage, apple_provider=self.provider
        )
        for country in missing_countries:
            item = fallback.get(country)
            if item is not None:
                matches[country] = item

    def _extract_artworks(
        self, target: Target, matches: dict[str, AppleTVItem | None], usage: SearchUsage
    ) -> Artworks:
        artworks: Artworks = {"poster": None, "background": None, "logo": None}
        for country in target.countries:
            match = matches.get(country)
            if match is None:
                continue
            needed = {slot for slot in ARTWORK_SLOTS if artworks[slot] is None}
            cached = match.artworks
            if cached is None:
                cached = self.provider.get_artworks(match, usage)

            for slot in ARTWORK_SLOTS:
                if slot in needed:
                    image = build_image(
                        cached.get(slot),
                        country,
                        target.localized_titles[country],
                        self.provider.name,
                    )
                    self.update_image(artworks, slot, image)
            if self.is_complete(artworks):
                break

        return artworks

    def update_image(
        self, artworks: Artworks, artwork_name: str, new_image: Image | None
    ) -> None:
        if new_image is None or artworks.get(artwork_name) is not None:
            return
        artworks[artwork_name] = new_image
        logger.info(
            "→ Found %s %s %s for %r",
            new_image["source"],
            new_image["country"].upper(),
            artwork_name,
            new_image["title"],
        )

    @staticmethod
    def is_complete(artworks: Artworks) -> bool:
        return all(artworks[key] for key in ARTWORK_SLOTS)
