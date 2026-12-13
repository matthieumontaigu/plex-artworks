from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from models.artworks import ARTWORK_SLOTS

if TYPE_CHECKING:
    from models.artworks import Artworks, Image
    from models.movie import Movie
    from services.artworks.retriever import ArtworksRetriever
    from services.artworks.selector import ArtworksSelector
    from services.artworks.uploader import ArtworksUploader

logger = logging.getLogger(__name__)


class ArtworksUpdater:
    """Coordinates the process of retrieving, matching, and uploading artworks."""

    def __init__(
        self,
        artworks_retriever: ArtworksRetriever,
        artworks_selector: ArtworksSelector,
        artworks_uploader: ArtworksUploader,
    ) -> None:
        self.retriever = artworks_retriever
        self.selector = artworks_selector
        self.uploader = artworks_uploader

    def process(self, movie: Movie) -> tuple[Artworks, bool, int]:
        """
        Fetch and upload artworks for a given movie.

        Returns:
            tuple[Artworks, bool, int]: The fetched artworks, whether the upload was
            successful, and the number of search queries consumed.
        """
        artworks, search_count = self.fetch(movie)
        uploaded = self.uploader.upload(movie, artworks)
        return artworks, uploaded, search_count

    def fetch(self, movie: Movie) -> tuple[Artworks, int]:
        artworks, search_count, _ = self.retriever.retrieve(movie)
        selected_artworks = self.selector.select(artworks, movie)
        return selected_artworks, search_count

    def has_preferred_apple_url(self, movie: Movie) -> bool:
        url = movie.get("apple_tv_url")
        return bool(url and self.retriever.is_preferred_apple_url(url))

    def update(
        self, movie: Movie, current_artworks: Artworks | None
    ) -> tuple[str, Artworks, int]:
        """
        Update a single movie's artworks.

        Returns:
            str: status among ["success", "imperfect_artworks", "identical_artworks", "upload_failed"]
        """
        cached_url = movie.get("apple_tv_url")
        if cached_url:
            artworks, search_count, apple_tv_url = self.retriever.retrieve_from_url(movie, cached_url)
        else:
            artworks, search_count, apple_tv_url = self.retriever.retrieve(movie)
        if apple_tv_url:
            movie["apple_tv_url"] = apple_tv_url
        else:
            movie.pop("apple_tv_url", None)
        if current_artworks is not None:
            for slot in ARTWORK_SLOTS:
                if not self._is_at_least_as_preferred(artworks[slot], current_artworks[slot]):
                    artworks[slot] = current_artworks[slot]
        new_artworks = self.selector.select(artworks, movie)

        if not self.are_better(new_artworks, current_artworks):
            return "unchanged_artworks", new_artworks, search_count

        uploaded = self.uploader.upload(movie, new_artworks)
        if not uploaded:
            return "upload_failed", new_artworks, search_count

        if self.selector.are_empty(new_artworks):
            return "empty_artworks", new_artworks, search_count

        if not self.selector.are_perfect(new_artworks, movie):
            return "imperfect_artworks", new_artworks, search_count

        return "success", new_artworks, search_count

    def are_better(
        self,
        new_artworks: Artworks,
        current_artworks: Artworks | None,
    ) -> bool:
        """Determine if the new artworks are better than the current ones."""
        if current_artworks == new_artworks:
            return False

        return current_artworks is None or self._is_at_least_as_preferred(
            new_artworks["poster"], current_artworks["poster"]
        )

    def _is_at_least_as_preferred(self, new: Image | None, current: Image | None) -> bool:
        if current is None:
            return True
        if new is None:
            return False

        current_rank = self.retriever.get_country_rank(current["country"])
        new_rank = self.retriever.get_country_rank(new["country"])
        return new_rank <= current_rank
