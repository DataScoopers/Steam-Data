import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .crawl import read_json_gz, read_jsonl_gz

APP_TYPE_NAMES = {
    0: "game",
    1: "demo",
    2: "mod",
    4: "dlc",
    11: "music",
    12: "beta",
}

ELANGUAGE_NAMES = {
    0: "english", 1: "german", 2: "french", 3: "italian", 4: "korean",
    5: "spanish", 6: "schinese", 7: "tchinese", 8: "russian", 9: "thai",
    10: "japanese", 11: "portuguese", 12: "polish", 13: "danish", 14: "dutch",
    15: "finnish", 16: "norwegian", 17: "swedish", 18: "hungarian", 19: "czech",
    20: "romanian", 21: "turkish", 22: "arabic", 23: "brazilian", 24: "bulgarian",
    25: "greek", 26: "ukrainian", 27: "latam", 28: "vietnamese", 29: "indonesian",
}

DECK_COMPAT_NAMES = {0: "unknown", 1: "unsupported", 2: "playable", 3: "verified"}

CATEGORY_GROUPS = {
    "supported_player_categoryids": "player",
    "feature_categoryids": "feature",
    "controller_categoryids": "controller",
}


def app_type_name(value: Any) -> str | None:
    if value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return APP_TYPE_NAMES.get(number, f"unknown_{number}")


def deck_compat_name(value: Any) -> str | None:
    if value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return DECK_COMPAT_NAMES.get(number, f"unknown_{number}")


def iso_date(ts: Any) -> str | None:
    try:
        stamp = int(ts)
    except (TypeError, ValueError):
        return None
    if stamp <= 0:
        return None
    return datetime.fromtimestamp(stamp, UTC).date().isoformat()


