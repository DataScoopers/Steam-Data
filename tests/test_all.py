import csv
import json
from pathlib import Path

import httpx
import pytest

from steam_data.crawl import (
    GET_APP_LIST,
    GET_ITEMS,
    CrawlAbort,
    CrawlError,
    RateState,
    Settings,
    api_get,
    fetch_app_list,
    items_input_json,
    parse_appids_file,
    recount_snapshot,
    write_jsonl_gz,
)
from steam_data.normalize import app_type_name, normalize_snapshot, validate_tables
from steam_data.output import build_snapshot


def make_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": "test"})


def fast(records):
    def sleeper(s):
        records.append(s)
    return sleeper


def test_app_list_pagination_and_flags():
    seen = []

    def handler(request):
        params = dict(httpx.QueryParams(request.url.params))
        seen.append(params)
        if params.get("last_appid") == "0":
            return httpx.Response(200, json={"response": {
                "apps": [{"appid": 5, "name": "a", "last_modified": 1, "price_change_number": 2}],
                "last_appid": 5, "have_more_results": True}})
        return httpx.Response(200, json={"response": {
            "apps": [{"appid": 9, "name": "b"}], "have_more_results": False}})

    apps = fetch_app_list(make_client(handler), "KEY", RateState(), 0.0, lambda s: None)
    assert [a["appid"] for a in apps] == [5, 9]
    first = seen[0]
    assert first["include_games"] == "true" and first["include_dlc"] == "true"
    assert first["include_software"] == "true" and first["include_videos"] == "false"
    assert first["include_hardware"] == "false" and first["max_results"] == "50000"


def test_appids_file_parsing(tmp_path):
    plain = tmp_path / "ids.txt"
    plain.write_text("10\n20\n\n30\n")
    assert parse_appids_file(plain) == [10, 20, 30]
    csvfile = tmp_path / "ids.csv"
    csvfile.write_text("appid,name\n42,foo\n43,bar\n")
    assert parse_appids_file(csvfile) == [42, 43]
    csvfile2 = tmp_path / "ids2.csv"
    csvfile2.write_text("steam_appid,x\n7,y\n")
    assert parse_appids_file(csvfile2) == [7]


def test_batch_input_json_size():
    payload = items_input_json(list(range(100)))
    assert len(payload) < 3000
    data = json.loads(payload)
    assert len(data["ids"]) == 100
    assert data["context"]["country_code"] == "US"
    assert "include_links" not in data["data_request"]
    assert "include_assets" not in data["data_request"]


def test_429_and_abort():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "60"})
        return httpx.Response(200, json={"ok": 1})

    sleeps = []
    out = api_get(make_client(handler), GET_ITEMS, {}, RateState(), 0.0, fast(sleeps))
    assert out == {"ok": 1}
    assert any(s >= 65.0 for s in sleeps)

    def always429(request):
        return httpx.Response(429)

    sleeps2 = []
    with pytest.raises(CrawlAbort):
        api_get(make_client(always429), GET_ITEMS, {}, RateState(), 0.0, fast(sleeps2))


def test_key_never_leaks(caplog):
    key = "SECRETKEY123456"

    def handler403(request):
        return httpx.Response(403)

    with pytest.raises(CrawlError) as exc:
        api_get(make_client(handler403), GET_APP_LIST, {"key": key}, RateState(), 0.0, lambda s: None)
    assert key not in str(exc.value)

    def handler_broken(request):
        raise httpx.ConnectError("boom", request=request)

    with pytest.raises(CrawlError) as exc2:
        api_get(make_client(handler_broken), GET_APP_LIST, {"key": key}, RateState(), 0.0, lambda s: None)
    assert key not in str(exc2.value)
    for record in caplog.records:
        assert key not in record.getMessage()


def store_item(appid, name="Game", type_=0, success=1, visible=True, price="4999"):
    return {
        "item_type": 0, "id": appid, "success": success, "visible": visible,
        "name": name, "appid": appid, "type": type_,
        "content_descriptorids": [3],
        "categories": {"supported_player_categoryids": [2], "feature_categoryids": [22], "controller_categoryids": []},
        "reviews": {"summary_filtered": {"review_count": 100, "percent_positive": 90, "review_score": 8, "review_score_label": "Very Positive"}},
        "basic_info": {"short_description": "x", "publishers": [{"name": "Pub"}], "developers": [{"name": "Dev"}]},
        "tags": [{"tagid": 9, "weight": 500}],
        "release": {"steam_release_date": 1704067200},
        "platforms": {"windows": True, "mac": False, "linux": True, "steam_deck_compat_category": 3, "steam_os_compat_category": 2},
        "game_rating": {"rating": "12", "required_age": "12", "agency": "esrb", "descriptors": []},
        "best_purchase_option": {"packageid": 1, "final_price_in_cents": price, "formatted_final_price": "$4.99", "discount_pct": 0},
        "purchase_options": [{"packageid": 1, "name": "Base", "final_price_in_cents": price, "formatted_final_price": "$4.99", "discount_pct": 0}],
        "supported_languages": [{"elanguage": 0, "supported": True, "full_audio": True, "subtitles": True}],
    }


