from __future__ import annotations

from client.apple_tv.item import AppleTVItem
from client.apple_tv.search_utils import parse_release_year, parse_search_title


def parse_brave_item(result: dict) -> AppleTVItem | None:
    url = result.get("url")
    if not isinstance(url, str):
        return None

    movie = result.get("movie")
    movie = movie if isinstance(movie, dict) else {}
    release = movie.get("release")
    raw_directors = movie.get("directors")
    directors = ()
    if isinstance(raw_directors, list):
        directors = tuple(
            director["name"]
            for director in raw_directors
            if isinstance(director, dict)
            and isinstance(director.get("name"), str)
            and director["name"].strip()
        )

    return AppleTVItem(
        url=url,
        title=parse_search_title(movie.get("name") or result.get("title")),
        directors=directors,
        release_year=parse_release_year(release),
    )
