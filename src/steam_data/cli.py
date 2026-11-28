import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from .crawl import Settings, crawl, recount_snapshot
from .output import build_snapshot


def today() -> str:
    return datetime.now(UTC).date().isoformat()


def latest_snapshot_date(data_dir: Path) -> str:
    raw_dir = data_dir / "raw"
    if not raw_dir.exists():
        raise SystemExit("no crawled snapshots found")
    candidates = sorted(path.name for path in raw_dir.iterdir() if path.is_dir())
    if not candidates:
        raise SystemExit("no crawled snapshots found")
    return candidates[-1]


def add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--snapshot-date", default=None)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))


def add_crawl_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--limit-items", type=int, default=None)
    parser.add_argument("--min-interval", type=float, default=2.0)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--appids-file", type=Path, default=None)


def settings_from_args(args: argparse.Namespace) -> Settings:
    snapshot_date = args.snapshot_date or today()
    return Settings(
        data_dir=args.data_dir,
        snapshot_date=snapshot_date,
        limit_items=args.limit_items,
        min_interval=args.min_interval,
        force=args.force,
        env_file=args.env_file,
        appids_file=args.appids_file,
    )


def run_crawl(args: argparse.Namespace) -> dict:
    return crawl(settings_from_args(args))


def run_build(args: argparse.Namespace) -> dict:
    snapshot_date = args.snapshot_date or latest_snapshot_date(args.data_dir)
    return build_snapshot(args.data_dir, snapshot_date, Path.cwd(), allow_partial=args.allow_partial)


def print_result(result: dict) -> None:
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))


def main() -> None:
    parser = argparse.ArgumentParser(prog="steam-data")
    subparsers = parser.add_subparsers(dest="command", required=True)

    crawl_parser = subparsers.add_parser("crawl", help="download raw store metadata")
    add_common_args(crawl_parser)
    add_crawl_args(crawl_parser)

    build_parser = subparsers.add_parser("build", help="build CSV and Parquet tables")
    add_common_args(build_parser)
    build_parser.add_argument("--allow-partial", action="store_true")

    recount_parser = subparsers.add_parser("recount", help="rewrite crawl manifest counts from batch files")
    add_common_args(recount_parser)

    all_parser = subparsers.add_parser("all", help="crawl, then build")
    add_common_args(all_parser)
    add_crawl_args(all_parser)
    all_parser.add_argument("--allow-partial", action="store_true")

    args = parser.parse_args()
    try:
        if args.command == "crawl":
            print_result(run_crawl(args))
        elif args.command == "build":
            print_result(run_build(args))
        elif args.command == "recount":
            snapshot_date = args.snapshot_date or latest_snapshot_date(args.data_dir)
            print_result(recount_snapshot(args.data_dir / "raw" / snapshot_date))
        elif args.command == "all":
            crawl_result = run_crawl(args)
            build_result = run_build(args)
            print_result({"crawl": crawl_result, "build": build_result})
    except (OSError, ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
