"""Network adapters for employer, Telegram and marketplace listings."""

from datetime import datetime
from html import unescape
import json
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from hh_auth import HeadHunterError, request_json


HABR = "https://career.habr.com"
CONNECT = "https://connect.tg"
CONNECT_PART_TIME = re.compile(r"part[- ]?time|частичн\w* занят|подработ|неполн\w* рабоч", re.I)
CONNECT_FULL_TIME = re.compile(r"full[- ]?time|полн\w* (?:занят|рабоч)|график\s*[:–]?\s*5/2|\bтк рф\b", re.I)
CONNECT_CONTRACT = re.compile(r"аутстафф|outstaff|контракт на \d|проектн\w* занят", re.I)
CONNECT_DELIVERABLE = re.compile(r"^(?:разработк|разработать|настро|созда|создавать|создать|интеграц|интегр|исправ|доработ|перенос|подключ|автоматизац|добавить|скрипт|парсер)", re.I)


def read_page(url, headers=None):
    request = Request(url, headers=headers or {"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=16) as response:
        return response.read(4_000_000).decode("utf-8")


def habr_catalog(url):
    for _ in range(2):
        document = read_page(url)
        state = re.search(
            r'<script\b[^>]*\bdata-ssr-state=(["\'])true\1[^>]*>(.*?)</script>', document, re.S
        )
        if state:
            try:
                payload = json.loads(state[2])
            except json.JSONDecodeError:
                continue
            catalog = payload.get("vacancies") if isinstance(payload, dict) else None
            if isinstance(catalog, dict) and isinstance(catalog.get("list"), list):
                return catalog
    raise ValueError("Каталог Хабр Карьеры не вернул данные")


def habr_jobs(checked, pages=2):
    seen = set()
    for query, filter_employment, page_count in (
        ("Java", "", pages),
        ("Kotlin", "", 1),
        ("Java", "part_time", 1),
    ):
        for page in range(1, page_count + 1):
            params = {"q": query, "type": "all", "sort": "date", "page": page}
            if filter_employment:
                params["employment_type"] = filter_employment
            result = habr_catalog(f"{HABR}/vacancies?{urlencode(params)}")
            for item in result["list"]:
                path = item.get("href") or ""
                if not re.fullmatch(r"/vacancies/\d+", path) or path in seen or item.get("archived"):
                    continue
                employment = item.get("employment")
                if filter_employment and employment != filter_employment:
                    continue
                seen.add(path)
                skills = [skill["title"] for skill in item.get("skills") or []]
                locations = [
                    loc["title"] for loc in item.get("locations") or []
                    if isinstance(loc, dict) and loc.get("title")
                ]
                salary = item.get("salary") or {}
                published = item.get("publishedDate") or {}
                grade = item.get("qualification")
                yield {
                    "url": HABR + path,
                    "title": item["title"],
                    "company": (item.get("company") or {}).get("title"),
                    "grade": grade if isinstance(grade, str) else None,
                    "source": "Хабр Карьера",
                    "checked": checked,
                    "published": published.get("date"),
                    "type": {"full_time": "employment", "part_time": "part_time"}.get(employment, "unknown"),
                    "work_format": "remote" if item.get("remoteWork") else "unknown",
                    "location": ", ".join(locations),
                    "availability": "listed",
                    "skills": skills,
                    "pay_min": integer_salary(salary.get("from")),
                    "pay_max": integer_salary(salary.get("to")),
                    "currency": currency(salary.get("currency")),
                    "pay_unit": "month" if salary.get("from") or salary.get("to") else None,
                    "tax": None,
                }
            if page >= (result["meta"].get("totalPages") or 0):
                break


def integer_salary(value):
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def connect_jobs(checked):
    seen = set()
    for path in ("/orders/development/backend-developer", "/orders/development"):
        document = read_page(CONNECT + path)
        cards = re.findall(r'<article\b[^>]*\border-card-shadow\b[^>]*>(.*?)</article>', document, re.S)
        if not cards:
            raise ValueError("Каталог Connect не вернул карточки")
        for card in cards:
            link = re.search(r'href="(/orders/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"', card)
            title = re.search(r"<h3\b[^>]*>(.*?)</h3>", card, re.S)
            description = re.search(r"<p\b[^>]*>(.*?)</p>", card, re.S)
            if not link or not title or link[1] in seen:
                continue
            seen.add(link[1])
            text = lambda value: unescape(re.sub(r"<[^>]+>", "", value)).strip()
            name = text(title[1])
            body = text(description[1]) if description else ""
            evidence = f"{name} {body}"
            if CONNECT_PART_TIME.search(evidence):
                kind = "part_time"
            elif CONNECT_FULL_TIME.search(evidence):
                kind = "employment"
            elif CONNECT_CONTRACT.search(evidence):
                kind = "contract_candidate"
            elif CONNECT_DELIVERABLE.search(name) or "на kwork" in body.lower():
                kind = "one_off"
            else:
                kind = "unknown"
            yield {
                "url": CONNECT + link[1], "title": name, "source": "Connect",
                "checked": checked, "type": kind,
                "work_format": "remote" if re.search(r"удал[её]н|\bremote\b", evidence, re.I) else "unknown",
                "availability": "listed",
                "source_excerpt": body,
                "pay_excerpt": text(card.split("<p", 1)[0]),
            }


def currency(value):
    key = str(value or "").lower()
    return {"rur": "RUB", "rub": "RUB", "ruble": "RUB", "₽": "RUB",
            "dollar": "USD", "euro": "EUR"}.get(key, key.upper() or None)


def hh_opportunity(item, checked):
    salary_range = item.get("salary_range")
    salary = salary_range or item.get("salary") or {}
    snippet = item.get("snippet") or {}
    employment = item.get("employment_form") or item.get("employment") or {}
    kind = (employment.get("id") or "").lower()
    formats = {form.get("id", "").lower() for form in item.get("work_format") or []}
    work_format = next((name for value, name in (
        ("remote", "remote"), ("hybrid", "hybrid"), ("on_site", "office"),
    ) if value in formats), "unknown")
    mode = (salary.get("mode") or {}).get("id")
    pay_unit = {"MONTH": "month", "HOUR": "hour", "SHIFT": "shift", "SERVICE": "service"}.get(mode)
    if not salary_range and salary:
        pay_unit = "month"
    return {
        "url": item["alternate_url"].split("?", 1)[0],
        "title": item["name"],
        "company": (item.get("employer") or {}).get("name"),
        "source": "HeadHunter",
        "checked": checked,
        "published": item.get("published_at"),
        "type": {"full": "employment", "full_time": "employment", "part": "part_time",
                 "part_time": "part_time", "project": "contract_candidate",
                 "side_job": "contract_candidate"}.get(kind, "unknown"),
        "work_format": work_format,
        "location": (item.get("area") or {}).get("name"),
        "availability": "listed",
        "source_excerpt": unescape(re.sub(r"<[^>]+>", "", " ".join(
            detail for detail in (snippet.get("requirement"), snippet.get("responsibility")) if detail
        ))),
        "pay_min": integer_salary(salary.get("from")),
        "pay_max": integer_salary(salary.get("to")),
        "currency": currency(salary.get("currency")),
        "tax": {True: "gross", False: "net"}.get(salary.get("gross")),
        "pay_unit": pay_unit,
    }


def hh_jobs(checked, token, contact, *, queries=None, pages=1):
    jobs = [(query, ()) for query in queries] if queries else [
        ("Java разработчик", ()), ("Kotlin backend", ()), ("Java разработчик", ("PART", "PROJECT")),
    ]
    seen = set()
    for query, forms in jobs:
        for page in range(pages):
            params = {"text": query, "area": 113, "per_page": 50, "period": 14,
                      "order_by": "publication_time", "page": page}
            if forms:
                params["employment_form"] = forms
            result = request_json("/vacancies", params=params, token=token, contact=contact)
            items = result.get("items")
            if not isinstance(items, list):
                raise HeadHunterError("Ответ HH не похож на результат поиска вакансий")
            for item in items:
                if not item.get("alternate_url") or not item.get("name"):
                    continue
                opportunity = hh_opportunity(item, checked)
                if opportunity["url"] not in seen:
                    seen.add(opportunity["url"])
                    yield opportunity
            if page + 1 >= (result.get("pages") or 0):
                break


def published_date(item):
    try:
        return datetime.fromisoformat(item.get("published") or "").date()
    except ValueError:
        return None
