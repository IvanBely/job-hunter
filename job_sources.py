"""Source adapters for Habr Career RSS and the authenticated HeadHunter API."""

from datetime import datetime
from email.utils import parsedate_to_datetime
from html import unescape
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from hh_auth import HeadHunterError, request_json


HABR_FEED = "https://career.habr.com/vacancies/rss"
MAX_FEED_BYTES = 4_000_000


def habr_feed(request):
    with urlopen(request, timeout=16) as response:
        document = response.read(MAX_FEED_BYTES + 1)
    if len(document) > MAX_FEED_BYTES:
        raise ValueError("RSS Хабр Карьеры слишком большой")
    try:
        channel = ElementTree.fromstring(document).find("channel")
    except ElementTree.ParseError as error:
        raise ValueError("Некорректный XML в RSS Хабр Карьеры") from error
    if channel is None:
        raise ValueError("Хабр Карьера не вернула RSS")
    return channel


def habr_opportunity(entry, checked):
    link = urlsplit((entry.findtext("link") or "").strip())
    headline = (entry.findtext("title") or "").strip()
    if (link.scheme != "https" or link.netloc != "career.habr.com"
            or not re.fullmatch(r"/vacancies/\d+", link.path) or not headline):
        return None

    # Habr wraps the entire role (which can itself contain «quotes») in guillemets.
    header = re.fullmatch(r"Требуется\s+«(.+)»(?:\s*\((.*)\))?", headline, re.I)
    title = header[1] if header else headline
    suffix = (header[2] or "") if header else ""
    location = re.split(r"(?:^|,\s*)(?:от\s+|до\s+)?\d", suffix, maxsplit=1, flags=re.I)[0].strip()
    html = re.sub(r"<(?:br\s*/?|/p|/li|/div)>", "\n", entry.findtext("description") or "", flags=re.I)
    excerpt = unescape(re.sub(r"<[^>]*>", "", html)).strip()
    tags = re.findall(r"#([\w+.]+)", excerpt)
    skill_aliases = {"JavaSpringFramework": "Java Spring Framework", "SpringBoot": "Spring Boot",
                     "ApacheKafka": "Apache Kafka"}
    skills = [node.text.strip() for node in entry.findall("category") if node.text and node.text.strip()]
    grade = None
    for tag in tags:
        tag = tag.rstrip(".")
        if tag.lower() in {"junior", "middle", "senior", "lead"}:
            grade = tag
        elif tag:
            skills.append(skill_aliases.get(tag, tag))

    try:
        published = parsedate_to_datetime(entry.findtext("pubDate") or "").isoformat()
    except (TypeError, ValueError, OverflowError):
        published = None
    if re.search(r"неполный рабочий день|частичная занятость", excerpt, re.I):
        kind = "part_time"
    elif re.search(r"полный рабочий день|полная занятость", excerpt, re.I):
        kind = "employment"
    else:
        kind = "unknown"
    if re.search(r"можно удал[её]нно|удал[её]нная работа", excerpt, re.I):
        work_format = "remote"
    elif re.search(r"гибридный формат", excerpt, re.I):
        work_format = "hybrid"
    else:
        work_format = "unknown"
    return {
        "url": "https://career.habr.com" + link.path, "title": title,
        "company": (entry.findtext("author") or "").strip() or None,
        "source": "Хабр Карьера", "checked": checked, "published": published,
        "type": kind, "work_format": work_format, "availability": "listed",
        "grade": grade, "skills": list(dict.fromkeys(skills)), "location": location or None,
        "source_excerpt": excerpt[:6000], "pay_excerpt": f"{suffix}\n{excerpt[:6000]}".strip(),
    }


def habr_jobs(checked):
    seen = set()
    for query in ("Java", "Kotlin"):
        request = Request(
            HABR_FEED + "?" + urlencode({"q": query, "type": "all"}),
            headers={"Accept": "application/rss+xml, application/xml", "User-Agent": "JobHunter/1.0"},
        )
        for entry in habr_feed(request).findall("item"):
            item = habr_opportunity(entry, checked)
            if item and item["url"] not in seen:
                seen.add(item["url"])
                yield item


def integer_salary(value):
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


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
