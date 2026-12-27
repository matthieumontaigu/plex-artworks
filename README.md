# plex-artworks

Personal Python utilities for keeping movie artwork and selected metadata in sync on a Plex server.

This repository is focused on a specific Plex workflow: use metadata from Apple TV and TMDB pages and APIs where available, choose the best artwork match, upload assets to Plex, and optionally update localized release dates.

## What is in this repository

- A scheduled service that processes recently added movies, movies with missing artwork, and artwork reverts
- A CLI tool for updating a single Plex item from an Apple TV page
- Supporting clients for Plex, Apple TV, TMDB, Brave Search, Agent Search, caching, and scheduling

## Repository layout

- `services/main.py`: entry point for the long-running scheduler service
- `tools/plex_updater.py`: one-off CLI for updating a single Plex item
- `client/`: integration code for Plex and supported metadata providers
- `services/`: artwork retrieval, selection, upload, localization, and scheduled tasks
- `storage/`: cache helpers for scheduled runs

## Configuration

The scheduler and the CLI tool both read a JSON config file.

Example:

```json
{
  "plex": {
    "plex_url": "http://your-plex-server:32400",
    "plex_token": "your-plex-token",
    "metadata_country": "us",
    "metadata_path": "/config/metadata"
  },
  "tmdb": {
    "api_token": "your-tmdb-api-token"
  },
  "apple_tv": {
    "min_interval_s": 1.0,
    "jitter_s": 0.5
  },
  "brave_search": {
    "api_key_env": "BRAVE_SEARCH_API_KEY"
  },
  "agent_search": {
    "project_id": "your-cloud-project-id",
    "app_id": "your-agent-search-app-id",
    "api_key_env": "AGENT_SEARCH_API_KEY"
  },
  "artworks": {
    "retriever": {
      "countries": {"fr": 10, "us": 9, "gb": 8, "be": 7},
      "primary_search": "brave",
      "secondary_search": "agent_search"
    },
    "selector": {
      "match_movie_title": true,
      "match_logo_poster": true,
      "target_source": "apple"
    },
    "reverter": {
      "artworks_types": ["poster", "background", "logo"]
    },
    "movies_sleep_interval": 1.0
  },
  "search_quota": {
    "brave": 33,
    "agent_search": 100,
    "window_s": 86400
  },
  "missing_artworks_task": {
    "recent_threshold_days": 7
  },
  "schedules": {
    "recently_added": { "type": "every", "params": [3600] },
    "missing_artworks": { "type": "every", "params": [86400] },
    "artworks_reverter": { "type": "every", "params": [43200] }
  },
  "cache": {
    "cache_path": "./cache",
    "retention_days": 7
  },
  "log": {
    "path": "./logs",
    "level": "INFO"
  }
}
```

Notes:

- The optional `apple_tv` settings space title and crew page fetches across movies. `min_interval_s` is the minimum time between fetch starts, and `jitter_s` adds a random amount between zero and that value. Both default to zero. A fetch can include redirects or retries inside the HTTP client.
- Configure `brave_search` and/or `agent_search` for whichever engines the retriever uses. Either can be primary. Omit `secondary_search` to run a single engine.
- The first storefront in `countries` is preferred. The order controls artwork priority. The numeric weights (1–10) control Brave ranking. A list such as `["fr", "us"]` also works and assigns descending weights starting at 10.
- Use `api_key_env` or `api_key` for either engine. Agent Search also accepts `project_id_env` and `app_id_env`. Environment values must be available to the scheduler process.
- `tools/plex_updater.py` only needs the `plex` section from the same config file
- Keep real tokens and server URLs out of version control

## Running the scheduler

The scheduler service wires together the Plex, TMDB, Apple TV, and configured search clients, then runs three configured tasks:

- recently added movies
- movies with missing artwork
- artwork reverter

Run it with:

```bash
python -m services.main --config-path /path/to/config.json
```

## Artwork search

For recently added movies, the scheduler checks the configured artwork storefronts against JustWatch availability from TMDB. It skips the artwork search when Netflix is the only provider listed in every storefront, counting streaming, rentals, and purchases. Missing country data or a failed lookup lets the search proceed. After updating a skipped movie's release date, the scheduler adds it to the recently added cache so it checks availability only once per addition.

Brave sends one Web Search query with the localized titles and storefronts. It removes accents from query titles and keeps punctuation such as colons and apostrophes. It ranks the results using the metadata in the Brave response and returns the best match per storefront. The retriever fetches artwork from the winning pages as needed.

Agent Search uses one query per storefront. It enriches and scores distinct exact-title matches in search order, stopping at the first candidate with the highest possible score or after three enrichment attempts. Each candidate carries its Apple TV page while it is scored. The winner uses that page for artwork extraction, then keeps its metadata and artwork and releases the page. Agent Search searches the next storefront only while artwork is missing.

