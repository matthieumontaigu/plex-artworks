from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

if TYPE_CHECKING:
    from bs4 import BeautifulSoup

    from client.apple_tv.attributes import Attributes
    from models.artworks import ArtworkSlot


@dataclass(slots=True)
class AppleTVItem:
    url: str
    title: str | None = None
    directors: tuple[str, ...] = ()
    release_year: int | None = None
    page: BeautifulSoup | None = field(default=None, repr=False, compare=False)
    attributes: Attributes | None = None
    artworks: dict[ArtworkSlot, str | None] | None = None
    page_unavailable: bool = field(default=False, init=False, repr=False, compare=False)

    @property
    def language(self) -> str | None:
        return next(iter(parse_qs(urlsplit(self.url).query).get("l", [])), None)
