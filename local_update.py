"""Refresh the local Job Hunter database and keep checked snapshots."""

import fcntl
from pathlib import Path
import sys

import backup
import hunter
import pipeline


def main():
    state = Path(hunter.DB).resolve().parent
    with (state / "update.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Job Hunter уже обновляется.")
            return 0
        backup.main()
        days = 7 if (state / "last-run.json").is_file() else 30
        result = pipeline.run(days, state)
        if result == 0:
            backup.main()
        return result


if __name__ == "__main__":
    sys.exit(main())
