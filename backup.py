"""Rotate consistent local SQLite snapshots."""

from datetime import datetime
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

import hunter


def main():
    database = Path(hunter.DB).resolve()
    if not database.is_file():
        return
    directory = database.parent / "backups"
    directory.mkdir(mode=0o700, exist_ok=True)
    today = datetime.now(ZoneInfo("Europe/Moscow")).date().isoformat()
    target = directory / f"hunter-{today}.sqlite3"
    temporary = directory / f".hunter-{today}.tmp"
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as original, sqlite3.connect(temporary) as backup:
        original.backup(backup)
        if backup.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("Резервная копия SQLite не прошла проверку")
    temporary.chmod(0o600)
    temporary.replace(target)
    for path in sorted(directory.glob("hunter-????-??-??.sqlite3"), reverse=True)[14:]:
        path.unlink()


if __name__ == "__main__":
    main()
