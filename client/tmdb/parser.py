from collections.abc import Collection
from typing import TypedDict, cast

_NETFLIX_PROVIDER_IDS = {8, 175, 1796}  # Netflix, Netflix Kids, Netflix Standard with Ads

"""
{
    "iso_3166_1": "BG",
    "release_dates": [
        {
            "certification": "c",
            "descriptors": [],
            "iso_639_1": "",
            "note": "",
            "release_date": "2012-08-28T00:00:00.000Z",
            "type": 3,
        }
    ],
}
"""


class ReleaseDate(TypedDict):
    certification: str
    descriptors: list[str]
    iso_639_1: str
    note: str
    release_date: str
    type: int


class CountryInfo(TypedDict):
    iso_3166_1: str
    release_dates: list[ReleaseDate]


def get_country_release_date(
    results: list[CountryInfo], country_code: str, type_order: list[int] = [3, 4, 5]
) -> str | None:
    for country_info in results:
        if country_info["iso_3166_1"] == country_code:
            return get_first_release_date(country_info["release_dates"], type_order)
    return None


def get_first_release_date(
    release_dates: list[ReleaseDate], type_order: list[int] = [3, 4, 5]
) -> str | None:
    """
    Release	Type
    Premiere	1
    Theatrical (limited)	2
    Theatrical	3
    Digital	4
    Physical	5
    TV	6
    """
    by_type: dict[int, str] = {rd["type"]: rd["release_date"] for rd in release_dates}
    for t in type_order:
        if t in by_type:
            return by_type[t]
    return None


def is_netflix_only_in_countries(response: dict, countries: Collection[str]) -> bool:
    results = response.get("results")
    return bool(countries) and isinstance(results, dict) and all(
        _has_only_netflix(results.get(country.upper())) for country in countries
    )


def _has_only_netflix(country_result: object) -> bool:
    if not isinstance(country_result, dict):
        return False

    found_netflix = False
    for offer_type, offers in country_result.items():
        if offer_type == "link":
            continue
        if not isinstance(offers, list):
            return False
        for offer in offers:
            provider_id = offer.get("provider_id") if isinstance(offer, dict) else None
            if type(provider_id) is not int or provider_id not in _NETFLIX_PROVIDER_IDS:
                return False
            found_netflix = True

    return found_netflix
