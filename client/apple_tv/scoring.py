from __future__ import annotations

import re
from collections.abc import Iterable
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from client.apple_tv.search_utils import norm_text, similarity

if TYPE_CHECKING:
    from client.apple_tv.item import AppleTVItem
    from models.target import Target

VALIDATION_SCORE = 2.5
STRONG_SCORE = 4.0
CANONICAL_RE = re.compile(r"^/([a-z]{2,3})/(show|movie)/(.+/)?umc\.cm[cp]\.[\w.]+/?$")
DISALLOWED_PATH = re.compile(
    r"/sporting-event/|/collection/(trailers|related|bonus-content|clubs|spotlight|other-games)/"
)


def candidate_country(url: str, entity: str) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or parts.netloc != "tv.apple.com":
        return None
    if "ctx_shelf=edt.shelf.PersonShelf1" in parts.query:
        return None
    if DISALLOWED_PATH.search(parts.path):
        return None
    match = CANONICAL_RE.fullmatch(parts.path)
    if match is None or match[2] != entity:
        return None
    return match[1]


class AppleTVScorer:
    """Rank parsed title metadata without doing any network I/O."""

    def __init__(self, *, title_threshold: float = 0.75) -> None:
        self.title_threshold = title_threshold

    @staticmethod
    def exact_title_match(item: AppleTVItem, target: Target, country: str) -> bool:
        title = target.localized_titles.get(country)
        return bool(
            title and item.title
            and candidate_country(item.url, target.entity) == country
            and similarity(title, item.title) == 1.0
        )

    def best_match(
        self, candidates: Iterable[AppleTVItem], target: Target, country: str, *,
        stop_at_strong_score: bool = False,
    ) -> AppleTVItem | None:
        best: AppleTVItem | None = None
        best_score = 0.0
        strong_score = STRONG_SCORE if target.directors else STRONG_SCORE - 1.0
        for item in candidates:
            score = self.compute(item, target, country)
            if score is not None and score >= VALIDATION_SCORE and score > best_score:
                best, best_score = item, score
                if stop_at_strong_score and score >= strong_score:
                    break
        return best

    def compute(
        self, item: AppleTVItem, target: Target, country: str
    ) -> float | None:
        title = target.localized_titles.get(country)
        if not title or candidate_country(item.url, target.entity) != country:
            return None

        title_score = get_title_score(title, item.title, self.title_threshold)
        director_score = max(
            (get_director_score(target.directors, name) for name in item.directors),
            default=0.0,
        )
        year_score = get_year_score(target.year, item.release_year)

        if min(title_score, director_score, year_score) < 0:
            return None
        return title_score + director_score + year_score


def get_title_score(target_title: str, title: str | None, threshold: float) -> float:
    if not title:
        return 0.0

    similarity_score = similarity(target_title, title)
    if similarity_score < 0.5:
        return -1.0
    if similarity_score < threshold:
        return 0.0
    return similarity_score * 2.0


def get_year_score(target_year: int, year: int | None) -> float:
    if year is None:
        return 0.0
    if target_year <= year <= target_year + 1:
        return 1.0
    if year < target_year - 2 or year > target_year + 2:
        return -1.0
    return 0.0


def get_director_score(target_directors: list[str], director: str | None) -> float:
    """
    Compute a signed score for director similarity.

    Returns:
        1.0  → strong match (director clearly matches one of the targets)
        0.0  → uncertain or no information
       -1.0  → strong mismatch (different people, avoid false positives)
    """
    if not target_directors or not director or director == "Unknown":
        return 0.0

    # Normalize and flatten
    director_norm = norm_text(director)
    if not director_norm:
        return 0.0

    # Strong match if any target is included in candidate string
    for target_director in target_directors:
        target_norm = norm_text(target_director)
        if not target_norm:
            continue
        if similarity(target_norm, director_norm) >= 0.9:
            return 1.0

    # Otherwise aggregate all targets into one string
    target_combined = "".join(norm_text(d) for d in target_directors)
    sim = similarity(target_combined, director_norm)

    return -1.0 if sim < 0.5 else 0.0
