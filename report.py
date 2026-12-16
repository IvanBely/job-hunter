"""Render the dashboard, private snapshots and the public demo with the same UI assets."""

from datetime import datetime
from html import escape
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from candidate import profile_path, read_profile
from matching import draft_and_score, is_unmatched_auto_record


ASSETS = Path(__file__).resolve().parent / "demo"
FORMATS = {"remote": "Удалённо", "hybrid": "Гибрид", "office": "Офис"}
KINDS = {"employment": "Трудоустройство", "part_time": "Частичная занятость",
         "contract_candidate": "Контракт", "one_off": "Разовый проект"}
AUTHOR = ('<p class="author">Автор — Иван Беляков · '
          '<a href="https://github.com/IvanBely" target="_blank" rel="noopener">GitHub</a> · '
          '<a href="https://t.me/Ivan_punchman" target="_blank" rel="noopener">Telegram</a></p>')
STATUSES = {
    "new": "Новое", "review": "На рассмотрении", "applied": "Отклик отправлен",
    "interview": "Собеседование", "offer": "Оффер", "rejected": "Отказ", "archived": "Архив",
}


def safe_url(url):
    if not isinstance(url, str) or any(ord(char) < 32 or char == chr(92) for char in url):
        return None
    try:
        parts = urlsplit(url)
        if parts.scheme in {"http", "https"} and parts.hostname and parts.username is None:
            return url
    except ValueError:
        pass
    return None


def pay(item):
    low, high = item.get("pay_min"), item.get("pay_max")
    if not low and not high:
        return "Не указана"
    def amount(value):
        return f"{value:,}".replace(",", " ")
    if low and high and low != high:
        text = f"{amount(low)}–{amount(high)}"
    elif low and high:
        text = amount(low)
    else:
        text = f"от {amount(low)}" if low else f"до {amount(high)}"
    units = {"month": "/ мес.", "hour": "/ час", "shift": "за смену", "service": "за услугу", "project": "за проект"}
    taxes = {"net": "на руки", "gross": "до налогов"}
    code = "₽" if item.get("currency") == "RUB" else item.get("currency")
    return " ".join(str(part) for part in (text, code, units.get(item.get("pay_unit")), taxes.get(item.get("tax"))) if part)


def job_view(item, profile=None):
    kind = item.get("type")
    group = "Вакансия" if kind == "employment" else "Проект" if kind in KINDS else "Уточнить"
    company = item.get("company") or "Компания не указана"
    initials = "".join(word[0].upper() for word in company.split()[:2]) if item.get("company") else "—"
    origins = []
    seen = set()
    for origin in [{"url": item["url"], "source": "Открыть объявление"}, *(item.get("origins") or [])]:
        url = safe_url(origin.get("url"))
        if url and url not in seen:
            origins.append({"url": url, "label": origin.get("source") or "Источник"})
            seen.add(url)
    return {
        "id": item["url"], "title": item["title"], "company": company, "initials": initials,
        "color": 0, "source": item.get("source") or "", "origins": origins,
        "mode": FORMATS.get(item.get("work_format"), "Не указан"), "kind": group,
        "engagement": KINDS.get(kind, "Уточнить условия"), "location": item.get("location") or "Не указана",
        "posted": (item.get("published") or "")[:10], "checked": (item.get("checked") or "")[:10],
        "salary": pay(item),
        "status": item["status"], "priority": item.get("priority"),
        "score": item.get("score"), "score_breakdown": item.get("score_breakdown") or [],
        "matches": item.get("matches") or [], "stack": item.get("skills") or [],
        "description": item.get("source_excerpt") or item.get("description") or "",
        "tasks": item.get("tasks") or [], "analysis": item.get("analysis") or "",
        "nextAction": item.get("next_action") or "", "letter": item.get("letter") or "",
        "unverified": item.get("availability") in {"telegram_post_unverified", "hh_import_unverified"},
        "screenedOut": item["status"] == "new" and not item["tracked"] and is_unmatched_auto_record(item, profile),
    }


def current_profile(connection):
    # The snapshot CLI can open a different database from the running desk.
    database = connection.execute("PRAGMA database_list").fetchone()[2]
    try:
        profile = read_profile(profile_path(database))
    except (OSError, ValueError):
        return None
    return profile if isinstance(profile, dict) else None


