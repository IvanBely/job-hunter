"""Render a self-contained Russian-language shortlist."""

from datetime import datetime
from html import escape
import json
from pathlib import Path
from urllib.parse import urlsplit


KINDS = {
    "employment": "Трудоустройство", "part_time": "Частичная занятость",
    "contract_candidate": "Контракт", "one_off": "Разовый проект", "unknown": "Уточнить",
}
FORMATS = {"remote": "Удалённо", "hybrid": "Гибрид", "office": "Офис"}
STATUSES = {
    "new": "Новое", "review": "На рассмотрении", "applied": "Отклик отправлен",
    "interview": "Собеседование", "offer": "Оффер", "rejected": "Отказ", "archived": "Архив",
}


def safe_url(url):
    parts = urlsplit(url)
    if parts.scheme in {"http", "https"} and parts.hostname and not parts.username:
        return escape(url, quote=True)
    return "#"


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


def records(connection):
    data = [json.loads(row["payload"]) | {"status": row["status"]}
            for row in connection.execute("SELECT payload, status FROM opportunity")]
    return sorted(data, key=lambda item: (
        item.get("status") in {"rejected", "archived"},
        -(item.get("score") or {"A": 76, "B": 58, "C": 40}.get(item.get("priority"), 0)),
        -int((item.get("published") or item.get("checked") or "2000-01-01")[:10].replace("-", ""))
    ))


def source_summary(entry):
    if entry["status"] == "ok":
        suffix = f" · {entry['channels']} лент" if "channels" in entry else ""
        count = entry.get("seen")
        return f"{count} записей{suffix}" if isinstance(count, int) else "Обновлён"
    if entry["status"] == "partial":
        return f'{entry["seen"]} записей · источник обновлён частично ({entry["detail"]})'
    return entry.get("detail", "Ошибка источника")


HH_IMPORT = """
<details class="hh-import">
  <summary>Добавить вакансии HeadHunter</summary>
  <form id="hh-import">
    <label for="hh-links">Скопированные ссылки на вакансии</label>
    <textarea id="hh-links" rows="3" placeholder="https://hh.ru/vacancy/…"></textarea>
    <label for="hh-email">Или письмо автопоиска HH (.eml)</label>
    <input id="hh-email" type="file" accept=".eml,message/rfc822">
    <button type="submit" class="copy">Добавить в подборку</button>
    <p id="hh-import-status" role="status"></p>
    <a id="hh-refresh" href="/" hidden>Обновить список вакансий</a>
  </form>
</details>
"""


def markup(connection, summary, editable=False):
    e = lambda value: escape(str(value or ""), quote=True)
    data = records(connection)
    groups = {
        "job": sum(item.get("type") == "employment" for item in data),
        "project": sum(item.get("type") in {"contract_candidate", "one_off", "part_time"} for item in data),
        "unknown": sum(item.get("type") not in {"employment", "contract_candidate", "one_off", "part_time"} for item in data),
    }
    tabs = (
        ("all", "Все предложения", len(data)), ("job", "Основная работа", groups["job"]),
        ("project", "Проекты и подработка", groups["project"]), ("unknown", "Уточнить условия", groups["unknown"]),
    )
    buttons = "".join(
        f'<button type="button" class="tab" data-filter="{name}" aria-pressed="{str(name == "all").lower()}">'
        f'{label} <span>{count}</span></button>' for name, label, count in tabs
    )
    chips = "".join(
        f'<li><b>{e(entry["source"])}</b> {e(source_summary(entry))}</li>' for entry in summary.get("sources", [])
    )
    dates = e(summary.get("date", ""))
    cards = []
    for item in data:
        kind = item.get("type") or "unknown"
        status = item.get("status") or "new"
        group = "job" if kind == "employment" else "project" if kind in {"contract_candidate", "one_off", "part_time"} else "unknown"
        company = e(item.get("company"))
        url = item["url"]
        origins = [origin for origin in item.get("origins", []) if origin["url"] != url]
        links = "".join(f' <a href="{safe_url(origin["url"])}" target="_blank" rel="noopener">{e(origin["source"])}</a>'
                        for origin in origins[:5])
        notes = [
            item.get("source"), KINDS.get(kind, "Уточнить"),
            FORMATS.get(item.get("work_format")), item.get("location"),
            (item.get("published") or "")[:10] or None,
        ]
        if item.get("availability") in {"telegram_post_unverified", "hh_import_unverified"}:
            notes.append("Актуальность проверить")
        match = f'<p>{e(item["analysis"])}</p>' if item.get("analysis") else ""
        action = f'<p class="next">{e(item["next_action"])}</p>' if item.get("next_action") else ""
        draft = (f'<details><summary>Черновик отклика</summary><p class="letter">{e(item["letter"])}</p>'
                 '<button type="button" class="copy">Скопировать</button></details>') if item.get("letter") else ""
        status_select = ""
        if editable:
            options = "".join(f'<option value="{key}" {"selected" if key == status else ""}>{value}</option>'
                              for key, value in STATUSES.items())
            status_select = f'<label class="sr-only">Статус</label><select class="set-status">{options}</select>'
        else:
            status_select = f'<span class="status">{e(STATUSES.get(status))}</span>'
        cards.append(f'''<article data-group="{group}" data-status="{e(status)}" data-url="{e(url)}">
  <div class="meta">{e(" · ".join(str(x) for x in notes if x))}</div>
  <h2>{company + " · " if company else ""}{e(item["title"])}</h2>
  <div class="pay">{e(pay(item))}</div>
  {match}{action}{draft}
  <div class="links"><a href="{safe_url(url)}" target="_blank" rel="noopener">Открыть объявление</a>{links}{status_select}</div>
</article>''')
    return f'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Job Hunter</title>
