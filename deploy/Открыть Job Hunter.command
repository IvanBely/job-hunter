#!/bin/bash
set -euo pipefail

port=18764
url="http://127.0.0.1:$port"
is_ready() {
    /usr/bin/curl --noproxy '*' -fsS --max-time 2 "$url/" 2>/dev/null \
        | /usr/bin/grep -F '<title>Job Hunter</title>' >/dev/null
}
if ! is_ready; then
    domain="gui/$(id -u)"
    label="com.ivan.job-hunter.dashboard"
    if ! /bin/launchctl print "$domain/$label" >/dev/null 2>&1; then
        plist="$HOME/Library/LaunchAgents/$label.plist"
        if [[ ! -f "$plist" ]]; then
            script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
            printf 'Для первого запуска нужен Python 3.10+. Выполните в Терминале:\n  bash %q\n' "$script_dir/install-mac.sh" >&2
            printf '%s\n' 'Потом откройте Job Hunter ещё раз. Команды для первого сбора есть в INSTALL.md.' >&2
            exit 1
        fi
        /bin/launchctl bootstrap "$domain" "$plist"
    fi
    /bin/launchctl kickstart "$domain/$label" 2>/dev/null || true
    for attempt in {1..10}; do
        if is_ready; then break; fi
        sleep 1
    done
fi
if ! is_ready; then
    printf '%s\n' "Локальная панель Job Hunter не ответила."
    exit 1
fi
/usr/bin/open "$url"
