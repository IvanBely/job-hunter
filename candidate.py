"""Read one search profile. Patterns are literal phrases with optional word-prefix stars."""

from functools import lru_cache
import json
import os
from pathlib import Path
import re


EXAMPLE = Path(__file__).resolve().with_name("profile.example.json")


def profile_path(database):
    if configured := os.environ.get("JOB_HUNTER_PROFILE"):
        return Path(configured)
    if database:
        personal = Path(database).resolve().parent / "profile.json"
        if personal.is_file():
            return personal
    return EXAMPLE


def read_profile(path):
    profile = json.loads(Path(path).read_text(encoding="utf-8"))

    def text(value):
        return isinstance(value, str) and bool(value.strip())

    def phrases(value):
        return isinstance(value, list) and all(text(v) and valid_phrase(v) for v in value)

    if not isinstance(profile, dict) or not text(profile.get("profession")) or not phrases(profile.get("skills")):
        raise ValueError("Проверьте поля profession и skills в профиле")
    for key in ("reference_monthly_rub", "reference_project_rub"):
        if type(profile.get(key)) is not int or profile[key] < 0:
            raise ValueError(f"Ожидается сумма в рублях в поле {key}")
    search = profile.get("search")
    if not isinstance(search, dict):
        raise ValueError("Добавьте блок search из примера профиля")
    for key in ("roles", "exclude_roles", "projects", "exclude_projects", "priority_terms",
                "hh_queries", "habr_queries"):
        if not phrases(search.get(key)):
            raise ValueError(f"Ожидается список выражений в search.{key}")
    category = search.get("fl_category")
    if category is not None and (type(category) is not int or category < 1):
        raise ValueError("Для search.fl_category нужен номер раздела или null")
    tg = search.get("telegram")
    if not isinstance(tg, dict) or not text(tg.get("folder")) or not phrases(tg.get("channels")):
        raise ValueError("Нужны search.telegram.folder и search.telegram.channels")
    names = tg["channels"]
    if (len({name.lower() for name in names}) != len(names)
            or any(not re.fullmatch(r"[a-zA-Z0-9_]{5,32}", name) for name in names)):
        raise ValueError("Проверьте имена каналов Telegram и дубли")
    reply = profile.get("reply", {})
    if not isinstance(reply, dict) or not all(text(reply.get(k)) for k in ("job", "project")):
        raise ValueError("Добавьте вопросы для reply.job и reply.project")
    rules = reply.get("by_title", [])
    if not isinstance(rules, list) or not all(
        isinstance(r, dict) and phrases(r.get("terms")) and text(r.get("question")) for r in rules
    ):
        raise ValueError("Проверьте условия reply.by_title")
    return profile


@lru_cache(maxsize=1)
def example_profile():
    return read_profile(EXAMPLE)


def normalize(text):
    return re.sub(r"[\s.‐‑–—-]+", " ", text.lower().replace("ё", "е")).strip()


def valid_phrase(phrase):
    words = normalize(phrase).split()
    return bool(words) and all(word != "*" and "*" not in word[:-1] for word in words)


@lru_cache(maxsize=128)
def _terms(phrases):
    patterns = []
    for phrase in phrases:
        if not valid_phrase(phrase):
            continue
        parts = [re.escape(word.removesuffix("*")) + (r"\w*" if word.endswith("*") else "")
                 for word in normalize(phrase).split()]
        if parts:
            patterns.append(" ".join(parts))
    return re.compile(r"(?<!\w)(?:" + "|".join(patterns) + r")(?!\w)") if patterns else None


def contains(text, phrases):
    pattern = _terms(tuple(phrases))
    return bool(pattern and pattern.search(normalize(text)))
