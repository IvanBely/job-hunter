"""Install the same reviewed application files on macOS and Linux."""

import argparse
import os
from pathlib import Path
import shutil
import tempfile


ROOT = Path(__file__).resolve().parents[1]
RUNTIME_FILES = (
    "backup.py", "dedup.py", "desk.py", "hh_auth.py", "hh_import.py",
    "hunter.py", "job_sources.py", "local_update.py", "matching.py", "pipeline.py",
    "public_telegram.py", "report.py", "telegram_jobs.py", "telegram_session.py",
    "opportunities.json", "profile.example.json", "sources.csv", "telegram_channels.json",
    "demo/index.template.html", "demo/style.css", "demo/app.js",
    "demo/local-tools.html", "demo/local.js",
)


def install(source, target, private=False):
    directory_mode, file_mode = (0o700, 0o600) if private else (0o755, 0o644)
    target.mkdir(mode=directory_mode, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target) as staging:
        staged = Path(staging) / "new"
        previous = Path(staging) / "previous"
        for name in RUNTIME_FILES:
            copy = staged / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, copy)
            copy.chmod(file_mode)
            installed = target / name
            if installed.exists():
                backup = previous / name
                backup.parent.mkdir(parents=True, exist_ok=True)
                os.link(installed, backup)

        replaced = []
        try:
            for name in RUNTIME_FILES:
                installed = target / name
                if not installed.parent.exists():
                    installed.parent.mkdir(mode=directory_mode)
                    installed.parent.chmod(directory_mode)
                (staged / name).replace(installed)
                replaced.append(name)
        except OSError:
            for name in reversed(replaced):
                backup = previous / name
                if backup.exists():
                    backup.replace(target / name)
                else:
                    (target / name).unlink()
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--private", action="store_true", help="Install for one local user")
    args = parser.parse_args()
    install(ROOT, args.target, args.private)
