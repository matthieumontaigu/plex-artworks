from __future__ import annotations

import logging
import time
from collections.abc import Iterable
from typing import TYPE_CHECKING

from client.tmdb.parser import is_netflix_only_in_countries
from services.search_quota import SearchQuota, search_quota_scope

if TYPE_CHECKING:
    from client.plex.manager import PlexManager
    from client.tmdb.api import TMDBAPIRequester
    from models.movie import Movie
    from services.artworks.updater import ArtworksUpdater
    from services.metadata.updater import MetadataUpdater
    from storage.movies_cache import MoviesCache

logger = logging.getLogger(__name__)


class RecentlyAddedTask:
    """
    Task that updates artworks for newly added Plex movies.

    Responsibilities:
    - Retrieve newly added Plex movies
    - Use ArtworksUpdater to update their artworks
    - Manage its own cache to avoid reprocessing
    """

    def __init__(
        self,
        plex_manager: PlexManager,
        artworks_updater: ArtworksUpdater,
        metadata_updater: MetadataUpdater,
        recently_added_cache: MoviesCache,
        missing_artworks_cache: MoviesCache,
        sleep_interval: float = 1.0,
        *,
        search_quota: SearchQuota | None = None,
        tmdb_requester: TMDBAPIRequester | None = None,
        countries: Iterable[str] = (),
    ) -> None:
        self.plex_manager = plex_manager
        self.artworks_updater = artworks_updater
        self.sleep_interval = sleep_interval
        self.metadata_updater = metadata_updater
        self.recent_cache = recently_added_cache
        self.missing_cache = missing_artworks_cache
        self.search_quota = search_quota
        self.tmdb_requester = tmdb_requester
        self.countries = tuple(countries)

    def run(self) -> None:
        self.recent_cache.load()
        self.missing_cache.load()

        recently_added_movies = self.plex_manager.get_recently_added_movies()
        if not recently_added_movies:
            logger.info("No recently added movies found.")
            return

        with search_quota_scope(self.search_quota, "recently_added"):
            for movie in recently_added_movies:
                if movie in self.recent_cache:
                    continue

                self.process_movie(movie)

                time.sleep(self.sleep_interval)

        # Trim cache so only the most recent movies remain relevant
        last_movie = recently_added_movies[-1]
        self.recent_cache.clear(last_movie)

        self.recent_cache.save()
        self.missing_cache.save()

    def process_movie(self, movie: Movie) -> None:
        tmdb_id = self.plex_manager.get_tmdb_id(movie["plex_movie_id"])
        if not tmdb_id:
            logger.warning(
                f"Movie {movie['title']} is not matched in TMDB. Skipping it for now."
            )
            return

        movie["tmdb_id"] = tmdb_id
        if self.tmdb_requester is not None and self.countries:
            watch_providers = self.tmdb_requester.get_movie_watch_providers(tmdb_id)
            if is_netflix_only_in_countries(watch_providers, self.countries):
                logger.info(
                    "Skipping artwork search for %s: Netflix is the sole provider in %s "
                    "according to JustWatch via TMDB",
                    movie["title"],
                    ", ".join(self.countries),
                )
                self.metadata_updater.update_release_date(movie)
                self.recent_cache.add(movie)
                return

        status, artworks, search_count = self.artworks_updater.update(movie, None)
        logger.debug(f"Search queries used for '{movie['title']}': {search_count}")

        if status == "upload_failed":
            logger.warning(f"✗ Upload failed for {movie['title']}")
            return

        self.metadata_updater.update_release_date(movie)
        self.recent_cache.add(movie)

        if status == "success":
            logger.info(f"✓ Complete artworks found for {movie['title']}")
            return

        movie_with_artworks = movie.copy()
        movie_with_artworks["artworks"] = artworks
        self.missing_cache.add(movie_with_artworks)

        if status == "empty_artworks":
            logger.info(f"⚠ No artworks found for {movie['title']}")
        elif status == "imperfect_artworks":
            logger.info(f"⚠ Incomplete artworks found for {movie['title']}")
