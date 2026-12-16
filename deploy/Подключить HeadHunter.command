#!/bin/bash
set -euo pipefail

app_dir="$HOME/Library/Application Support/Job Hunter"
label="com.ivan.job-hunter.refresh"
domain="gui/$(id -u)"
plist="$HOME/Library/LaunchAgents/$label.plist"
python_path="$(/usr/libexec/PlistBuddy -c 'Print :ProgramArguments:0' "$plist")"
"$python_path" -B "$app_dir/code/hh_auth.py" configure --state "$app_dir/state"

if /bin/launchctl kickstart "$domain/$label"; then
    printf '%s\n' "Сбор Job Hunter запущен. Обнови панель после завершения."
else
    printf '%s\n' "Токен сохранён. Источник подключится при следующем запуске Job Hunter."
fi
