import csv
import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from . import __version__
from .normalize import normalize_snapshot, validate_tables, validation_json

INT_COLUMNS = {
    "appid", "position", "rank", "tagid", "category_id", "descriptor_id", "weight",
    "release_ts", "deck_compat_raw", "steamos_compat_raw", "review_count",
    "review_percent_positive", "review_score", "price_final_cents", "discount_percent",
    "required_age", "packageid", "final_cents", "discount_pct", "original_price_cents", "original_cents", "last_modified",
    "price_change_number",
}


def schema_for(rows: list[dict[str, Any]]) -> pa.Schema:
    columns: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                columns.append(key)
    ordered: list[str] = []
    for first in ("appid", "name", "position", "rank", "tagid", "category_id"):
        if first in seen:
            ordered.append(first)
    ordered.extend(sorted(name for name in columns if name not in ordered))
    fields = []
    for name in ordered:
        arrow_type = pa.int64() if name in INT_COLUMNS else pa.string()
        fields.append(pa.field(name, arrow_type))
    return pa.schema(fields)


def csv_value(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def write_csv(path: Path, rows: list[dict[str, Any]], schema: pa.Schema) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=schema.names, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: csv_value(row.get(name)) for name in schema.names})


def write_parquet(path: Path, rows: list[dict[str, Any]], schema: pa.Schema) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = [
        {name: (str(v) if v is not None and name not in INT_COLUMNS and not isinstance(v, str) else v)
         for name, v in ((n, row.get(n)) for n in schema.names)}
        for row in rows
    ]
    table = pa.Table.from_pylist(normalized, schema=schema)
    pq.write_table(table, path, compression="zstd")


def write_table_files(directory: Path, name: str, rows: list[dict[str, Any]], schema: pa.Schema) -> None:
    write_parquet(directory / f"{name}.parquet", rows, schema)
    write_csv(directory / f"{name}.csv", rows, schema)


def sha256sum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_checksums(directory: Path) -> None:
    files = sorted(
        path for path in directory.iterdir() if path.is_file() and path.name != "checksums.sha256"
    )
    lines = [f"{sha256sum(path)}  {path.name}" for path in files]
    (directory / "checksums.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")


def copy_public_docs(project_root: Path, dist_dir: Path) -> list[str]:
    copied = []
    for name in ["DATASET_README.md", "DATA_NOTICE.md", "DISCLAIMER.md", "DATA_LICENSE.md", "LICENSE"]:
        source = project_root / name
        if source.exists():
            shutil.copyfile(source, dist_dir / name)
            copied.append(name)
    return copied


TYPE_DOC = """
## Type enum

The type column maps the Steam numeric item type to text. Values observed on the
live store: 0 game, 1 demo, 2 mod, 4 dlc, 11 music, 12 beta. Values outside this
list are written as unknown_N with the raw number.

## Deck compatibility enum

0 unknown, 1 unsupported, 2 playable, 3 verified. The raw integer is kept in
deck_compat_raw and steamos_compat_raw.
"""


def write_data_dictionary(dist_dir: Path, counts: dict[str, int]) -> None:
    lines = ["# Data dictionary", ""]
    lines.append("Every table is keyed by appid. Relationship tables carry one row per value.")
    lines.append("Dates are ISO 8601 in UTC. Prices are in USD cents as integers plus the")
    lines.append("formatted store string. price_final_cents is the current price after discounts,")
    lines.append("original_price_cents is the undiscounted price when a discount is active, and")
    lines.append("discount_percent is the store discount percentage. Tri-state fields stay as text.")
    lines.append(TYPE_DOC)
    lines.append("## Output tables")
    lines.append("")
    for name in sorted(counts):
        lines.append(f"- `{name}`: {counts[name]} rows")
    lines.append("")
    (dist_dir / "DATA_DICTIONARY.md").write_text("\n".join(lines), encoding="utf-8")


def build_snapshot(
    data_dir: Path, snapshot_date: str, project_root: Path, allow_partial: bool = False
) -> dict[str, Any]:
    raw_dir = data_dir / "raw"
    dist_dir = data_dir / "dist" / snapshot_date
    snapshot_dir = raw_dir / snapshot_date
    crawl_manifest_path = snapshot_dir / "crawl_manifest.json"
    crawl_manifest: dict[str, Any] = {}
    if crawl_manifest_path.exists():
        crawl_manifest = json.loads(crawl_manifest_path.read_text(encoding="utf-8"))
    if crawl_manifest.get("partial") and not allow_partial:
        raise ValueError(
            f"snapshot {snapshot_date} is partial; rerun crawl without --limit-items "
            "or pass --allow-partial"
        )

    tables, metadata = normalize_snapshot(raw_dir, snapshot_date)
    validation = validate_tables(tables, metadata)
    validation["partial"] = bool(crawl_manifest.get("partial"))
    if validation["errors"]:
        raise ValueError(validation_json(validation))

    dist_dir.mkdir(parents=True, exist_ok=True)
    for pattern in ("*.csv", "*.parquet"):
        for stale in dist_dir.glob(pattern):
            stale.unlink()
    for name in sorted(tables):
        rows = tables[name]
        write_table_files(dist_dir, name, rows, schema_for(rows))

    (dist_dir / "validation.json").write_text(validation_json(validation) + "\n", encoding="utf-8")
    copied_docs = copy_public_docs(project_root, dist_dir)
    write_data_dictionary(dist_dir, validation["counts"])

    manifest = {
        "dataset": "steam-data",
        "schema_version": 1,
        "tool_version": __version__,
        "snapshot_date": snapshot_date,
        "built_at": datetime.now(UTC).isoformat(),
        "partial": bool(crawl_manifest.get("partial")),
        "source": {
            "store_items": "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/",
            "app_list": "https://api.steampowered.com/IStoreService/GetAppList/v1/",
            "language": "english",
            "country_code": "US",
            "currency": "USD",
        },
        "crawl_started": crawl_manifest.get("crawl_started"),
        "crawl_ended": crawl_manifest.get("crawl_ended"),
        "requested_appids": crawl_manifest.get("requested_appids"),
        "counts": validation["counts"],
        "missing_ids_count": validation["missing_ids_count"],
        "invisible_ids_count": validation["invisible_ids_count"],
        "warnings": validation["warnings"],
        "copied_docs": copied_docs,
    }
    (dist_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_checksums(dist_dir)
    return {"dist_dir": str(dist_dir), "manifest": manifest, "validation": validation}
