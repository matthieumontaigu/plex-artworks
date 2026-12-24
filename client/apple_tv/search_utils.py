from __future__ import annotations

import html
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def parse_search_title(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    title = html.unescape(re.sub(r"</?(?:b|strong)>", "", value))
    title = re.sub(r"\s*[-–—][\s\u200e\u200f]*Apple TV(?:\s*\([^)]*\))?[\s\u200e\u200f]*$", "", title)
    return title.strip().strip("\u200e\u200f").strip() or None

# ---------- text normalization & similarity ----------


def strip_accents(s: str, *, compatibility: bool = True) -> str:
    form = "NFKD" if compatibility else "NFD"
    return "".join(
        ch for ch in unicodedata.normalize(form, s) if not unicodedata.combining(ch)
    )


def norm_text(s: str) -> str:
    s = html.unescape((s or "").strip().lower())
    s = strip_accents(s)
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def similarity(a: str, b: str) -> float:
    # Lightweight, deterministic similarity without external deps (SequenceMatcher).
    # You can swap for rapidfuzz if you prefer.
    from difflib import SequenceMatcher

    a_n, b_n = norm_text(a), norm_text(b)
    if not a_n or not b_n:
        return 0.0
    return SequenceMatcher(None, a_n, b_n).ratio()


# ---------- dates & URL helpers ----------


def parse_release_year(value: str | None) -> int | None:
    if not isinstance(value, str):
        return None
    match = re.search(r"(?<!\d)\d{4}(?!\d)", value)
    if match is None:
        return None
    return int(match.group()) or None


def normalize_url(
    url: str, *, keep_language: bool = True, country: str | None = None
) -> str:
    parts = urlsplit(url)
    language = [
        (key, value) for key, value in parse_qsl(parts.query)
        if keep_language and key == "l"
    ]
    if country == "us" and language and language[0] == ("l", "es"):
        language = []
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), urlencode(language), ""))