Apple TV artwork extraction fills all three slots on the item, recording absent artwork as `None`. Agent Search and the retriever track which slots still need to be filled across storefronts. After the primary finishes, the retriever checks the first two configured storefronts and sends the secondary those where the primary found no match. Search errors appear separately in the logs.

The missing-artwork cache retains the matched Apple TV movie URL when one is found. If that URL is from the first configured storefront, the task tries it before searching. A page that provides any artwork uses no search quota, and previously selected artwork can fill the remaining slots. An ineligible URL, an extraction failure, or a page with no artwork falls back to normal search. Cached URL retries are deferred when the search quota is exhausted.

### Rolling search quotas

The recently added and missing-artwork tasks share a SQLite ledger for successful Brave and Agent Search requests. The limits default to 33 Brave requests and 100 Agent Search requests over the preceding 24 hours. Successful responses with zero matches count. Failed attempts, including failed retries, are logged separately. Recently added continues processing and recording usage above either limit. Missing artworks checks both limits before starting each movie, including cached Apple TV retries. Once a movie starts, its retrieval can finish even if it exceeds a limit. All successful requests still count toward the rolling quota. Recorded usage survives a restart. Entries made by the earlier attempt-based limiter remain counted until they expire from the rolling window because their outcomes were not stored.

Set `search_quota.window_s` to change the rolling window in seconds. By default the ledger is `search_quota.sqlite3` in the cache directory. Set `search_quota.path` to an explicit shared file if scheduler instances on the same host use the same search credentials. Use the same limits and window for those instances. The read-only comparison runs outside the two tasks’ quota ledger.

Missing Artworks starts a fresh quota period after each completed run by saving its cache and calling `SearchQuota.flush()`. The reset clears recorded usage for both engines and both tasks. Schedule Missing Artworks daily so the reset renews the budget once per day.

### API setup

- **Brave** requires a Web Search API key. [Brave setup](https://api-dashboard.search.brave.com/documentation/quickstart)
- **Agent Search** requires a global Site search app with Enterprise features enabled and one Basic website data store covering `tv.apple.com/*`. Turn off generative responses and advanced website indexing. Enable the Discovery Engine API and restrict the API key to it. Use the Cloud project ID and the search app ID for the `default_search:searchLite` endpoint. [App setup](https://docs.cloud.google.com/generative-ai-app-builder/docs/create-engine-es) · [SearchLite API](https://docs.cloud.google.com/generative-ai-app-builder/docs/reference/rest/v1/projects.locations.collections.engines.servingConfigs/searchLite)

### Run a read-only comparison

The comparison runs each engine independently on the same movies. It contacts the search providers and Apple TV without connecting to Plex. Create a `targets.json` array with the preferred storefront and a title per storefront.

```json
[
  {
    "country": "fr",
    "localized_titles": {"fr": "Le Prestige", "us": "The Prestige"},
    "directors": ["Christopher Nolan"],
    "year": 2006
  }
]
```

`directors` is optional and `entity` defaults to `movie`. A single-storefront entry can use `title` and `country`.

```bash
python -m tools.compare_artwork_search --config-path config.json --targets-path targets.json > comparison.json
```

The report shows matches by storefront, artwork completeness, logical search queries, search HTTP attempts, and Apple title and crew pages fetched. A storefront mapped to `null` had no validated match. Storefronts skipped after early completion or affected by a search error may be omitted. The command keeps results from both engines and exits with status 1 when an error is reported.

## Updating one Plex item from Apple TV

`tools/plex_updater.py` provides a small CLI with two subcommands:

- `apple`: retrieve artwork associated with an Apple TV title page for manual Plex item updates
- `logo`: upload a logo directly from an image URL

Examples:

```bash
python tools/plex_updater.py apple \
  --config-path /path/to/config.json \
  --plex-url "https://app.plex.tv/desktop/#!/server/<server-id>/details?key=%2Flibrary%2Fmetadata%2F123456" \
  --apple-url "https://tv.apple.com/<locale>/movie/<slug>/<id>"
```

```bash
python tools/plex_updater.py logo \
  --config-path /path/to/config.json \
  --plex-url "https://app.plex.tv/desktop/#!/server/<server-id>/details?key=%2Flibrary%2Fmetadata%2F123456" \
  --logo-url "https://example.com/logo.png"
```

Use an HTTPS Plex item details URL on `app.plex.tv` with a `key` containing the numeric Plex item ID. The `apple` command also requires an HTTPS URL on `tv.apple.com`.

## Development notes

- This repository does not currently ship as a packaged Python project
- Install the Python dependencies used by the codebase in your preferred environment before running the scripts
- Tests live alongside the implementation under `client/`, `services/`, and `storage/`

## License

MIT