def make_snapshot(tmp_path, items):
    snap = tmp_path / "raw" / "2026-01-01"
    write_jsonl_gz(snap / "items" / "batch_00001.jsonl.gz", items)
    import gzip as gz
    (snap).mkdir(parents=True, exist_ok=True)
    for name, payload in (("tags", {"response": {"tags": [{"tagid": 9, "name": "Action"}]}}),
                          ("categories", {"response": {"categories": [{"categoryid": 2, "type": "player", "internal_name": "x", "display_name": "Single-player"}]}})):
        p = snap / f"{name}.json.gz"
        with gz.open(p, "wt") as h:
            h.write(json.dumps(payload))
    (snap / "crawl_manifest.json").write_text(json.dumps({
        "snapshot_date": "2026-01-01", "partial": False, "requested_appids": len(items),
        "items": {"batches": 1, "items": len(items)}}))
    return snap


def test_normalize_tables(tmp_path):
    items = [store_item(1), store_item(2, type_=4, price="0"), {"appid": 3, "success": 0}]
    make_snapshot(tmp_path, items)
    tables, meta = normalize_snapshot(tmp_path / "raw", "2026-01-01")
    assert len(tables["apps"]) == 2
    row = tables["apps"][0]
    assert row["type"] == "game" and row["deck_compat"] == "verified" and row["deck_compat_raw"] == 3
    assert row["release_date"] == "2024-01-01" and row["release_ts"] == 1704067200
    assert row["price_final_cents"] == 4999 and row["is_free"] == "false"
    assert tables["apps"][1]["type"] == "dlc" and tables["apps"][1]["is_free"] == "true"
    assert meta["missing_ids"] == [3]
    assert tables["app_tags"][0]["tag_name"] == "Action"
    assert tables["app_categories"][0]["name"] == "Single-player"
    assert tables["app_languages"][0]["language"] == "english"
    assert tables["app_languages"][0]["interface"] == "true"
    assert app_type_name(99) == "unknown_99"
    v = validate_tables(tables, meta)
    assert v["errors"] == []


def test_build_parity_and_partial(tmp_path):
    make_snapshot(tmp_path, [store_item(1)])
    result = build_snapshot(tmp_path, "2026-01-01", tmp_path, allow_partial=True)
    import pyarrow.parquet as pq
    dist = Path(result["dist_dir"])
    for p in dist.glob("*.parquet"):
        with p.with_suffix(".csv").open() as h:
            assert pq.read_table(p).num_rows == sum(1 for _ in csv.DictReader(h)), p.name
    manifest = json.loads((dist / "manifest.json").read_text())
    assert "SECRETKEY" not in json.dumps(manifest)


def test_partial_refusal(tmp_path):
    snap = make_snapshot(tmp_path, [store_item(1)])
    m = json.loads((snap / "crawl_manifest.json").read_text())
    m["partial"] = True
    (snap / "crawl_manifest.json").write_text(json.dumps(m))
    with pytest.raises(ValueError, match="partial"):
        build_snapshot(tmp_path, "2026-01-01", tmp_path)
    build_snapshot(tmp_path, "2026-01-01", tmp_path, allow_partial=True)


def test_recount(tmp_path):
    snap = make_snapshot(tmp_path, [store_item(1), store_item(2)])
    out = recount_snapshot(snap)
    assert out["items"]["items"] == 2


def test_resume_skips_finished_batches(tmp_path, monkeypatch):
    snap = tmp_path / "raw" / "2026-01-01"
    items = [store_item(i) for i in range(100)]
    write_jsonl_gz(snap / "items" / "batch_00001.jsonl.gz", items)
    calls = {"items": 0}

    def handler(request):
        if "GetItems" in str(request.url):
            calls["items"] += 1
            return httpx.Response(200, json={"response": {"store_items": [store_item(100)]}})
        if "GetTagList" in str(request.url):
            return httpx.Response(200, json={"response": {"tags": []}})
        return httpx.Response(200, json={"response": {"categories": []}})

    import steam_data.crawl as mod
    mock_client = make_client(handler)
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: mock_client)
    settings = Settings(data_dir=tmp_path, snapshot_date="2026-01-01", min_interval=0.0,
                        appids_file=tmp_path / "ids.txt", env_file=tmp_path / "none.env")
    (tmp_path / "ids.txt").write_text("\n".join(str(i) for i in range(101)))
    mod.crawl(settings, lambda s: None)
    assert calls["items"] == 1


def test_is_free_real_fixtures():
    items = json.loads((Path(__file__).parent / "fixtures" / "free_items_440_570.json").read_text())
    assert len(items) == 2
    for item in items:
        assert item.get("is_free") is True
        assert not (item.get("best_purchase_option") or {}).get("final_price_in_cents")
    paid = store_item(1)
    assert paid.get("is_free") is not True
    assert (paid["best_purchase_option"])["final_price_in_cents"] == "4999"


def test_is_free_normalization(tmp_path):
    free = store_item(10)
    free["is_free"] = True
    free["best_purchase_option"] = {}
    free.pop("purchase_options", None)
    make_snapshot(tmp_path, [free, store_item(11)])
    tables, _ = normalize_snapshot(tmp_path / "raw", "2026-01-01")
    rows = {r["appid"]: r for r in tables["apps"]}
    assert rows[10]["is_free"] == "true"
    assert rows[11]["is_free"] == "false"
    assert rows[10]["price_final_cents"] is None


def test_discount_original_price(tmp_path):
    discounted = store_item(20)
    discounted["best_purchase_option"].update({
        "discount_pct": 50,
        "original_price_in_cents": "9998",
        "formatted_original_price": "$99.98",
    })
    make_snapshot(tmp_path, [discounted])
    tables, _ = normalize_snapshot(tmp_path / "raw", "2026-01-01")
    row = tables["apps"][0]
    assert row["discount_percent"] == 50
    assert row["original_price_cents"] == 9998
    assert row["original_price_formatted"] == "$99.98"
