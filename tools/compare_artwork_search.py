from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from client.apple_tv.scoring import AppleTVScorer
from client.search import SearchEngine, SearchUsage
from models.artworks import ARTWORK_SLOTS
from models.target import Target
from services.artworks.search_config import build_search_engine, parse_storefronts
from services.provider.apple import AppleProvider
from utils.file_utils import load_json_file


def load_targets(path: Path, storefronts: dict[str, int]) -> list[Target]:
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or not entries:
        raise ValueError("Targets must be a non-empty JSON array.")

    targets = []
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"Target {index} must be a JSON object.")
        country = entry.get("country", next(iter(storefronts)))
        if not isinstance(country, str) or country.lower() not in storefronts:
            raise ValueError(f"Target {index} requires a configured preferred storefront.")
        country = country.lower()
        titles = entry.get("localized_titles")
        if titles is None and "title" in entry:
            titles = {country: entry["title"]}
        if not isinstance(titles, dict) or not titles or any(
            key.lower() not in storefronts or not isinstance(title, str) or not title.strip()
            for key, title in titles.items()
        ):
            raise ValueError(f"Target {index} needs titles keyed by configured storefronts.")
        titles = {key.lower(): title.strip() for key, title in titles.items()}
        if country not in titles:
            raise ValueError(f"Target {index} needs a title for its preferred storefront.")

        year = entry.get("year")
        directors = entry.get("directors", [])
        entity = entry.get("entity", "movie")
        if type(year) is not int or not 1 <= year <= 9999:
            raise ValueError(f"Target {index} requires an integer release year.")
        if not isinstance(directors, list) or any(
            not isinstance(name, str) or not name.strip() for name in directors
        ):
            raise ValueError(f"Target {index} directors must be an array of names.")
        if entity not in ("movie", "show"):
            raise ValueError(f"Target {index} entity must be 'movie' or 'show'.")
        targets.append(Target(
            {key: titles[key] for key in storefronts if key in titles},
            [name.strip() for name in directors], year, country, entity,
        ))
    return targets


def compare_engine(engine: SearchEngine, provider: AppleProvider, target: Target) -> dict:
    usage = SearchUsage()
    matches = engine.query(target, usage, apple_provider=provider)
    selected = {}
    for country in target.countries:
        match = matches.get(country)
        if match is None:
            continue
        needed = set(ARTWORK_SLOTS).difference(selected)
        cached = match.artworks
        if cached is None:
            cached = provider.get_artworks(match, usage)
        for slot in needed:
            if url := cached.get(slot):
                selected[slot] = {"url": url, "country": country}
        if len(selected) == len(ARTWORK_SLOTS):
            break
    return {
        "status": "error" if usage.errors else "match" if any(matches.values()) else "no_match",
        "matches": {
            country: {
                "item": {
                    "url": match.url,
                    "title": match.title,
                    "directors": match.directors,
                    "release_year": match.release_year,
                },
                "artworks": match.artworks,
            } if match else None for country, match in matches.items()
        },
        "artworks": {slot: selected.get(slot) for slot in ARTWORK_SLOTS},
        "complete": len(selected) == len(ARTWORK_SLOTS),
        "query_count": usage.queries.total(),
        "request_attempts": usage.attempts.total(),
        "apple_title_pages": usage.apple_title_pages,
        "apple_crew_pages": usage.apple_crew_pages,
        "errors": usage.errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare Brave and Agent Search on Apple TV targets.")
    parser.add_argument("--config-path", required=True, help="JSON config with both search backends")
    parser.add_argument("--targets-path", required=True, type=Path, help="JSON array of targets")
    args = parser.parse_args(argv)
    try:
        config = load_json_file(args.config_path)
        provider = AppleProvider(**config.get("apple_tv", {}))
        storefronts = parse_storefronts(config["artworks"]["retriever"]["countries"])
        targets = load_targets(args.targets_path, storefronts)
        scorer = AppleTVScorer()
        engines = {
            name: build_search_engine(name, config, storefronts, scorer)
            for name in ("brave", "agent_search")
        }
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))

    report = []
    failed = False
    for target in targets:
        results = {
            name: compare_engine(engine, provider, target) for name, engine in engines.items()
        }
        report.append({"target": asdict(target), **results})
        failed |= any(result["status"] == "error" for result in results.values())

    print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