def read_items(snapshot_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    batch_dir = snapshot_dir / "items"
    for path in sorted(batch_dir.glob("batch_*.jsonl.gz")):
        rows.extend(read_jsonl_gz(path))
    return rows


def normalize_snapshot(
    raw_dir: Path, snapshot_date: str
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    snapshot_dir = raw_dir / snapshot_date
    items = read_items(snapshot_dir)
    metadata: dict[str, Any] = {}
    app_meta: dict[int, dict[str, Any]] = {}
    meta_path = snapshot_dir / "app_list_meta.json.gz"
    if meta_path.exists():
        for app in read_json_gz(meta_path):
            try:
                app_meta[int(app["appid"])] = app
            except (KeyError, TypeError, ValueError):
                continue

    tags_index: dict[int, str] = {}
    tags_path = snapshot_dir / "tags.json.gz"
    if tags_path.exists():
        tags_data = read_json_gz(tags_path)
        for tag in tags_data.get("response", {}).get("tags", []):
            try:
                tags_index[int(tag["tagid"])] = str(tag.get("name", ""))
            except (KeyError, TypeError, ValueError):
                continue

    categories_index: dict[int, dict[str, str]] = {}
    cats_path = snapshot_dir / "categories.json.gz"
    if categories_index == {} and cats_path.exists():
        cats_data = read_json_gz(cats_path)
        for cat in cats_data.get("response", {}).get("categories", []):
            try:
                categories_index[int(cat["categoryid"])] = {
                    "type": str(cat.get("type", "")),
                    "internal_name": str(cat.get("internal_name", "")),
                    "display_name": str(cat.get("display_name", "")),
                }
            except (KeyError, TypeError, ValueError):
                continue

    tables: dict[str, list[dict[str, Any]]] = {
        "apps": [],
        "app_developers": [],
        "app_publishers": [],
        "app_tags": [],
        "app_categories": [],
        "app_content_descriptors": [],
        "app_languages": [],
        "app_purchase_options": [],
        "tags": [
            {"tagid": tagid, "name": name} for tagid, name in sorted(tags_index.items())
        ],
        "categories": [
            {"category_id": cid, **info} for cid, info in sorted(categories_index.items())
        ],
    }

    missing_ids: list[int] = []
    invisible_ids: list[int] = []

    for item in items:
        appid = item.get("appid") or item.get("id")
        try:
            appid = int(appid)
        except (TypeError, ValueError):
            continue
        if item.get("success") != 1:
            missing_ids.append(appid)
            continue
        if item.get("visible") is False:
            invisible_ids.append(appid)

        basic = item.get("basic_info") or {}
        release = item.get("release") or {}
        platforms = item.get("platforms") or {}
        reviews = (item.get("reviews") or {}).get("summary_filtered") or {}
        rating = item.get("game_rating") or {}
        best = item.get("best_purchase_option") or {}

        release_ts = release.get("steam_release_date")
        deck_raw = platforms.get("steam_deck_compat_category")
        steamos_raw = platforms.get("steam_os_compat_category")
        price_cents = best.get("final_price_in_cents")
        row: dict[str, Any] = {
            "appid": appid,
            "name": item.get("name") or None,
            "type": app_type_name(item.get("type")),
            "visible": "true" if item.get("visible") else "false",
            "is_free": None,
            "release_date": iso_date(release_ts),
            "release_ts": int(release_ts) if str(release_ts or "").isdigit() else None,
            "windows": "true" if platforms.get("windows") else "false",
            "mac": "true" if platforms.get("mac") else "false",
            "linux": "true" if platforms.get("linux") else "false",
            "deck_compat": deck_compat_name(deck_raw),
            "deck_compat_raw": int(deck_raw) if str(deck_raw or "").lstrip("-").isdigit() else None,
            "steamos_compat": deck_compat_name(steamos_raw),
            "steamos_compat_raw": int(steamos_raw) if str(steamos_raw or "").lstrip("-").isdigit() else None,
            "review_count": reviews.get("review_count"),
            "review_percent_positive": reviews.get("percent_positive"),
            "review_score": reviews.get("review_score"),
            "review_score_label": reviews.get("review_score_label") or None,
            "price_final_cents": int(price_cents) if str(price_cents or "").isdigit() else None,
            "price_formatted": best.get("formatted_final_price") or None,
            "currency": "USD",
            "discount_percent": best.get("discount_pct") if best.get("discount_pct") is not None else best.get("discount_percent"),
            "original_price_cents": int(best["original_price_in_cents"]) if str(best.get("original_price_in_cents") or "").isdigit() else None,
            "original_price_formatted": best.get("formatted_original_price") or None,
            "required_age": rating.get("required_age") if str(rating.get("required_age") or "").isdigit() else None,
            "age_rating": rating.get("rating") or None,
            "age_agency": rating.get("agency") or None,
            "last_modified": app_meta.get(appid, {}).get("last_modified"),
            "price_change_number": app_meta.get(appid, {}).get("price_change_number"),
        }
        if item.get("is_free") is True:
            row["is_free"] = "true"
        elif row["price_final_cents"]:
            row["is_free"] = "false"
        elif str(price_cents or "") == "0":
            row["is_free"] = "true"
        if row["required_age"] is not None:
            row["required_age"] = int(row["required_age"])
        tables["apps"].append(row)

        for position, dev in enumerate(basic.get("developers") or [], start=1):
            name = dev.get("name") if isinstance(dev, dict) else str(dev)
            if name:
                tables["app_developers"].append({"appid": appid, "position": position, "name": name})
        for position, pub in enumerate(basic.get("publishers") or [], start=1):
            name = pub.get("name") if isinstance(pub, dict) else str(pub)
            if name:
                tables["app_publishers"].append({"appid": appid, "position": position, "name": name})

        for rank, tag in enumerate(item.get("tags") or [], start=1):
            if not isinstance(tag, dict):
                continue
            try:
                tagid = int(tag["tagid"])
            except (KeyError, TypeError, ValueError):
                continue
            tables["app_tags"].append({
                "appid": appid,
                "rank": rank,
                "tagid": tagid,
                "tag_name": tags_index.get(tagid),
                "weight": tag.get("weight"),
            })

        categories = item.get("categories") or {}
        for field, group in CATEGORY_GROUPS.items():
            for category_id in categories.get(field) or []:
                try:
                    cid = int(category_id)
                except (TypeError, ValueError):
                    continue
                info = categories_index.get(cid, {})
                tables["app_categories"].append({
                    "appid": appid,
                    "category_id": cid,
                    "group": group,
                    "name": info.get("display_name"),
                })

        for descriptor in item.get("content_descriptorids") or []:
            try:
                did = int(descriptor)
            except (TypeError, ValueError):
                continue
            tables["app_content_descriptors"].append({"appid": appid, "descriptor_id": did})

        for lang in item.get("supported_languages") or []:
            if isinstance(lang, dict):
                code = lang.get("elanguage")
                try:
                    code = int(code)
                    lname = ELANGUAGE_NAMES.get(code, f"unknown_{code}")
                except (TypeError, ValueError):
                    lname = lang.get("language") or lang.get("name")
                tables["app_languages"].append({
                    "appid": appid,
                    "language": lname,
                    "interface": _tf(lang.get("supported") if "supported" in lang else lang.get("interface")),
                    "audio": _tf(lang.get("full_audio") if "full_audio" in lang else lang.get("audio")),
                    "subtitles": _tf(lang.get("subtitles")),
                })
            elif isinstance(lang, str):
                tables["app_languages"].append({
                    "appid": appid, "language": lang,
                    "interface": None, "audio": None, "subtitles": None,
                })

        for option in item.get("purchase_options") or []:
            if not isinstance(option, dict):
                continue
            cents = option.get("final_price_in_cents")
            tables["app_purchase_options"].append({
                "appid": appid,
                "packageid": option.get("packageid"),
                "name": option.get("name") or None,
                "final_cents": int(cents) if str(cents or "").isdigit() else None,
                "formatted": option.get("formatted_final_price") or None,
                "discount_pct": option.get("discount_pct") if option.get("discount_pct") is not None else option.get("discount_percent"),
                "original_cents": int(option["original_price_in_cents"]) if str(option.get("original_price_in_cents") or "").isdigit() else None,
                "original_formatted": option.get("formatted_original_price") or None,
            })

    metadata["missing_ids"] = missing_ids
    metadata["invisible_ids"] = invisible_ids
    return tables, metadata


def _tf(value: Any) -> str | None:
    if value is None:
        return None
    return "true" if value in (True, "true", 1, "1") else "false"


def validate_tables(
    tables: dict[str, list[dict[str, Any]]], metadata: dict[str, Any]
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    counts: dict[str, int] = {name: len(rows) for name, rows in sorted(tables.items())}

    seen: set[int] = set()
    dupes = 0
    appids: set[int] = set()
    for row in tables["apps"]:
        appid = row["appid"]
        if appid in seen:
            dupes += 1
        seen.add(appid)
        appids.add(appid)
    if dupes:
        errors.append(f"apps: {dupes} duplicate appids")
    empty_names = sum(1 for row in tables["apps"] if not row.get("name"))
    if empty_names:
        warnings.append(f"apps: {empty_names} rows with empty name")

    orphans: dict[str, int] = {}
    for name in ("app_developers", "app_publishers", "app_tags", "app_categories",
                 "app_content_descriptors", "app_languages", "app_purchase_options"):
        missing = sum(1 for row in tables[name] if row["appid"] not in appids)
        if missing:
            orphans[name] = missing
            warnings.append(f"{name}: {missing} rows reference appids not present in apps")

    missing_ids = metadata.get("missing_ids", [])
    invisible_ids = metadata.get("invisible_ids", [])
    return {
        "errors": errors,
        "warnings": warnings,
        "counts": counts,
        "missing_ids_count": len(missing_ids),
        "missing_ids_sample": missing_ids[:20],
        "invisible_ids_count": len(invisible_ids),
        "invisible_ids_sample": invisible_ids[:20],
        "orphan_appids": orphans,
    }


def validation_json(validation: dict[str, Any]) -> str:
    return json.dumps(validation, ensure_ascii=False, indent=2)
