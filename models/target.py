from dataclasses import dataclass


@dataclass(slots=True)
class Target:
    localized_titles: dict[str, str]
    directors: list[str]
    year: int
    country: str
    entity: str  # "movie" | "show"

    @property
    def countries(self) -> tuple[str, ...]:
        """Search the preferred storefront first, then the remaining configured order."""
        return tuple(sorted(self.localized_titles, key=lambda country: country != self.country))

    def for_country(self, country: str) -> "Target":
        title = self.localized_titles.get(country)
        return Target({country: title} if title else {}, self.directors, self.year, country, self.entity)
