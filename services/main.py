import argparse
import sqlite3
from pathlib import Path
from typing import NotRequired, TypedDict, cast

from client.apple_tv.scoring import AppleTVScorer
from client.plex.manager import PlexManager
from client.tmdb.api import TMDBAPIRequester
from services.artworks.retriever import ArtworksRetriever
from services.artworks.search_config import RetrieverConfig, build_search_engine, parse_storefronts
from services.artworks.selector import ArtworksSelector
from services.artworks.updater import ArtworksUpdater
from services.artworks.uploader import ArtworksUploader
from services.localizer.localizer import Localizer
from services.metadata.updater import MetadataUpdater
from services.provider.apple import AppleProvider
from services.provider.logo.tmdb import TMDBLogoProvider
from services.scheduler.schedules import get_schedule_from_config
from services.scheduler.task_scheduler import TaskSchedulerService
from services.search_quota import SearchQuota
from services.tasks.artworks_reverter_task import ArtworksReverterTask
from services.tasks.missing_artworks_task import MissingArtworksTask
from services.tasks.recently_added_task import RecentlyAddedTask
from storage.movies_cache import MoviesCache
from utils.file_utils import load_json_file
from utils.logger import setup_logging


class PlexConfig(TypedDict):
    plex_url: str
    plex_token: str
    metadata_country: str
    metadata_path: str


class TMDBConfig(TypedDict):
    api_token: str


class AppleTVConfig(TypedDict, total=False):
    min_interval_s: float
    jitter_s: float


class SelectorConfig(TypedDict):
    match_movie_title: bool
    match_logo_poster: bool
    target_source: str


class ReverterConfig(TypedDict):
    artworks_types: list[str]


class ArtworksConfig(TypedDict):
    retriever: RetrieverConfig
    selector: SelectorConfig
    reverter: ReverterConfig
    movies_sleep_interval: NotRequired[float]


class MissingArtworksTaskConfig(TypedDict):
    recent_threshold_days: int


class SearchQuotaConfig(TypedDict, total=False):
    brave: int
    agent_search: int
    window_s: int
    path: str


class ScheduleConfig(TypedDict):
    type: str
    params: tuple[int, ...]


class CacheConfig(TypedDict):
    cache_path: str
    retention_days: NotRequired[int]


class LogConfig(TypedDict):
    path: str
    level: str


class Config(TypedDict):
    plex: PlexConfig
    tmdb: TMDBConfig
    apple_tv: NotRequired[AppleTVConfig]
    brave_search: NotRequired[dict[str, str]]
    agent_search: NotRequired[dict[str, str]]
    artworks: ArtworksConfig
    missing_artworks_task: MissingArtworksTaskConfig
    search_quota: NotRequired[SearchQuotaConfig]
    schedules: dict[str, ScheduleConfig]
    cache: CacheConfig
    log: LogConfig


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Scheduled tasks for movie artworks.")
    parser.add_argument(
        "--config-path",
        required=True,
        help="Path to the JSON config file",
    )
    args = parser.parse_args()

    config_path = args.config_path
    config = cast(Config, load_json_file(config_path))

    retriever_config = config["artworks"]["retriever"]
    cache_path = config["cache"]["cache_path"]
    try:
        apple_provider = AppleProvider(**config.get("apple_tv", {}))
        storefronts = parse_storefronts(retriever_config["countries"])
        scorer = AppleTVScorer()
        primary_search = build_search_engine(
            retriever_config["primary_search"], config, storefronts, scorer
        )
        secondary_name = retriever_config.get("secondary_search")
        secondary_search = (
            build_search_engine(secondary_name, config, storefronts, scorer)
            if secondary_name else None
        )
        quota_config = config.get("search_quota", {})
        search_quota = SearchQuota(
            quota_config.get("path", Path(cache_path) / "search_quota.sqlite3"),
            brave=quota_config.get("brave", 33),
            agent_search=quota_config.get("agent_search", 100),
            window_s=quota_config.get("window_s", 24 * 60 * 60),
        )
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as error:
        parser.error(str(error))

    log_config = config["log"]
    setup_logging(log_config["path"], log_config["level"])

    plex_config = config["plex"]
    plex_manager = PlexManager(**plex_config)

    tmdb_config = config["tmdb"]
    tmdb_requester = TMDBAPIRequester(tmdb_config["api_token"])

    artworks_config = config["artworks"]
    sleep_interval = artworks_config.get("movies_sleep_interval", 1.0)

    missing_artworks_task_config = config["missing_artworks_task"]
    recent_threshold_days = missing_artworks_task_config["recent_threshold_days"]

    selector_config = artworks_config["selector"]
    artworks_selector = ArtworksSelector(**selector_config)

    localizer = Localizer(tmdb_requester)
    logo_provider = TMDBLogoProvider(tmdb_requester)
    artworks_retriever = ArtworksRetriever(
        apple_provider,
        localizer,
        list(storefronts),
        primary_search,
        secondary_search=secondary_search,
        fallback_logo_provider=logo_provider,
    )

    artworks_uploader = ArtworksUploader(plex_manager, upload_interval=1.0)
    artworks_updater = ArtworksUpdater(
        artworks_retriever, artworks_selector, artworks_uploader
    )

    metadata_updater = MetadataUpdater(plex_manager, localizer)

    cache_config = config["cache"]
    retention_days = cache_config.get("retention_days", 0)
    retention_seconds = retention_days * 86400

    recently_added_cache = MoviesCache(cache_path, "recently_added", retention_seconds)
    missing_artworks_cache = MoviesCache(cache_path, "missing_artworks")

    recently_added_task = RecentlyAddedTask(
        plex_manager,
        artworks_updater,
        metadata_updater,
        recently_added_cache,
        missing_artworks_cache,
        sleep_interval,
        search_quota=search_quota,
        tmdb_requester=tmdb_requester,
        countries=storefronts.keys(),
    )

    missing_artworks_task = MissingArtworksTask(
        plex_manager,
        artworks_updater,
        missing_artworks_cache,
        sleep_interval,
        recent_threshold_days,
        search_quota=search_quota,
    )

    reverter_config = artworks_config["reverter"]
    artwork_reverter_task = ArtworksReverterTask(plex_manager, **reverter_config)

    schedules = config["schedules"]
    tasks = [
        (
            "recently_added",
            recently_added_task.run,
            get_schedule_from_config(**schedules["recently_added"]),
        ),
        (
            "missing_artworks",
            missing_artworks_task.run,
            get_schedule_from_config(**schedules["missing_artworks"]),
        ),
        (
            "artworks_reverter",
            artwork_reverter_task.run,
            get_schedule_from_config(**schedules["artworks_reverter"]),
        ),
    ]
    scheduler = TaskSchedulerService(tasks)
    scheduler.start()