<style>
:root{{--paper:#f5f4ed;--ink:#172a27;--muted:#4a625e;--accent:#0f674f;--line:#d3dcd4;--white:#fff}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--paper);color:var(--ink);font:16px/1.48 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}
main{{max-width:1060px;margin:auto;padding:40px 22px 65px}} header{{padding:25px 0 16px}} h1{{font:700 clamp(42px,8vw,82px)/.95 Georgia,serif;letter-spacing:-.06em;margin:0 0 16px}}
header p,.meta,.next,.status{{color:var(--muted)}} ul{{display:flex;flex-wrap:wrap;gap:8px;list-style:none;padding:0}} li,.tab{{padding:8px 12px;border:1px solid var(--line);border-radius:8px;background:var(--white)}}
.controls{{display:flex;gap:9px;flex-wrap:wrap;padding:16px 0}} button,select,input{{font:inherit;color:inherit}} button{{cursor:pointer}} input,select{{padding:9px;border-radius:8px;border:1px solid var(--line);background:#fff}} input{{flex:1;min-width:215px}}
.tab[aria-pressed=true]{{background:var(--accent);color:white;border-color:var(--accent)}} .tab span{{padding-left:.2em;opacity:.85}}
article{{background:var(--white);border:1px solid var(--line);border-left:4px solid #6fae91;border-radius:13px;padding:21px 24px;margin:12px 0}} article[data-group=project]{{border-left-color:#cd9f43}}
h2{{font-size:clamp(20px,3vw,27px);line-height:1.16;margin:.35rem 0}} article p{{margin:.55em 0;white-space:pre-wrap}} .pay{{font-weight:680}}
.meta,.links,.status{{font-size:.875em}} a{{color:var(--accent);text-underline-offset:.2em}} .links{{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin-top:12px}} .status,.links select{{margin-left:auto}}
summary{{cursor:pointer;color:var(--accent)}} details{{margin:12px 0}} .copy{{padding:6px 11px;background:white;border-radius:7px;border:1px solid var(--line)}}
.sr-only{{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}}
.hh-import{{padding:13px;border:1px solid var(--line);border-radius:8px;background:var(--white)}}
.hh-import form{{display:grid;gap:8px;margin:10px 0 0}}
.hh-import textarea{{font:inherit;padding:8px;resize:vertical;border:1px solid var(--line);border-radius:6px}}
.hh-import button{{justify-self:start}}
.hh-import p:empty{{display:none}}
@media(max-width:600px){{main{{padding:16px 12px 40px}} article{{padding:17px}} .status{{margin-left:0}}}}
</style></head>
<body><main>
<header><h1>Job Hunter</h1><p>Подборка вакансий и проектов · {dates}</p><ul>{chips}</ul></header>
{HH_IMPORT if editable else ""}
<div class="controls" role="group" aria-label="Тип предложения">{buttons}</div>
<div class="controls"><input id="q" type="search" aria-label="Поиск по вакансиям" placeholder="Компания, стек или задача">
<select id="status" aria-label="Фильтр по статусу"><option value="">Активные в трекере</option>
<option value="all">Все статусы</option><option value="new">Новое</option><option value="review">На рассмотрении</option>
<option value="applied">Отклик отправлен</option><option value="interview">Собеседование</option>
<option value="offer">Оффер</option><option value="rejected">Отказ</option><option value="archived">Архив</option></select></div>
<p id="count" aria-live="polite"></p><section aria-label="Предложения">{"".join(cards)}</section></main>
<script>
const q = document.getElementById("q"), filterStatus = document.getElementById("status");
const count = document.getElementById("count"), tabs = [...document.querySelectorAll(".tab")];
const cards = [...document.querySelectorAll("article")];
let group = "all";
function filter() {{
  let matches = 0;
  for (const card of cards) {{
    const status = card.dataset.status;
    const selected = filterStatus.value;
    const validStatus = selected === "all" || (selected ? status === selected : !["archived","rejected"].includes(status));
    card.hidden = !validStatus || (group !== "all" && card.dataset.group !== group)
      || !card.textContent.toLowerCase().includes(q.value.trim().toLowerCase());
    if (!card.hidden) matches++;
  }}
  count.textContent = matches ? "Показано " + matches : "По выбранным условиям ничего нет";
}}
for (const tab of tabs) tab.addEventListener("click", () => {{
  group = tab.dataset.filter;
  for (const element of tabs) element.setAttribute("aria-pressed", element === tab);
  filter();
}});
q.addEventListener("input", filter); filterStatus.addEventListener("change", filter); filter();
for (const button of document.querySelectorAll(".copy")) button.addEventListener("click", async () => {{
  const letter = button.parentElement.querySelector(".letter").textContent;
  try {{ await navigator.clipboard.writeText(letter); button.textContent = "Скопировано"; }}
  catch {{ const range = document.createRange(); range.selectNodeContents(button.parentElement.querySelector(".letter"));
    const selection = window.getSelection(); selection.removeAllRanges(); selection.addRange(range);
    button.textContent = "Текст выделен"; }}
}});
for (const field of document.querySelectorAll(".set-status")) field.addEventListener("change", async () => {{
  const card = field.closest("article"), old = card.dataset.status;
  field.disabled = true;
  try {{
    const result = await fetch("/status", {{method:"POST", headers:{{"Content-Type":"application/json"}},
        body:JSON.stringify({{url:card.dataset.url,status:field.value}})}});
    if (!result.ok) throw new Error();
    card.dataset.status = field.value; filter();
  }} catch {{ field.value = old; alert("Статус не сохранён. Попробуйте ещё раз."); }}
  finally {{ field.disabled = false; }}
}});
const importer = document.getElementById("hh-import");
if (importer) importer.addEventListener("submit", async (event) => {{
  event.preventDefault();
  const links = document.getElementById("hh-links");
  const attachment = document.getElementById("hh-email");
  const status = document.getElementById("hh-import-status");
  const reload = document.getElementById("hh-refresh");
  const button = event.submitter;
  const file = attachment.files[0], content = links.value.trim();
  if ((!file && !content) || (file && content)) {{
    status.textContent = "Для одного импорта выберите письмо или вставьте ссылки.";
    return;
  }}
  button.disabled = true;
  status.textContent = "Читаю вакансии…";
  try {{
    const response = await fetch("/import/hh", {{
      method: "POST",
      headers: {{"Content-Type": file ? "message/rfc822" : "text/plain"}},
      body: file || content,
    }});
    if (!response.ok) {{
      status.textContent = await response.text() || "Импорт не удался.";
      return;
    }}
    const result = await response.json();
    status.textContent = `Добавлено ${{result.new}}, обновлено ${{result.updated}}, уже в подборке ${{result.existing}}.`;
    reload.hidden = false;
    links.value = "";
    attachment.value = "";
  }} catch {{
    status.textContent = "Панель не смогла прочитать письмо или ссылки.";
  }} finally {{
    button.disabled = false;
  }}
}});
</script></body></html>'''


def write_report(connection, destination, summary):
    target = Path(destination)
    temporary = target.with_suffix(".html.tmp")
    temporary.write_text(markup(connection, summary), encoding="utf-8")
    temporary.replace(target)
