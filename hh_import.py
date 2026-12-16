"""Import vacancy links from HeadHunter's email notifications or pasted text."""

from datetime import datetime
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
import json
import re
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import hunter


MAX_IMPORT_SIZE = 2 * 1024 * 1024
MAX_VACANCIES = 300
URL = re.compile(r'https?://[^\s<>"\']+|\b(?:[a-z0-9-]+\.)?hh\.ru/vacancy/\d+', re.I)
VACANCY_PATH = re.compile(r"/vacancy/(\d{1,20})/?")
GENERIC_LABELS = {"открыть", "посмотреть", "смотреть", "подробнее", "откликнуться", "вакансия",
                  "смотреть вакансию", "перейти к вакансии", "открыть вакансию", "посмотреть вакансию"}


class VacancyImportError(ValueError):
    """A validation message suitable for displaying on the local panel."""


def canonical_url(value, *, check_wrapper=True):
    try:
        value = value.strip().rstrip(".,!;:)]}»")
        if value.startswith("//"):
            value = "https:" + value
        parsed = urlsplit(value if "://" in value else "https://" + value)
        host = parsed.hostname or ""
        if (parsed.scheme not in ("http", "https") or parsed.username or parsed.password
                or not (host == "hh.ru" or host.endswith(".hh.ru"))):
            return None
        match = VACANCY_PATH.fullmatch(parsed.path)
        if match:
            return f"https://hh.ru/vacancy/{match[1]}"
        if check_wrapper:
            parameters = parse_qs(parsed.query, max_num_fields=50)
            for key in ("url", "target", "redirect", "href", "link"):
                for destination in parameters.get(key, ()):
                    if (url := canonical_url(destination, check_wrapper=False)):
                        return url
    except ValueError:
        return None
    return None


def title_from_label(label):
    label = " ".join(label.split())
    if (len(label) < 3 or len(label) > 160 or URL.search(label)
            or label.lower().strip(" .!→»›") in GENERIC_LABELS):
        return None
    return label


class VacancyLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.vacancies = {}
        self.url = None
        self.label = []

    def handle_starttag(self, tag, attributes):
        if tag == "a":
            href = dict(attributes).get("href") or ""
            self.url = canonical_url(href)
            self.label = []

    def handle_data(self, data):
        if self.url:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.url:
            title = title_from_label(" ".join(self.label))
            if self.url not in self.vacancies or title:
                self.vacancies[self.url] = title or self.vacancies.get(self.url)
            self.url = None


def plain_links(document):
    vacancies = {}
    for line in document.splitlines():
        matches = list(URL.finditer(line))
        for match in matches:
            url = canonical_url(match[0])
            if url:
                title = title_from_label(line[:match.start()].strip(" –—-:|\t")) if len(matches) == 1 else None
                if url not in vacancies or title:
                    vacancies[url] = title or vacancies.get(url)
    return vacancies


def read_vacancies(content, content_type):
    if content_type == "message/rfc822":
        message = BytesParser(policy=policy.default).parsebytes(content)
        vacancies = {}
        if (plain := message.get_body(preferencelist=("plain",))) is not None:
            vacancies = plain_links(plain.get_content(errors="replace"))
        if (html := message.get_body(preferencelist=("html",))) is not None:
            parser = VacancyLinks()
            parser.feed(html.get_content(errors="replace"))
            parser.close()
            for url, title in parser.vacancies.items():
                if url not in vacancies or title:
                    vacancies[url] = title or vacancies.get(url)
    else:
        vacancies = plain_links(content.decode("utf-8-sig", errors="replace"))
    if not vacancies:
        raise VacancyImportError("В письме или тексте не нашлось ссылок на вакансии hh.ru.")
    if len(vacancies) > MAX_VACANCIES:
        raise VacancyImportError("За один раз можно импортировать до 300 вакансий.")
    return vacancies


def save_vacancies(connection, vacancies, from_email):
    existing = {}
    for row in connection.execute("SELECT url, payload FROM opportunity"):
        item = json.loads(row["payload"])
        existing[row["url"]] = item
        for origin in item.get("origins", ()):
            existing.setdefault(origin["url"], item)
    checked = datetime.now(ZoneInfo("Europe/Moscow")).date().isoformat()
    counts = {"new": 0, "updated": 0, "existing": 0}
    for url, title in vacancies.items():
        fallback = f"Вакансия HeadHunter №{url.rsplit('/', 1)[1]}"
        previous = existing.get(url)
        if previous is not None:
            if (title and previous.get("availability") == "hh_import_unverified"
                    and previous.get("title") == fallback):
                hunter.upsert(connection, previous | {"title": title})
                counts["updated"] += 1
            else:
                counts["existing"] += 1
            continue
        hunter.upsert(connection, {
            "url": url, "title": title or fallback,
            "source": "Автопоиск HeadHunter" if from_email else "HeadHunter",
            "checked": checked, "type": "unknown", "priority": "B",
            "availability": "hh_import_unverified",
            "next_action": "Открыть вакансию и сверить актуальность, условия и задачи.",
        })
        counts["new"] += 1
    return counts
