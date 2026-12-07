#!/bin/bash
set -euo pipefail

version="${1:?Укажите версию релиза}"
root="$(cd "$(dirname "$0")/.." && pwd)"
[[ "$version" =~ ^[0-9a-f]{7,40}$ ]]
[[ "$(id -u)" -eq 0 ]]

app=/opt/job-hunter
state=/var/lib/job-hunter
config=/etc/job-hunter
if ! id job-hunter >/dev/null 2>&1; then
    useradd --system --user-group --no-create-home --shell /usr/sbin/nologin job-hunter
fi

install -d -m 0755 "$app/releases"
install -d -m 0700 -o job-hunter -g job-hunter "$state"
install -d -m 0700 "$config"
target="$app/releases/$version"
install -d -m 0755 "$target"
for file in hunter.py telegram_jobs.py public_telegram.py pipeline.py job_sources.py hh_auth.py hh_import.py matching.py report.py \
            desk.py backup.py sources.csv opportunities.json telegram_channels.json profile.example.json; do
    install -m 0644 "$root/$file" "$target/$file"
done
ln -sTfn "$target" "$app/.current-next"
mv -Tf "$app/.current-next" "$app/current"
for unit in job-hunter.service job-hunter.timer job-hunter-dashboard.service; do
    install -m 0644 "$root/deploy/$unit" "/etc/systemd/system/$unit"
done
systemctl daemon-reload
printf 'Job Hunter %s установлен.\n' "$version"
