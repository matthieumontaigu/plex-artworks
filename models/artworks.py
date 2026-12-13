from typing import Literal, NotRequired, TypedDict


ArtworkSlot = Literal["poster", "background", "logo"]
ARTWORK_SLOTS: tuple[ArtworkSlot, ...] = ("poster", "background", "logo")


class Image(TypedDict):
    url: str
    country: str
    title: str
    source: str


class Metadata(TypedDict):
    value: str
    country: str


class Artworks(TypedDict):
    poster: Image | None
    background: Image | None
    logo: Image | None
    fallback_logo: NotRequired[Image]


def build_image(url: str | None, country: str, title: str, source: str) -> Image | None:
    if url is None:
        return None

    return {
        "url": url,
        "country": country,
        "title": title,
        "source": source,
    }


def build_metadata(value: str | None, country: str) -> Metadata | None:
    if value is None:
        return None

    return {
        "value": value,
        "country": country,
    }
