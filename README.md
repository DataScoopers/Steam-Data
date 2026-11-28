# Steam Data

Steam Data builds dated CSV and Parquet snapshots of Steam store metadata. It is meant as a data source for launchers, self-hosted services, websites, and research.

The crawler uses public Steam Web API endpoints on api.steampowered.com. It does not scrape HTML. Store metadata comes from key-free endpoints. The optional API key is used only to list appids through GetAppList. The pipeline can also run without a key by passing a list of appids in a file. The default pacing is one request per 2 seconds.

## Data

The main tables are:

- `apps`: one row per app, with type, platforms, release date, reviews, price, and compatibility ratings
- `app_developers` and `app_publishers`: one row per app and company
- `app_tags`: community tags with weights
- `app_categories`: store feature, player, and controller categories
- `app_content_descriptors`: content descriptor ids per app
- `app_languages`: supported languages when the store reports them
- `app_purchase_options`: purchase options per app
- `tags` and `categories`: reference tables

Every table is written as CSV and Parquet with identical rows. Each snapshot includes a manifest, validation report, checksums, schema documentation, and legal notices.

Long descriptions, images, screenshots, trailers, asset URLs, and review text are not collected.

## Build a snapshot

Install dependencies:

```sh
uv sync
```

Copy `.env.example` to `.env` and fill in a Steam Web API key if you want the full app list. Without a key, supply appids yourself:

```sh
uv run steam-data crawl --appids-file appids.txt
```

Crawl Steam and build the tables:

```sh
uv run steam-data all
```

A full crawl takes a few hours at the default pacing. Output is written to `data/dist/YYYY-MM-DD`. Raw API responses are written to `data/raw` and are not release artifacts. An interrupted crawl resumes from the raw cache without re-requesting finished batches.

Useful variants:

```sh
uv run steam-data crawl --limit-items 1000
uv run steam-data crawl --force
uv run steam-data build --snapshot-date 2026-11-28
uv run steam-data build --allow-partial
uv run steam-data recount --snapshot-date 2026-11-28
```

## Automation

The monthly GitHub Actions workflow runs at 07:11 UTC on the second day of the month. It crawls Steam, builds the dataset, validates it, and publishes a dated GitHub release with the CSV, Parquet, and documentation files.

The pull request workflow runs ruff, pytest, and zizmor.

## Legal

This is an independent project. It is not affiliated with, endorsed by, or sponsored by Valve Corporation or any game publisher.

The BSD Zero Clause License covers only the source code in this repository. CC0 1.0 covers only compilation and database rights controlled by the maintainer. Neither document grants rights to Steam store content, game metadata, trademarks, or other third-party material. Check the Steam Subscriber Agreement and the Steam Web API Terms of Use before redistribution or commercial use.

Read [DISCLAIMER.md](DISCLAIMER.md) and [DATA_NOTICE.md](DATA_NOTICE.md) before using or redistributing generated data.

## Development

```sh
uv run pytest -q
uv run ruff check src tests
```

Tests use local fixtures and do not call Steam.

## License

0BSD for the code. CC0 1.0 for compilation and database rights controlled by the maintainer. See [LICENSE](LICENSE) and [DATA_LICENSE.md](DATA_LICENSE.md).
