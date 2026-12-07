#!/bin/bash
set -euo pipefail
umask 077

source_dir="$(cd "$(dirname "$0")/.." && pwd)"
app_dir="$HOME/Library/Application Support/Job Hunter"
agents="$HOME/Library/LaunchAgents"
domain="gui/$(id -u)"
runtime="${JOB_HUNTER_PYTHON:-$(command -v python3)}"
restore="${1:-}"

"$runtime" -c 'import sys; assert sys.version_info >= (3, 10), "Нужен Python 3.10+"'
/usr/bin/install -d -m 0700 "$app_dir" "$app_dir/code" "$app_dir/state"
/bin/mkdir -p "$agents"

# Personal files live in state/ and a reinstall never replaces them.
# Earlier versions kept the edited profile and hand-picked listings in code/: move them over once.
if [[ ! -e "$app_dir/state/profile.json" ]]; then
    profile="$source_dir/profile.example.json"
    [[ -f "$app_dir/code/profile.example.json" ]] && profile="$app_dir/code/profile.example.json"
    /usr/bin/install -m 0600 "$profile" "$app_dir/state/profile.json"
fi
if [[ ! -e "$app_dir/state/opportunities.json" && -f "$app_dir/code/opportunities.json" ]] \
   && ! /usr/bin/cmp -s "$app_dir/code/opportunities.json" "$source_dir/opportunities.json"; then
    /usr/bin/install -m 0600 "$app_dir/code/opportunities.json" "$app_dir/state/opportunities.json"
fi

for name in hunter.py telegram_jobs.py public_telegram.py pipeline.py job_sources.py hh_auth.py hh_import.py matching.py report.py \
            desk.py backup.py local_update.py sources.csv opportunities.json telegram_channels.json profile.example.json; do
    /usr/bin/install -m 0600 "$source_dir/$name" "$app_dir/code/$name"
done

if [[ -n "$restore" && ! -e "$app_dir/state/hunter.sqlite3" ]]; then
    "$runtime" - "$restore/hunter.sqlite3" "$app_dir/state/hunter.sqlite3" <<'PY'
import os
from pathlib import Path
import sqlite3
import sys

original, destination = map(Path, sys.argv[1:])
target = destination.with_suffix(".transfer")
with sqlite3.connect(original.resolve().as_uri() + "?mode=ro", uri=True) as source, sqlite3.connect(target) as copy:
    source.backup(copy)
    if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise RuntimeError("Резервная база не прошла проверку")
os.chmod(target, 0o600)
target.replace(destination)
PY
    for name in last-run.json report.html; do
        if [[ -f "$restore/$name" ]]; then
            /usr/bin/install -m 0600 "$restore/$name" "$app_dir/state/$name"
        fi
    done
fi

"$runtime" - "$app_dir" "$agents" "$runtime" <<'PY'
from pathlib import Path
import plistlib
import sys

app, agents = map(Path, sys.argv[1:3])
python = sys.argv[3]
code = app / "code"
state = app / "state"
env = {
    "JOB_HUNTER_DB": str(state / "hunter.sqlite3"),
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONUNBUFFERED": "1",
    "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
}
for name, entry, args, extra in (
    ("dashboard", "desk.py", ["--port", "18764"], {"RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 15}),
    ("refresh", "local_update.py", [], {"StartCalendarInterval": {"Hour": 9, "Minute": 0}}),
):
    label = "com.ivan.job-hunter." + name
    path = agents / f"{label}.plist"
    staging = path.with_suffix(".plist.new")
    data = {
        "Label": label,
        "ProgramArguments": [python, "-B", str(code / entry), *args],
        "WorkingDirectory": str(code),
        "EnvironmentVariables": env,
        "StandardOutPath": str(state / f"{name}.log"),
        "StandardErrorPath": str(state / f"{name}-error.log"),
        "Umask": 0o077,
        **extra,
    }
    with staging.open("wb") as file:
        plistlib.dump(data, file)
    staging.chmod(0o644)
    staging.replace(path)
PY

for name in dashboard refresh; do
    label="com.ivan.job-hunter.$name"
    plist="$agents/$label.plist"
    /usr/bin/plutil -lint "$plist"
    if /bin/launchctl print "$domain/$label" >/dev/null 2>&1; then
        /bin/launchctl bootout "$domain/$label"
        sleep 1
    fi
    if ! /bin/launchctl bootstrap "$domain" "$plist"; then
        sleep 1
        if ! /bin/launchctl print "$domain/$label" >/dev/null 2>&1; then
            /bin/launchctl bootstrap "$domain" "$plist"
        fi
    fi
done
printf '%s\n' "Панель Job Hunter установлена. Адрес http://127.0.0.1:18764/"
