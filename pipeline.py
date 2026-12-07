"""Refresh listings, retain application history, and generate a private report."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from zoneinfo import ZoneInfo

import hunter
from hh_auth import HeadHunterError, MISSING, load_credentials
from job_sources import connect_jobs, habr_jobs, hh_jobs, published_date
from matching import draft_and_score, relevance, salary_evidence, telegram_job
from public_telegram import refresh
from report import write_report
from telegram_jobs import config


ROOT = Path(__file__).resolve().parent
MSK = ZoneInfo("Europe/Moscow")


def atomic_json(path, data):
    scratch = path.with_suffix(path.suffix + ".tmp")
    scratch.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    scratch.replace(path)


def as_jsonable(source, collector):
    rows = []
    try:
        rows.extend(collector())
        return rows, {"source": source, "status": "ok", "seen": len(rows)}
    except (OSError, ValueError, KeyError) as error:
        if isinstance(error, HeadHunterError):
            detail = str(error)
        else:
            detail = f"HTTP {error.code}" if hasattr(error, "code") else type(error).__name__
        return rows, {"source": source, "status": "partial" if rows else "error",
                      "seen": len(rows), "detail": detail}


def read_telegram(connection, cutoff, checked):
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='telegram_post'"
    ).fetchone():
        return []
    rows = connection.execute(
        "SELECT * FROM telegram_post WHERE published_at >= ? ORDER BY published_at DESC",
        (cutoff.isoformat(),),
    )
    return [result for row in rows if (result := telegram_job(row, checked)) is not None]


def fingerprint(item):
    if not item["source"].startswith("@"):
        return None
    content = re.sub(r"https?://\S+|@[a-zA-Z0-9_]+|#[\w-]+", " ", item.get("source_excerpt") or "")
    words = re.findall(r"\w+", content.lower())
    if len(words) < 35:
        return None
    return hashlib.sha256(" ".join(words[:140]).encode()).hexdigest()


def normalized_role(item):
    if not item.get("company") or not item.get("published"):
        return None
    title = re.sub(r"^.*?\bищ(?:ет|ут)\s+", "", item["title"].lower())
    title = re.split(r"\s+(?:с зарплатой|до \d|от \d)", title)[0]
    normalized = re.sub(r"[^\w]+", " ", title).strip()
    company = re.sub(r"[^\w]+", "", item["company"].lower())
    return (company, normalized) if company and len(normalized.split()) > 1 else None


def telegram_title(item):
    """Role title without channel decoration, for spotting the same post in several channels."""
    title = re.sub(r"^\W*(?:ваканси[яи]|vacancy)\b", "", item["title"].lower().replace("ё", "е"))
    words = re.findall(r"\w+", title)
    return " ".join(words) if len(words) > 1 else None


GENERIC_EMPLOYER_WORDS = {"компания", "группа", "холдинг", "партнер", "команда", "стартап", "студия",
                          "group", "company", "holding", "partner", "technologies", "solutions"}


def words_of(text):
    return " ".join(re.findall(r"\w+", (text or "").lower().replace("ё", "е")))


def employer_name(item):
    """Company name up to the first period or comma ("Т-Банк. ИТ. Разработка" → "т банк")."""
    name = words_of(re.split(r"[.,]", item.get("company") or "", maxsplit=1)[0])
    return name if len(name) >= 3 else None


def same_post(first, second):
    """Telegram cross-posts of one vacancy: same role, same employer, published a few days apart."""
    if not (first["source"].startswith("@") or second["source"].startswith("@")):
        return False
    first_date, second_date = published_date(first), published_date(second)
    if not first_date or not second_date or abs((first_date - second_date).days) > 5:
        return False
    if telegram_title(first) != telegram_title(second):
        return False
    first_employer, second_employer = employer_name(first), employer_name(second)
    if first_employer and second_employer:
        return first_employer == second_employer
    # One channel omits the company line: accept only if its text names the other's employer in full.
    known, other = (first_employer, second) if first_employer else (second_employer, first)
    if not known:
        return False
    text = f" {words_of(other.get('source_excerpt'))} "
    lead = known.split()[0]
    # "Syberry CIS" is announced as "Syberry ищет …": a distinctive first word is enough.
    distinctive = len(lead) >= 5 and lead not in GENERIC_EMPLOYER_WORDS
    return f" {known} " in text or (distinctive and f" {lead} " in text)


def keeper(first, second):
    """The card that stays: a direct listing, then one with a known company, then the earlier post."""
    rank = lambda item: (item["source"].startswith("@"), not item.get("company"), item.get("published") or "")
    return (first, second) if rank(first) <= rank(second) else (second, first)


def collapse_existing(connection, existing):
    """Merge cross-posted duplicates saved by earlier runs; cards with history are never removed."""
    tracked = {row[0] for row in connection.execute(
        "SELECT url FROM opportunity WHERE status <> 'new' UNION SELECT url FROM application_event")}
    groups = {}
    for item in existing.values():
        if key := telegram_title(item):
            groups.setdefault(key, []).append(item["url"])
    collapsed = 0
    for urls in groups.values():
        for i, first_url in enumerate(urls):
            for second_url in urls[i + 1:]:
                if first_url not in existing or second_url not in existing:
                    continue
                keep, drop = keeper(existing[first_url], existing[second_url])
                if drop["url"] in tracked or not same_post(keep, drop):
                    continue
                merged = merge(drop, keep)
                merged["url"] = keep["url"]
                existing[keep["url"]] = merged
                del existing[drop["url"]]
                connection.execute("DELETE FROM opportunity WHERE url = ?", (drop["url"],))
                hunter.upsert(connection, merged)
                collapsed += 1
    return collapsed


def merge(older, newer):
    old_direct = not older["source"].startswith("@")
    new_direct = not newer["source"].startswith("@")
    preferred = newer if new_direct or not old_direct else older
    fallback = older if preferred is newer else newer
    combined = fallback | {key: value for key, value in preferred.items() if value not in (None, "", [], "unknown")}
    if preferred.get("source_excerpt") and fallback.get("source_excerpt"):
        combined["source_excerpt"] = max(preferred["source_excerpt"], fallback["source_excerpt"], key=len)
    if "published" in preferred and preferred["published"]:
        combined["published"] = preferred["published"]
    combined["checked"] = max(older.get("checked", ""), newer.get("checked", ""))
    evidence = {}
    for item in (older, newer):
        for origin in [*item.get("origins", []), {"source": item["source"], "url": item.get("source_url", item["url"])}]:
            evidence[origin["url"]] = origin
    combined["origins"] = list(evidence.values())
    if newer.get("availability") == "listed" or older.get("availability") == "listed":
        combined["availability"] = "listed"
    return combined


def save_results(connection, listings, profile, checked):
    existing = {
        row["url"]: json.loads(row["payload"])
        for row in connection.execute("SELECT url, payload FROM opportunity")
    }
    collapsed = collapse_existing(connection, existing)
    known_origin = {
        evidence["url"]: item["url"]
        for item in existing.values() for evidence in item.get("origins", [])
    }
    by_content = {key: item["url"] for item in existing.values() if (key := fingerprint(item))}
    by_role, by_title = {}, {}
    for item in existing.values():
        if key := telegram_title(item):
            by_title.setdefault(key, []).append(item["url"])
        key = normalized_role(item)
        if key and published_date(item):
            by_role.setdefault(key, []).append(item["url"])
    added, updated, duplicates = set(), set(), 0
    for item in listings:
        if not relevance(item):
            continue
        if item.get("pay_excerpt"):
            item.update(salary_evidence(item.pop("pay_excerpt"), item["type"] == "one_off"))
        raw_url = item.pop("source_url", item["url"])
        key = fingerprint(item)
        title_key = normalized_role(item)
        observed = published_date(item)
        url = item["url"]
        canonical = url if url in existing else known_origin.get(raw_url) or (by_content.get(key) if key else None)
        if not canonical and title_key and observed:
            for other in by_role.get(title_key, []):
                previous = existing[other]
                other_date = published_date(previous)
                cross_post = item["source"].startswith("@") or previous["source"].startswith("@")
                if cross_post and other_date and abs((observed - other_date).days) <= 5:
                    canonical = other
                    break
        if not canonical and (twin_key := telegram_title(item)):
            canonical = next((other for other in by_title.get(twin_key, [])
                              if other in existing and same_post(existing[other], item)), None)
        canonical = canonical or url
        if canonical != url:
            duplicates += 1
        item["origins"] = [{"source": item["source"], "url": raw_url}]
        if raw_url != url:
            item["origins"].append({"source": "Прямая ссылка", "url": url})
        item["url"] = canonical
        if canonical in existing:
            item = merge(existing[canonical], item)
            if canonical not in added:
                updated.add(canonical)
        else:
            added.add(canonical)
        known_origin[raw_url] = canonical
        for origin in item.get("origins", []):
            known_origin[origin["url"]] = canonical
        if key:
            by_content[key] = canonical
        if (twin_key := telegram_title(item)) and canonical not in by_title.get(twin_key, []):
            by_title.setdefault(twin_key, []).append(canonical)
        if title_key and canonical not in by_role.get(title_key, []):
            by_role.setdefault(title_key, []).append(canonical)
        existing[canonical] = draft_and_score(item, profile, checked)
    for url in added | updated:
        hunter.upsert(connection, existing[url])
    return {"new": len(added), "updated": len(updated), "duplicates": duplicates + collapsed}


def collect_hh(checked):
    try:
        credentials = load_credentials(Path(hunter.DB).resolve().parent)
    except HeadHunterError as error:
        return [], {"source": "HeadHunter", "status": "error", "detail": str(error)}
    except OSError:
        return [], {"source": "HeadHunter", "status": "error", "detail": "Локальный файл авторизации HH недоступен"}
    if not credentials:
        return [], {"source": "HeadHunter", "status": "disabled", "detail": MISSING}
    return as_jsonable("HeadHunter", lambda: hh_jobs(checked, *credentials))


def profile_path():
    """Personal profile lives with the data, so reinstalling the code never replaces it."""
    if os.environ.get("JOB_HUNTER_PROFILE"):
        return Path(os.environ["JOB_HUNTER_PROFILE"])
    personal = Path(hunter.DB).resolve().parent / "profile.json"
    return personal if personal.is_file() else ROOT / "profile.example.json"


def run(days, output):
    output.mkdir(parents=True, exist_ok=True)
    checked = datetime.now(MSK).date().isoformat()
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    profile = json.loads(profile_path().read_text(encoding="utf-8"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        habr = pool.submit(as_jsonable, "Хабр Карьера", lambda: habr_jobs(checked))
        connect = pool.submit(as_jsonable, "Connect", lambda: connect_jobs(checked))
        telegram = pool.submit(refresh, config()["channels"], days)
        hh = pool.submit(collect_hh, checked)
        habr_rows, habr_status = habr.result()
        connect_rows, connect_status = connect.result()
        telegram_stats = telegram.result()
        hh_rows, hh_status = hh.result()
    successful_channels = sum(item["detail"] in ("период проверен", "история исчерпана", "достигнут предел страниц")
                              for item in telegram_stats.values())
    telegram_status = {"source": "Telegram", "status": "ok" if successful_channels else "error",
                       "seen": sum(item["posts"] for item in telegram_stats.values()),
                       "channels": successful_channels}
    sources = [telegram_status, habr_status, connect_status, hh_status]
    with hunter.db() as connection:
        hunter.init(connection)
        telegram_rows = read_telegram(connection, cutoff, checked)
        direct_rows = habr_rows + hh_rows
        # Stage Telegram posts first so an active listing from the original site wins on merge.
        stats = save_results(connection, telegram_rows + direct_rows + connect_rows, profile, checked)
        summary = {"date": checked, "time": datetime.now(MSK).isoformat(timespec="seconds"),
                   "sources": sources, "telegram_channels": telegram_stats, **stats}
        connection.execute("CREATE TABLE IF NOT EXISTS search_run (run_at TEXT PRIMARY KEY, summary TEXT NOT NULL)")
        connection.execute("INSERT OR REPLACE INTO search_run VALUES (?, ?)",
                           (summary["time"], json.dumps(summary, ensure_ascii=False)))
    with hunter.db() as connection:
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
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Сбор остановлен: {type(error).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
