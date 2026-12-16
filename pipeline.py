"""Refresh listings, retain application history, and generate a private report."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
from pathlib import Path
import sqlite3
import sys
import traceback
from zoneinfo import ZoneInfo

import hunter
from dedup import RepostIndex, collapse_existing, merge
from hh_auth import HeadHunterError, MISSING, load_credentials
from job_sources import fl_jobs, habr_jobs, hh_jobs
from candidate import profile_path as resolve_profile_path, read_profile
from matching import draft_and_score, relevance, salary_evidence, telegram_job
from public_telegram import refresh
from report import write_report
from telegram_jobs import config


MSK = ZoneInfo("Europe/Moscow")


def atomic_json(path, data):
    scratch = path.with_suffix(path.suffix + ".tmp")
    scratch.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    scratch.replace(path)


# Restrict exception handling to the network/parsing boundary; database failures stay fatal.
# A defect in one adapter must not stop the other sources, but it has to stay visible in the log.
ADAPTER_DEFECTS = (TypeError, AttributeError)
SOURCE_ERRORS = (OSError, HTTPException, ValueError, LookupError, *ADAPTER_DEFECTS)


def source_detail(error):
    if isinstance(error, HeadHunterError):
        return str(error)
    if isinstance(error, ADAPTER_DEFECTS):
        traceback.print_exception(error, file=sys.stderr)
        return f"ошибка в коде источника ({type(error).__name__})"
    return f"HTTP {error.code}" if hasattr(error, "code") else type(error).__name__


def validate_listing(item):
    if not isinstance(item, dict):
        raise TypeError("opportunity")
    for field in ("url", "source", "title", "checked", "type"):
        if not isinstance(item.get(field), str) or not item[field].strip():
            raise ValueError(field)
    for field in ("source_url", "company", "grade", "published", "source_excerpt", "pay_excerpt"):
        if item.get(field) is not None and not isinstance(item[field], str):
            raise TypeError(field)
    if item.get("skills") is not None and not (
        isinstance(item["skills"], list) and all(isinstance(skill, str) for skill in item["skills"])
    ):
        raise TypeError("skills")
    for field in ("pay_min", "pay_max"):
        if item.get(field) is not None and not isinstance(item[field], (int, float)):
            raise TypeError(field)


def as_jsonable(source, collector):
    rows = []
    error_detail = None
    try:
        for item in collector():
            try:
                validate_listing(item)
            except (TypeError, ValueError) as error:
                error_detail = f"пропущена некорректная запись ({error})"
                continue
            rows.append(item)
    except SOURCE_ERRORS as error:
        error_detail = source_detail(error)
    status = {"source": source, "status": "ok", "seen": len(rows)}
    if error_detail:
        status.update(status="partial" if rows else "error", detail=error_detail)
    return rows, status


def read_telegram(connection, cutoff, checked, profile):
    channels = {name.lower() for name in profile["search"]["telegram"]["channels"]}
    if not channels:
        return
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='telegram_post'"
    ).fetchone():
        return
    rows = connection.execute(
        "SELECT * FROM telegram_post WHERE julianday(published_at) >= julianday(?) ORDER BY published_at DESC",
        (cutoff.isoformat(),),
    )
    for row in rows:
        if row["username"].lower() not in channels:
            continue
        if result := telegram_job(row, checked, profile):
            yield result


def save_results(connection, listings, profile, checked):
    existing = {
        row["url"]: json.loads(row["payload"])
        for row in connection.execute("SELECT url, payload FROM opportunity")
    }
    collapsed = collapse_existing(connection, existing)
    index = RepostIndex(existing)
    added, updated, duplicates = set(), set(), 0
    for item in listings:
        if not relevance(item, profile):
            continue
        if item.get("pay_excerpt"):
            item.update(salary_evidence(item.pop("pay_excerpt"), item["type"] == "one_off"))
        raw_url = item.pop("source_url", item["url"])
        url = item["url"]
        canonical = index.find(item, raw_url)
        if canonical != url:
            duplicates += 1
        item["origins"] = [{"source": item["source"], "url": raw_url}]
        if raw_url != url:
            item["origins"].append({"source": "Прямая ссылка", "url": url})
        if canonical in existing:
            item = merge(existing[canonical], item)
            if canonical not in added:
                updated.add(canonical)
        else:
            added.add(canonical)
        item["url"] = canonical
        index.record(canonical, item)
        existing[canonical] = draft_and_score(item, profile, checked)
    for url in added | updated:
        hunter.upsert(connection, existing[url])
    return {"new": len(added), "updated": len(updated), "duplicates": duplicates + collapsed}


def collect_hh(checked, queries):
    if not queries:
        return disabled("HeadHunter")
    try:
        credentials = load_credentials(Path(hunter.DB).resolve().parent)
    except HeadHunterError as error:
        return [], {"source": "HeadHunter", "status": "error", "detail": str(error)}
    except OSError:
        return [], {"source": "HeadHunter", "status": "error", "detail": "Локальный файл авторизации HH недоступен"}
    if not credentials:
        return [], {"source": "HeadHunter", "status": "disabled", "detail": MISSING}
    return as_jsonable("HeadHunter", lambda: hh_jobs(checked, *credentials, queries=queries))


def disabled(name):
    return [], {"source": name, "status": "disabled", "seen": 0, "detail": "Отключён в профиле"}


def collect_telegram(days, channels=None):
    try:
        channels = config()["channels"] if channels is None else channels
        if not channels:
            return {}, disabled("Telegram")[1]
        stats = refresh(channels, days)
    except SOURCE_ERRORS as error:
        return {}, {"source": "Telegram", "status": "error", "seen": 0, "detail": source_detail(error)}
    completed = sum(item["detail"] in {"период проверен", "история исчерпана", "достигнут предел страниц"}
                    for item in stats.values())
    state = "error"
    if completed:
        state = "ok" if completed == len(stats) else "partial"
    return stats, {"source": "Telegram", "status": state,
                   "seen": sum(item["posts"] for item in stats.values()), "channels": completed}


def profile_path():
    return resolve_profile_path(hunter.DB)


def optional_feed(name, enabled, collector):
    if not enabled:
        return disabled(name)
    return as_jsonable(name, collector)


def run(days, output):
    output.mkdir(parents=True, exist_ok=True)
    checked = datetime.now(MSK).date().isoformat()
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    profile = read_profile(profile_path())
    search = profile["search"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        habr = pool.submit(optional_feed, "Хабр Карьера", search["habr_queries"],
                           lambda: habr_jobs(checked, queries=search["habr_queries"]))
        fl = pool.submit(optional_feed, "FL.ru", search.get("fl_category"),
                         lambda: fl_jobs(checked, category=search["fl_category"]))
        telegram = pool.submit(collect_telegram, days, search["telegram"]["channels"])
        hh = pool.submit(collect_hh, checked, search["hh_queries"])
        habr_rows, habr_status = habr.result()
        fl_rows, fl_status = fl.result()
        telegram_stats, telegram_status = telegram.result()
        hh_rows, hh_status = hh.result()
    sources = [hh_status, telegram_status, habr_status, fl_status]
    with closing(hunter.db()) as connection, connection:
        hunter.init(connection)
        telegram_rows, cached_status = as_jsonable("Telegram", lambda: read_telegram(connection, cutoff, checked, profile))
        if cached_status["status"] != "ok":
            telegram_status.update(status=cached_status["status"], detail=cached_status["detail"])
        direct_rows = habr_rows + fl_rows + hh_rows
        # Stage Telegram posts first so an active listing from the original site wins on merge.
        stats = save_results(connection, telegram_rows + direct_rows, profile, checked)
        summary = {"profession": profile["profession"], "date": checked, "time": datetime.now(MSK).isoformat(timespec="seconds"),
                   "sources": sources, "telegram_channels": telegram_stats, **stats}
        connection.execute("CREATE TABLE IF NOT EXISTS search_run (run_at TEXT PRIMARY KEY, summary TEXT NOT NULL)")
        connection.execute("INSERT OR REPLACE INTO search_run VALUES (?, ?)",
                           (summary["time"], json.dumps(summary, ensure_ascii=False)))
    with closing(hunter.db()) as connection, connection:
        write_report(connection, output / "report.html", summary)
    atomic_json(output / "last-run.json", summary)
    print(json.dumps({key: value for key, value in summary.items() if key != "telegram_channels"}, ensure_ascii=False))
    return 0 if all(entry["status"] in {"ok", "disabled"} for entry in sources) else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=7,
                        help="глубина обновления Telegram, база хранит ранее собранные объявления")
    parser.add_argument("--output", type=Path, default=Path(hunter.DB).resolve().parent)
    args = parser.parse_args()
    if not 1 <= args.days <= 90:
        parser.error("--days: от 1 до 90")
    try:
        return run(args.days, args.output)
    except ValueError as error:
        print(f"Сбор остановлен. {error}", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as error:
        print(f"Сбор остановлен: {type(error).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