def explain_prior_score(item, profile):
    """Reconstruct only when recorded inputs and outputs corroborate the current calculation."""
    if not profile or not isinstance(item.get("matches"), list) or not isinstance(item.get("score"), int):
        return None
    try:
        for key in ("checked", "published"):
            datetime.fromisoformat(item[key])
        calculated = draft_and_score(item.copy(), profile, item["checked"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if calculated["score"] == item["score"] and calculated["matches"] == item["matches"]:
        return calculated["score_breakdown"]
    return None


def records(connection):
    # Keep prior, untracked, out-of-profile records accessible under «Все статусы».
    rows = connection.execute("""
        SELECT o.url, o.payload, o.status,
               o.url IN (SELECT url FROM application_event) AS tracked
          FROM opportunity o ORDER BY o.url
    """)
    jobs = []
    profile = current_profile(connection)
    for row in rows:
        item = json.loads(row["payload"]) | {key: row[key] for key in ("url", "status", "tracked")}
        job = job_view(item, profile)
        if not job["score_breakdown"]:
            explanation = explain_prior_score(item, profile)
            if explanation:
                job["score_breakdown"] = explanation
                job["scoreReconstructed"] = True
        jobs.append(job)
    # Stable ties prefer the more recent posting. Unscored imports go after ranked records.
    jobs.sort(key=lambda job: job["posted"], reverse=True)
    jobs.sort(key=lambda job: job["score"] if isinstance(job["score"], (int, float)) else -1, reverse=True)
    return jobs


def source_summary(entry):
    status = entry.get("status")
    if status == "disabled":
        return "Не подключён" if entry.get("source") == "HeadHunter" else "Отключён"
    if status == "ok":
        suffix = f" · {entry['channels']} лент" if "channels" in entry else ""
        count = entry.get("seen")
        return f"{count} записей{suffix}" if isinstance(count, int) else "Обновлён"
    if status == "partial":
        return f'{entry.get("seen", 0)} записей · частично обновлён ({entry.get("detail", "")})'
    return str(entry.get("detail") or "Ошибка источника")


def source_details(summary):
    entries = summary.get("sources") or []
    if not entries:
        return ""
    rows = "".join(
        f'<div><dt>{escape(str(entry.get("source", "")))}</dt><dd>{escape(source_summary(entry))}</dd></div>'
        for entry in entries
    )
    return f'<details class="local-tools"><summary>Источники</summary><dl>{rows}</dl></details>'


def json_block(identifier, value):
    # Script elements contain raw text even when type=application/json.
    data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    return f'<script type="application/json" id="{identifier}">{data}</script>'


def render_page(jobs, mode, summary=None):
    if mode not in {"live", "snapshot", "demo"}:
        raise ValueError(f"Unknown dashboard mode: {mode}")
    summary = summary or {}
    demo = mode == "demo"
    live = mode == "live"
    badge = {"live": "Локально", "snapshot": "Снимок", "demo": "Демо"}[mode]
    intro = ("Маркетолог ищет постоянную работу и разовые заказы. "
             "В приоритете управление кампаниями и командой. Все предложения вымышлены."
             if demo else "Вакансии и проекты из вашей подборки.")
    if not demo and summary.get("profession"):
        intro = str(summary["profession"]) + " · Вакансии и проекты."
    if summary.get("date"):
        intro += " Обновлено " + str(summary["date"]) + "."
    actions = ('<a class="repo-link" href="https://github.com/IvanBely/job-hunter" target="_blank" rel="noopener">GitHub</a>'
               '<button class="reset" id="reset" type="button" aria-label="Сбросить демо">'
               '<span class="symbol" aria-hidden="true">↻</span>Сбросить</button>') if demo else ""
    tools = source_details(summary)
    if live:
        tools = (ASSETS / "local-tools.html").read_text(encoding="utf-8") + tools
    scripts = {"mode": mode, "statuses": STATUSES}
    priority_filter = (
        '<label class="pick"><span class="visually-hidden">Приоритет</span><select id="priority">'
        '<option value="">Все приоритеты</option><option>A</option><option>B</option><option>C</option>'
        '</select></label>'
    )
    inserts = {
        "<!-- TITLE -->": "<title>Job Hunter · Маркетинг</title>" if demo else "<title>Job Hunter</title>",
        "<!-- DASHBOARD_STYLE -->": f'<style>\n{(ASSETS / "style.css").read_text(encoding="utf-8").rstrip()}\n</style>',
        "<!-- MODE_BADGE -->": f'<span class="demo-badge">{badge}</span>',
        "<!-- TOP_ACTIONS -->": actions,
        "<!-- INTRO -->": f"<p>{escape(intro)}</p>" + (AUTHOR if demo else ""),
        "<!-- PRIORITY_FILTER -->": priority_filter if mode == "snapshot" else "",
        "<!-- LOCAL_TOOLS -->": f'<div class="tools-bar">{tools}</div>' if tools else "",
        "<!-- DASHBOARD_DATA -->": json_block("fixtures", jobs) + "\n" + json_block("dashboard-config", scripts),
        "<!-- LOCAL_APP -->": f'<script>\n{(ASSETS / "local.js").read_text(encoding="utf-8").rstrip()}\n</script>' if live else "",
        "<!-- DASHBOARD_APP -->": f'<script>\n{(ASSETS / "app.js").read_text(encoding="utf-8").rstrip()}\n</script>',
    }
    template = (ASSETS / "index.template.html").read_text(encoding="utf-8").splitlines()
    markers = [line.strip() for line in template]
    for marker in inserts:
        if markers.count(marker) != 1:
            raise ValueError(f"{marker} must appear once in the dashboard template")
    return "\n".join(inserts.get(line.strip(), line) for line in template) + "\n"


def markup(connection, summary, editable=False):
    return render_page(records(connection), "live" if editable else "snapshot", summary)


def write_report(connection, destination, summary):
    target = Path(destination)
    page = markup(connection, summary)
    temporary = None
    try:
        with NamedTemporaryFile(dir=target.parent, delete=False, mode="w", encoding="utf-8") as handle:
            temporary = Path(handle.name)
            handle.write(page)
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
