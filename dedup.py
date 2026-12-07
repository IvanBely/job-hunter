"""Recognize reposts while preserving source links and tracked opportunities."""

from collections import defaultdict
from datetime import date
import hashlib
import re

import hunter
from job_sources import published_date


REPOST_WINDOW_DAYS = 5
GENERIC_EMPLOYERS = {"компания", "группа", "холдинг", "партнер", "команда", "стартап", "студия",
                     "group", "company", "holding", "partner", "technologies", "solutions"}


def words(text):
    return " ".join(re.findall(r"\w+", (text or "").lower().replace("ё", "е")))


def fingerprint(item):
    if not item["source"].startswith("@"):
        return None
    content = re.sub(r"https?://\S+|@[a-zA-Z0-9_]+|#[\w-]+", " ", item.get("source_excerpt") or "")
    tokens = words(content).split()
    if len(tokens) < 35:
        return None
    return hashlib.sha256(" ".join(tokens[:140]).encode()).hexdigest()


def employer(item):
    # Some catalogs append the company division after its name.
    name = words(re.split(r"[.,]", item.get("company") or "", maxsplit=1)[0])
    if not name:
        # Some short marketplace titles end with “в Opla”, with no separate company field.
        # The employer line must corroborate it: “в Москве” is not an employer.
        suffix = re.search(r"\s+(?:в|at)\s+([^\n]{2,60})$", item["title"], re.I)
        if suffix:
            candidate = words(suffix[1])
            evidence = words(item.get("source_excerpt"))
            if re.search(rf"(?:^| )(?:компания|company) {re.escape(candidate)}(?: |$)", evidence):
                name = candidate
    return name if len(name) >= 3 and name not in GENERIC_EMPLOYERS else None


def role(item):
    text = re.sub(r"^\W*(?:ваканси[яи]|vacancy)\b", "", item["title"], flags=re.I)
    text = re.sub(r"^.*?\bищ(?:ет|ут)\s+", "", text, flags=re.I)
    text = re.split(r"\s+(?:с зарплатой|до \d|от \d)", text, maxsplit=1, flags=re.I)[0]
    title = words(text)
    name = employer(item)
    if name:
        for separator in (" в ", " at "):
            title = title.removesuffix(separator + name)
    return title if len(title.split()) > 1 else None


def names_employer(item, name):
    """Require an employer announcement, rather than a mention of a client or vendor."""
    text = item.get("source_excerpt") or ""
    names = [name]
    # A regional label may be absent from the hiring headline (e.g. "Syberry CIS").
    parts = name.split()
    if len(parts) == 2 and parts[1] in {"cis", "снг"} and parts[0] not in GENERIC_EMPLOYERS:
        names.append(parts[0])
    for line in text.splitlines():
        content = words(line)
        for candidate in names:
            if content == candidate or content.startswith((f"{candidate} ищет ", f"{candidate} ищут ")):
                return True
        heading = words(re.split(r"[,;(]", line, maxsplit=1)[0])
        if heading in (f"компания {name}", f"company {name}"):
            return True
    return False


def same_post(first, second):
    if first["source"] == second["source"]:
        return False
    if not (first["source"].startswith("@") or second["source"].startswith("@")):
        return False
    first_role = role(first)
    if not first_role or first_role != role(second):
        return False
    first_name, second_name = employer(first), employer(second)
    if first_name and second_name:
        if first_name != second_name:
            return False
    elif first_name:
        if not names_employer(second, first_name):
            return False
    elif second_name:
        if not names_employer(first, second_name):
            return False
    else:
        return False
    first_date, second_date = published_date(first), published_date(second)
    if first_date and second_date:
        return abs((first_date - second_date).days) <= REPOST_WINDOW_DAYS
    # Older Connect imports may lack publication time. Allow a recent dated post
    # only if both cards independently identify the employer and the role.
    dated, undated = (first_date, second) if first_date else (second_date, first)
    if not dated or undated["source"] != "Connect" or not (first_name and second_name):
        return False
    try:
        checked = date.fromisoformat(undated.get("checked") or "")
    except ValueError:
        return False
    return 0 <= (checked - dated).days <= REPOST_WINDOW_DAYS


def merge(older, newer):
    old_direct = not older["source"].startswith("@")
    new_direct = not newer["source"].startswith("@")
    preferred = newer if new_direct or not old_direct else older
    fallback = older if preferred is newer else newer
    combined = fallback | {key: value for key, value in preferred.items() if value not in (None, "", [], "unknown")}
    if preferred.get("source_excerpt") and fallback.get("source_excerpt"):
        combined["source_excerpt"] = max(preferred["source_excerpt"], fallback["source_excerpt"], key=len)
    combined["checked"] = max(older.get("checked", ""), newer.get("checked", ""))
    evidence = {}
    for item in (older, newer):
        origins = item.get("origins") or [{"source": item["source"], "url": item.get("source_url", item["url"])}]
        for origin in origins:
            evidence[origin["url"]] = origin
    combined["origins"] = list(evidence.values())
    if newer.get("availability") == "listed" or older.get("availability") == "listed":
        combined["availability"] = "listed"
    return combined


def collapse_existing(connection, existing):
    tracked = {row[0] for row in connection.execute(
        "SELECT url FROM opportunity WHERE status <> 'new' UNION SELECT url FROM application_event")}
    groups = defaultdict(list)
    for url, item in existing.items():
        key = role(item)
        if key:
            groups[key].append(url)
    collapsed = 0
    for urls in groups.values():
        # Keep the application-event key first, otherwise prefer a direct source.
        urls.sort(key=lambda url: (url not in tracked, existing[url]["source"].startswith("@"),
                                   not employer(existing[url]), existing[url].get("published") or ""))
        for index, keep in enumerate(urls):
            if keep not in existing:
                continue
            for drop in urls[index + 1:]:
                if drop not in existing or drop in tracked or not same_post(existing[keep], existing[drop]):
                    continue
                merged = merge(existing[drop], existing[keep])
                merged["url"] = keep
                hunter.upsert(connection, merged)
                connection.execute("DELETE FROM opportunity WHERE url = ?", (drop,))
                existing[keep] = merged
                del existing[drop]
                collapsed += 1
    return collapsed


class RepostIndex:
    def __init__(self, existing):
        self.items = existing
        self.origins = {}
        self.content = {}
        self.roles = defaultdict(dict)
        for url, item in existing.items():
            self.record(url, item)

    def record(self, url, item):
        for origin in item.get("origins", []):
            self.origins[origin["url"]] = url
        if key := fingerprint(item):
            self.content[key] = url
        if key := role(item):
            self.roles[key][url] = None

    def find(self, item, source_url):
        for url in (item["url"], source_url):
            if url in self.items:
                return url
            if url in self.origins:
                return self.origins[url]
        candidate = self.content.get(fingerprint(item))
        if candidate:
            first, second = employer(item), employer(self.items[candidate])
            if not (first and second and first != second):
                return candidate
        for url in self.roles.get(role(item), ()):
            if same_post(item, self.items[url]):
                return url
        return item["url"]
