from __future__ import annotations

from typing import TYPE_CHECKING

from models.countries import get_language_code

if TYPE_CHECKING:
    from client.tmdb.api import TMDBAPIRequester
    from models.movie import Movie


class Localizer:
    """
    Handles localization and translation of movie titles across countries.

    This class resolves a movie title into its localized version for a specific country
    using TMDB as the primary source of translation data.
    """

    def __init__(self, tmdb_api_requester: TMDBAPIRequester) -> None:
        """
        Args:
            tmdb_api_requester:
                Instance of TMDBAPIRequester used to query movie information from TMDB.
        """
        self.tmdb_api_requester = tmdb_api_requester

    def get_localized_title(self, movie: Movie, country: str) -> str | None:
        if country == movie["metadata_country"]:
            return movie["title"]

        tmdb_id = movie["tmdb_id"]
        if not tmdb_id:
            return None

        localized_title = self.get_country_title(tmdb_id, country)
        return localized_title

    def get_localized_titles(self, movie: Movie, countries: list[str]) -> dict[str, str]:
        titles: dict[str, str] = {}
        by_language: dict[str, str | None] = {}
        for country in countries:
            if country == movie["metadata_country"] or not movie["tmdb_id"]:
                title = self.get_localized_title(movie, country)
            else:
                language = get_language_code(country)
                if language not in by_language:
                    by_language[language] = self.get_localized_title(movie, country)
                title = by_language[language]
            if title:
                titles[country] = title
        return titles

    def get_country_title(self, movie_id: int, country: str) -> str | None:
        """
        Retrieve the localized movie title for a given country.

        Args:
            movie_id: TMDB movie ID.
            country: Target country code (e.g. 'fr', 'us', 'de').

        Returns:
            The localized title string, or None if not found.
        """
        language = get_language_code(country)
        return self.get_language_title(movie_id, language)

    def get_country_release_date(self, movie_id: int, country: str) -> str | None:
        """
        Retrieve the localized movie release date for a given country.

        Args:
            movie_id: TMDB movie ID.
            country: Target country code (e.g. 'fr', 'us', 'de').
        """
        country_iso_3167 = country.upper()
        return self.tmdb_api_requester.get_release_date(movie_id, country_iso_3167)

    def get_language_title(self, movie_id: int, language: str) -> str | None:
        """Fetch the localized movie title from TMDB for a given language."""
        return self.tmdb_api_requester.get_movie_title(movie_id, language)
