"""Manage Job Hunter's local SQLite database and command-line interface."""

import argparse
from contextlib import closing
import csv
from datetime import date
import json
import os
from pathlib import Path
import sqlite3
import sys
from urllib.parse import urlsplit

from candidate import profile_path, read_profile


ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("JOB_HUNTER_DB", ROOT / "hunter.sqlite3"))
STATUSES = ("new", "review", "applied", "interview", "offer", "rejected", "archived")


def db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS source (url TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS opportunity (
            url TEXT PRIMARY KEY, title TEXT NOT NULL, company TEXT, kind TEXT,
            priority TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new',
            payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS application_event (
            id INTEGER PRIMARY KEY, url TEXT NOT NULL REFERENCES opportunity(url),
            status TEXT NOT NULL, note TEXT, recorded_at TEXT DEFAULT CURRENT_TIMESTAMP);
    """)
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def upsert(connection, opportunity):
    connection.execute("""
        INSERT INTO opportunity(url, title, company, kind, priority, payload)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(url) DO UPDATE SET
            title=excluded.title, company=excluded.company, kind=excluded.kind,
            priority=excluded.priority, payload=excluded.payload
    """, (
        opportunity["url"], opportunity["title"], opportunity.get("company"),
        opportunity.get("type"), opportunity.get("priority", "B"),
        json.dumps(opportunity, ensure_ascii=False),
    ))


def init(connection):
    with (ROOT / "sources.csv").open(encoding="utf-8-sig", newline="") as stream:
        for source in csv.DictReader(stream, delimiter=";"):
            connection.execute(
                "INSERT OR REPLACE INTO source (url, payload) VALUES (?, ?)",
                (source["url"], json.dumps(source, ensure_ascii=False)),
            )
    # Personal seeds survive reinstalls. Never overwrite newer details or history.
    paths = dict.fromkeys((ROOT / "opportunities.json", DB.resolve().parent / "opportunities.json"))
    for path in paths:
        if path.is_file():
            for item in json.loads(path.read_text(encoding="utf-8")):
                if not connection.execute("SELECT 1 FROM opportunity WHERE url=?", (item["url"],)).fetchone():
                    upsert(connection, item)


def import_feed(connection, path):
    items = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(items, list):
        raise ValueError("JSON должен быть массивом предложений")
    inserted = updated = skipped = 0
    for item in items:
        required = ("url", "title", "source", "checked")
        if not isinstance(item, dict) or not all(isinstance(item.get(key), str) and item[key].strip() for key in required):
            raise ValueError("Нужны непустые url, title, source, checked")
        parsed = urlsplit(item["url"])
        if parsed.scheme not in ("https", "http") or not parsed.netloc:
            raise ValueError("Некорректный URL")
        date.fromisoformat(item["checked"])
        if item.get("priority", "B") not in ("A", "B", "C"):
            raise ValueError("Приоритет A/B/C")

        prior = connection.execute("SELECT payload FROM opportunity WHERE url=?", (item["url"],)).fetchone()
        if prior:
            previous = json.loads(prior[0])
            if previous.get("checked", "") > item["checked"]:
                skipped += 1
                continue
            item = previous | item
            updated += 1
        else:
            inserted += 1
        upsert(connection, item)
    print(f"{path}: +{inserted}, обновлено {updated}, пропущено {skipped}")


def report(connection, destination):
    from report import write_report

    write_report(connection, destination, {})


def hh(connection, query, pages):
    from hh_auth import MISSING, load_credentials
    from job_sources import hh_jobs

    credentials = load_credentials(DB.resolve().parent)
    if not credentials:
        raise ValueError(MISSING)
    queries = [query] if query else read_profile(profile_path(DB))["search"]["hh_queries"]
    for item in hh_jobs(date.today().isoformat(), *credentials, queries=queries, pages=pages):
        prior = connection.execute("SELECT payload FROM opportunity WHERE url=?", (item["url"],)).fetchone()
        opportunity = json.loads(prior[0]) if prior else {}
        opportunity.update(item)
        opportunity.setdefault("priority", "B")
        opportunity.setdefault("analysis", "Требуется проверка полного описания и формата занятости.")
        opportunity.setdefault("next_action", "Проверить и классифицировать")
        upsert(connection, opportunity)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="cmd", required=True)
    check = commands.add_parser("check-profile", help="проверить настройки без сети и базы")
    check.add_argument("--file", type=Path, help="путь к JSON вместо активного профиля")
    check.add_argument("--title", help="проверить заголовок вакансии или заказа")
    check.add_argument("--project", action="store_true", help="использовать правила разовых заказов")
    commands.add_parser("init")
    commands.add_parser("list")
    commands.add_parser("export")
    commands.add_parser("import-feed").add_argument("files", nargs="+")
    commands.add_parser("report").add_argument("destination", nargs="?", default="report.html")
    commands.add_parser("backup").add_argument("destination")
    commands.add_parser("show").add_argument("url")
    status = commands.add_parser("status")
    status.add_argument("url")
    status.add_argument("status", choices=STATUSES)
    status.add_argument("--note", default="")
    headhunter = commands.add_parser("hh")
    headhunter.add_argument("--query", help="разовый запрос вместо списка из профиля")
    headhunter.add_argument("--pages", type=int, default=2)
    args = parser.parse_args()
    if args.cmd == "check-profile":
        from matching import relevance
        profile = read_profile(args.file or profile_path(DB))
        print(profile["profession"])
        if args.title:
            item = {"title": args.title, "type": "one_off" if args.project else "employment"}
            print("Подходит" if relevance(item, profile) else "Не подходит")
        return
    with closing(db()) as connection, connection:
        if args.cmd == "init":
            init(connection)
        elif args.cmd == "list":
            for row in connection.execute("SELECT * FROM opportunity ORDER BY priority, title"):
                item = json.loads(row["payload"])
                print(
                    f'{row["priority"]} | {row["status"]} | {row["kind"]} | {row["company"]} | {row["title"]} | '
                    f'{item.get("pay_min")}..{item.get("pay_max")} {item.get("pay_unit")} {item.get("tax")} | {row["url"]}'
                )
        elif args.cmd == "import-feed":
            for path in args.files:
                import_feed(connection, path)
        elif args.cmd == "report":
            report(connection, args.destination)
        elif args.cmd == "export":
            rows = connection.execute("SELECT * FROM opportunity ORDER BY priority, title")
            items = [dict(row) | {"payload": json.loads(row["payload"])} for row in rows]
            print(json.dumps(items, ensure_ascii=False, indent=2))
        elif args.cmd == "backup":
            destination = Path(args.destination)
            if destination.resolve() == DB.resolve():
                raise ValueError("Резерв не может совпадать с исходной БД")
            if destination.exists():
                raise ValueError("Файл резерва уже существует")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(destination)) as backup:
                connection.backup(backup)
        elif args.cmd == "show":
            row = connection.execute("SELECT * FROM opportunity WHERE url=?", (args.url,)).fetchone()
            if not row:
                parser.error("Предложение не найдено")
            print(json.dumps(dict(row) | {"payload": json.loads(row["payload"])}, ensure_ascii=False, indent=2))
        elif args.cmd == "status":
            cursor = connection.execute("UPDATE opportunity SET status=? WHERE url=?", (args.status, args.url))
            if not cursor.rowcount:
                parser.error("Предложение не найдено")
            connection.execute(
                "INSERT INTO application_event(url, status, note) VALUES (?, ?, ?)",
                (args.url, args.status, args.note),
            )
        elif args.cmd == "hh":
            if not 1 <= args.pages <= 10:
                parser.error("--pages: 1..10")
            hh(connection, args.query, args.pages)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, sqlite3.Error) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        sys.exit(1)
