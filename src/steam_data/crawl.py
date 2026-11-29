import gzip
import json
import random
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

STORE_BASE = "https://api.steampowered.com"
GET_ITEMS = f"{STORE_BASE}/IStoreBrowseService/GetItems/v1/"
GET_APP_LIST = f"{STORE_BASE}/IStoreService/GetAppList/v1/"
GET_TAG_LIST = f"{STORE_BASE}/IStoreService/GetTagList/v1/"
GET_CATEGORIES = f"{STORE_BASE}/IStoreBrowseService/GetStoreCategories/v1/"
BATCH_SIZE = 100
MAX_ATTEMPTS = 6
MAX_CONSECUTIVE_429 = 3
DEFAULT_UA = "Steam-Data/0.1 (https://github.com/DataScoopers/Steam-Data; team@quad4.io)"

DATA_REQUEST = {
    "include_basic_info": True,
    "include_release": True,
    "include_platforms": True,
    "include_ratings": True,
    "include_tag_count": 20,
    "include_reviews": True,
    "include_supported_languages": True,
    "include_all_purchase_options": True,
}


class CrawlError(RuntimeError):
    pass


class CrawlAbort(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    snapshot_date: str
    limit_items: int | None = None
    min_interval: float = 2.0
    force: bool = False
    env_file: Path = Path(".env")
    appids_file: Path | None = None


@dataclass
class RateState:
    consecutive_429: int = 0
    next_at: float = 0.0


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, raw = line.partition("=")
        value = raw.strip()
        if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        values[key.strip()] = value
    return values


def resolve_config(env_file: Path, environ: dict[str, str] | None = None) -> dict[str, str]:
    import os

    env = os.environ if environ is None else environ
    file_values = read_env_file(env_file)
    config: dict[str, str] = {}
    for key in ("STEAM_API_KEY", "STEAM_USER_AGENT"):
        config[key] = env.get(key) or file_values.get(key, "")
    if not config["STEAM_USER_AGENT"]:
        config["STEAM_USER_AGENT"] = DEFAULT_UA
    return config


def write_json_gz(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp_path = Path(tmp.name)
        with gzip.GzipFile(fileobj=tmp, mode="wb") as gz:
            gz.write(payload)
    tmp_path.replace(path)


def read_json_gz(path: Path) -> Any:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def write_jsonl_gz(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(
        json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows
    ).encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp_path = Path(tmp.name)
        with gzip.GzipFile(fileobj=tmp, mode="wb") as gz:
            gz.write(payload)
    tmp_path.replace(path)


def read_jsonl_gz(path: Path) -> list[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def api_get(
    client: httpx.Client,
    url: str,
    params: dict[str, Any],
    state: RateState,
    min_interval: float,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    for attempt in range(MAX_ATTEMPTS):
        now = monotonic()
        if now < state.next_at:
            sleep(state.next_at - now)
            now = monotonic()
        state.next_at = max(now, state.next_at) + min_interval
        try:
            response = client.get(url, params=params, timeout=60.0)
        except httpx.HTTPError as exc:
            if attempt == MAX_ATTEMPTS - 1:
                raise CrawlError(
                    f"network error after {MAX_ATTEMPTS} attempts: {type(exc).__name__}"
                ) from None
            sleep(min(60.0, 2.0**attempt) + random.uniform(0.0, 1.0))
            continue
        if response.status_code == 429:
            state.consecutive_429 += 1
            if state.consecutive_429 >= MAX_CONSECUTIVE_429:
                raise CrawlAbort("aborting crawl after 3 consecutive HTTP 429 responses")
            retry_after = response.headers.get("Retry-After")
            wait = 65.0
            if retry_after and retry_after.isdigit():
                wait = max(65.0, float(retry_after))
            if attempt == MAX_ATTEMPTS - 1:
                raise CrawlError("too many attempts after HTTP 429")
            sleep(wait)
            continue
        if response.status_code >= 500:
            if attempt == MAX_ATTEMPTS - 1:
                raise CrawlError(f"server error {response.status_code} after {MAX_ATTEMPTS} attempts")
            sleep(min(60.0, 2.0**attempt) + random.uniform(0.0, 1.0))
            continue
        if response.status_code >= 400:
            raise CrawlError(f"unexpected HTTP status {response.status_code}")
        try:
            data = response.json()
        except json.JSONDecodeError:
            if attempt == MAX_ATTEMPTS - 1:
                raise CrawlError("invalid JSON response") from None
            sleep(min(60.0, 2.0**attempt) + random.uniform(0.0, 1.0))
            continue
        state.consecutive_429 = 0
        return data
    raise CrawlError("unreachable")


def parse_appids_file(path: Path) -> list[int]:
    appids: list[int] = []
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines:
        return appids
    header = lines[0].strip().lower().split(",")
    column = None
    for candidate in ("appid", "steam_appid"):
        if candidate in header:
            column = header.index(candidate)
            break
    start = 1 if column is not None else 0
    if column is None:
        column = 0
    for line in lines[start:]:
        line = line.strip()
        if not line:
            continue
        cell = line.split(",")[column].strip().strip('"')
        if cell.isdigit():
            appids.append(int(cell))
    return appids


def fetch_app_list(
    client: httpx.Client,
    api_key: str,
    state: RateState,
    min_interval: float,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    apps: list[dict[str, Any]] = []
    last_appid = 0
    while True:
        params = {
            "key": api_key,
            "max_results": "50000",
            "last_appid": str(last_appid),
            "include_games": "true",
            "include_dlc": "true",
            "include_software": "true",
            "include_videos": "false",
            "include_hardware": "false",
        }
        data = api_get(client, GET_APP_LIST, params, state, min_interval, sleep)
        payload = data.get("response", {})
        batch = payload.get("apps", [])
        apps.extend(batch)
        if not payload.get("have_more_results") or not batch:
            break
        new_last = payload.get("last_appid")
        if not new_last or int(new_last) <= last_appid:
            raise CrawlError("GetAppList cursor did not advance")
        last_appid = int(new_last)
    return apps


def fetch_reference_lists(
    client: httpx.Client, snapshot_dir: Path, state: RateState, min_interval: float,
    force: bool, sleep: Callable[[float], None] = time.sleep,
) -> None:
    tags_path = snapshot_dir / "tags.json.gz"
    if force and tags_path.exists():
        tags_path.unlink()
    if not tags_path.exists():
        data = api_get(client, GET_TAG_LIST, {"language": "english"}, state, min_interval, sleep)
        write_json_gz(tags_path, data)
    cats_path = snapshot_dir / "categories.json.gz"
    if force and cats_path.exists():
        cats_path.unlink()
    if not cats_path.exists():
        data = api_get(
            client, GET_CATEGORIES,
            {"input_json": json.dumps({"language": "english"})},
            state, min_interval, sleep,
        )
        write_json_gz(cats_path, data)


def items_input_json(appids: list[int]) -> str:
    return json.dumps({
        "ids": [{"appid": a} for a in appids],
        "context": {"language": "english", "country_code": "US"},
        "data_request": DATA_REQUEST,
    }, separators=(",", ":"))


def disk_batches(batch_dir: Path) -> list[Path]:
    return sorted(batch_dir.glob("batch_*.jsonl.gz"))


def crawl_items(
    client: httpx.Client,
    appids: list[int],
    snapshot_dir: Path,
    state: RateState,
    settings: Settings,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    batch_dir = snapshot_dir / "items"
    batch_dir.mkdir(parents=True, exist_ok=True)
    if settings.force:
        for stale in disk_batches(batch_dir):
            stale.unlink()
    if settings.limit_items is not None:
        appids = appids[: settings.limit_items]
    batches = [appids[i:i + BATCH_SIZE] for i in range(0, len(appids), BATCH_SIZE)]

    done = len(disk_batches(batch_dir))
    for index in range(done, len(batches)):
        batch = batches[index]
        data = api_get(
            client, GET_ITEMS, {"input_json": items_input_json(batch)},
            state, settings.min_interval, sleep,
        )
        items = data.get("response", {}).get("store_items", [])
        write_jsonl_gz(batch_dir / f"batch_{index + 1:05d}.jsonl.gz", items)
        if (index + 1) % 10 == 0:
            print(f"items {index + 1}/{len(batches)} batches", file=sys.stderr)

    rows = 0
    for path in disk_batches(batch_dir):
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            rows += sum(1 for line in handle if line.strip())
    return {"batches": len(disk_batches(batch_dir)), "batches_expected": len(batches), "items": rows}


def crawl(settings: Settings, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    config = resolve_config(settings.env_file)
    snapshot_dir = settings.data_dir / "raw" / settings.snapshot_date
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    state = RateState()
    started = datetime.now(UTC).isoformat()
    headers = {"User-Agent": config["STEAM_USER_AGENT"], "Accept": "application/json"}
    with httpx.Client(headers=headers, follow_redirects=True) as client:
        if settings.appids_file is not None:
            appids = parse_appids_file(settings.appids_file)
            source = str(settings.appids_file)
        else:
            if not config["STEAM_API_KEY"]:
                raise CrawlError("STEAM_API_KEY is required without --appids-file")
            apps = fetch_app_list(client, config["STEAM_API_KEY"], state, settings.min_interval, sleep)
            appids = sorted(app["appid"] for app in apps)
            source = "GetAppList"
            write_json_gz(snapshot_dir / "app_list_meta.json.gz", apps)
        fetch_reference_lists(client, snapshot_dir, state, settings.min_interval, settings.force, sleep)
        try:
            result = crawl_items(client, appids, snapshot_dir, state, settings, sleep)
            aborted = False
        except CrawlAbort:
            result = {"batches": len(disk_batches(snapshot_dir / "items")), "items": 0}
            aborted = True
    ended = datetime.now(UTC).isoformat()
    requested = len(appids)
    if settings.limit_items is not None:
        requested = min(requested, settings.limit_items)
    partial = settings.limit_items is not None or aborted or result["batches"] < result.get("batches_expected", 0)
    manifest = {
        "snapshot_date": settings.snapshot_date,
        "crawl_started": started,
        "crawl_ended": ended,
        "partial": partial,
        "aborted": aborted,
        "limit_items": settings.limit_items,
        "appids_source": source if not settings.appids_file else "appids-file",
        "requested_appids": requested,
        "items": result,
    }
    (snapshot_dir / "crawl_manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def recount_snapshot(snapshot_dir: Path) -> dict[str, Any]:
    manifest_path = snapshot_dir / "crawl_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    batch_dir = snapshot_dir / "items"
    rows = 0
    batches = 0
    for path in disk_batches(batch_dir):
        batches += 1
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            rows += sum(1 for line in handle if line.strip())
    manifest.setdefault("items", {})
    manifest["items"]["items"] = rows
    manifest["items"]["batches"] = batches
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest
