#!/bin/bash
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
script_dir="$(cd "$(dirname "$0")" && pwd -P)"
state="$HOME/Library/Application Support/Job Hunter/state"
first_install=0
if [[ ! -e "$state/hunter.sqlite3" && ! -e "$state/last-run.json" ]]; then
    first_install=1
fi

/bin/bash "$script_dir/install-mac.sh"
if [[ "$first_install" == 1 ]]; then
    /bin/launchctl kickstart "gui/$(id -u)/com.ivan.job-hunter.refresh"
fi
exec /bin/bash "$script_dir/Открыть Job Hunter.command"
