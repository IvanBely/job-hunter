"""Explainable matching and draft replies for an editable candidate profile."""

from datetime import datetime
import os
from pathlib import Path
import re
from urllib.parse import urlsplit


JVM = re.compile(r"\b(?:java|kotlin|jvm|spring boot|spring framework)\b", re.I)
ROLE = re.compile(r"backend|б[эе]кенд|разработ|developer|инженер|engineer|архитектор|architect|tech lead", re.I)
OTHER_ROLE = re.compile(
    r"\b(?:aqa|qaa|qa|sdet|android|ios|flutter|react native|java[ -]?card|frontend|tester|recruiter|intern|junior)\b"
    r"|тестиров|стаж[её]р|джуниор|мобильн|фронтенд|андроид", re.I
)
GIG_TASK = re.compile(
    r"\b(?:java|kotlin|spring boot|postgres(?:ql)?|docker|kubernetes|kafka|clickhouse|"
    r"n8n|api|devops|webhook|python|sql|mysql|backend|vps|telegram)\b"
    r"|(?:автоматизац|интеграци|телеграм|чат-бот|\bбот\b|б[эе]кенд|сервер|парс(?:инг|ер))",
    re.I,
)
OFF_STACK = re.compile(
    r"\b(?:node[. -]?js|nestjs|php|laravel|wordpress|shopify|bitrix|golang|flutter|react native|unreal|unity"
    r"|android|insales|tilda|anylogic)\b|битрикс|вордпресс|андроид|(?<![\w])1[сc](?![\w])",
    re.I,
)
WEBSITE_DELIVERABLE = re.compile(
    r"^(?:(?:разработ\w+|созда\w+|сдела\w+|собра\w+|нужен|нужно сделать)\s+)?"
    r"(?:сайт[а-я]*|интернет[- ]магазин[а-я]*|лендинг[а-я]*)\b", re.I,
)
PROJECT_LANGUAGE = re.compile(r"\b(?:java|kotlin|jvm|spring|python)\b", re.I)
TITLE_PURPOSE = re.compile(r"\s+(?:для|for)\s+", re.I)
EXCLUDED_TASK = re.compile(
    r"ферм\w* (?:плат|аккаунт)|прогрев аккаунтов|холодн\w* лид|аренд\w* аккаунт|накрутк|хакер"
    r"|легенд\w* для трудоустройств|в игре|\bчит\w*|вариант \d|\d+ задани|лабораторн|курсов\w* работ|диплом",
    re.I,
)
# Order boards whose listings are one-off tasks rather than job ads.
PROJECT_SOURCES = {"Connect", "FL.ru"}
JOB_LANGUAGE = re.compile(
    r"ваканси|\bищ(?:ем|ет|ут)\b|требован|обязанност|\b(?:hiring|job|requirements|position)\b"
    r"|кандидат|опыт работы|отклик|задача|заказ|разработать|контракт",
    re.I,
)
CURRENCY = r"(?:[₽$€]|руб(?:лей|ля|ль|\.)?|RUB|USD|EUR)"


def _money_amount(key):
    """The same amount syntax applies to both ends of a range."""
    return (
        rf"(?:(?P<{key}_prefix>{CURRENCY})\s*)?"
        rf"(?P<{key}>\d{{1,3}}(?:[ ,.\xa0\u202f]\d{{3}}(?!\d))+|\d{{1,9}})"
        rf"(?:[,.](?P<{key}_fraction>\d{{1,2}}))?"
        rf"(?:\s*(?P<{key}_unit>тыс|[kк])\b\.?)?"
        rf"(?:\s*(?P<{key}_currency>{CURRENCY}))?"
    )


MONEY = re.compile(
    r"(?<![\d.])(?P<direction>от|до|from|up to)?\s*" + _money_amount("a") +
    r"(?:\s*(?(direction)(?:[–—−-]|\bдо\b|\bto\b)|[–—−-])\s*" + _money_amount("b") + r")?", re.I,
)
PAY_LINE = re.compile(r"зарплат|вилк|бюджет|оплата|ставк|salary|payment|budget|gross|net|[₽$€]"
                      r"|\b(?:руб(?:лей|ля|ль)?|RUB|USD|EUR)\b", re.I)
STOP_POST = re.compile(r"^(?:[^\w\n]+\s*)?(?:акция\b|дайджест\b|опрос\b|резюме\b|ищу работу\b|скидк|вебинар)", re.I)
DIRECT_URL = re.compile(r"https?://[^\s<>\])]+")

BASE_SCORE = 44
SKILL_POINTS = 4
MAX_COUNTED_SKILLS = 6
SENIOR_BONUS = 12
MIDDLE_BONUS = 6
PROJECT_OR_PART_TIME_BONUS = 8
REMOTE_BONUS = 8
OFFICE_PENALTY = -5
MONTHLY_TARGET_BONUS = 7
LOW_MONTHLY_PENALTY = -4
LOW_PROJECT_PENALTY = -9
FRESHNESS_DAYS = 14
STALE_PENALTY = -9
PRIORITY_A_MIN = 76
PRIORITY_B_MIN = 57


def profile_path(database):
    """Resolve the same profile for collection and local score explanations."""
    configured = os.environ.get("JOB_HUNTER_PROFILE")
    if configured:
        return Path(configured)
    if database:
        personal = Path(database).resolve().parent / "profile.json"
        if personal.is_file():
            return personal
    return Path(__file__).resolve().with_name("profile.example.json")


def salary_evidence(text, one_off=False):
    def quality(line):
        explicit_range = bool(re.search(r"\d\s*(?:[kк]|тыс\.?)?\s*(?:" + CURRENCY +
                                        r")?\s*(?:[–—−-]|\bдо\b|\bto\b)\s*\d", line, re.I))
        period = bool(re.search(r"в месяц|в час|/\s*(?:час|мес)|monthly|hourly", line, re.I))
        return 2 * explicit_range + period
    for line in sorted(text.splitlines(), key=quality, reverse=True):
        if not PAY_LINE.search(line):
            continue
        for match in MONEY.finditer(line[:280]):
            data = match.groupdict()
            codes = set()
            for name in ("a_prefix", "a_currency", "b_prefix", "b_currency"):
                if code := data[name]:
                    code = {"₽": "RUB", "$": "USD", "€": "EUR"}.get(code, code.upper())
                    codes.add("RUB" if code.startswith("РУБ") else code)
            if len(codes) > 1 or not (data["a_unit"] or data["b_unit"] or codes):
                continue
            def amount(key, suffix):
                raw = re.sub(r"\D", "", data[key])
                fractional = data[key + "_fraction"] or "0"
                factor = 1000 if suffix and len(raw) <= 3 else 1
                return int(raw) * factor + int(fractional) * factor // (10 ** len(fractional))
            unit = data["a_unit"] or data["b_unit"]
            low = amount("a", unit)
            high = amount("b", unit) if data["b"] else None
            if high is not None and high < low:
                continue
            hourly = bool(re.search(r"в час|за час|/\s*час|hourly|per hour", line, re.I))
            monthly = bool(re.search(r"в месяц|за месяц|/\s*мес|per month|monthly", line, re.I))
            if low < 100 and not (hourly or high):
                continue
            direction = (data["direction"] or "").lower()
            if high is None and direction in ("до", "up to"):
                low, high = None, low
            elif high is None and not direction:
                high = low
            return {
                "pay_min": low, "pay_max": high, "currency": next(iter(codes), None),
                "pay_unit": "hour" if hourly else "month" if monthly else "project" if one_off else None,
                "tax": "net" if re.search(r"на руки|\bnet\b|после налог", line, re.I)
                    else "gross" if re.search(r"до (?:вычет|налог)|\bgross\b", line, re.I) else None,
            }
    return {}


def direct_vacancy_url(text):
    for link in DIRECT_URL.findall(text):
        try:
            parsed = urlsplit(link.rstrip(".,;:"))
            host = (parsed.hostname or "").lower()
        except ValueError:
            continue
        if host in {"hh.ru", "www.hh.ru", "career.habr.com", "getmatch.ru", "geekjob.ru", "ozon.tech"} and re.fullmatch(
            r"/(?:vacancy|vacancies)/[a-zA-Z0-9/-]+/?", parsed.path
        ):
            target = "hh.ru" if host == "www.hh.ru" else host
            return f"https://{target}{parsed.path.rstrip('/')}"
    return None


def telegram_job(row, checked):
    body = row["body"]
    lines = [line.strip() for line in body.splitlines() if line.strip() and not line.strip().startswith("#")]
    if not lines or STOP_POST.search(lines[0]) or not JOB_LANGUAGE.search(body):
        return None
    title = next((line for line in lines[:8] if JVM.search(line) and ROLE.search(line)), None)
    if not title or OTHER_ROLE.search(TITLE_PURPOSE.split(title, maxsplit=1)[0]):
        return None
    # Channel headers such as "📑 Вакансия …" are decoration, not part of the role.
    title = re.sub(r"^\W*(?:ваканси[яи]|vacancy)\b\W*", "", title, flags=re.I) or title
    intro = "\n".join(lines[:12])
    employer = re.search(r"^(?:компания|company)\s*[:—-]\s*([^\n]+)", intro, re.I | re.M)
    if not employer:
        employer = re.match(r"^\W*([\w][\w& .«»/-]{1,60}?)\s+ищ(?:ет|ут)\b", title, re.I)
    company = employer.group(1).strip(" .") if employer else None
    if company is None:
        i = next(n for n, line in enumerate(lines) if title in line)
        if i == 1 and len(lines[0]) <= 60 and not re.search(r"ваканси|формат|грейд|занятость|контракт", lines[0], re.I):
            company = lines[0].strip(" .")
    if re.search(r"part[ -]?time|частичн\w* занят|подработ|неполн\w* рабоч", body, re.I):
        kind = "part_time"
    elif re.search(r"разов\w* (?:заказ|задач)|фиксирован\w* бюджет", body, re.I):
        kind = "one_off"
    elif re.search(r"\bконтракт\b|аутстафф|outstaff|\bпочасов", intro, re.I):
        kind = "contract_candidate"
    elif re.search(r"full[ -]?time|полн\w* занят|трудовой договор|тк рф", body, re.I):
        kind = "employment"
    else:
        kind = "unknown"
    work_format = (
        "remote" if re.search(r"удал[её]н|\bremote\b|#удал", body, re.I)
        else "hybrid" if re.search(r"гибрид|\bhybrid\b", intro, re.I)
        else "office" if re.search(r"\bофис\b|office", intro, re.I) else "unknown"
    )
    location = next((line.split(":", 1)[-1].strip()[:100] for line in lines[:13]
                     if re.match(r"локация|location\b|география|регион", line, re.I)), None)
    return {
        "url": direct_vacancy_url(body) or row["url"],
        "source_url": row["url"], "title": title[:170], "company": company,
        "source": "@" + row["username"], "checked": checked, "published": row["published_at"],
        "type": kind, "work_format": work_format, "availability": "telegram_post_unverified",
        "location": location, "source_excerpt": body[:6000], **salary_evidence(body, kind == "one_off"),
    }


def relevance(item):
    title = item["title"]
    evidence = " ".join((title, " ".join(item.get("skills") or []), item.get("source_excerpt") or ""))
    # "Java backend для Flutter-приложения" names the client after the role.
    subject = TITLE_PURPOSE.split(title, maxsplit=1)[0]
    if OTHER_ROLE.search(subject):
        return False
    if item.get("type") == "one_off" and item.get("source") in PROJECT_SOURCES:
        if not GIG_TASK.search(evidence) or EXCLUDED_TASK.search(evidence):
            return False
        # A shop site or a Node.js order mentioning APIs/SQL is not enough on its
        # own. Keep integrations and migrations that also name a supported language.
        if WEBSITE_DELIVERABLE.search(subject) or OFF_STACK.search(evidence):
            return bool(PROJECT_LANGUAGE.search(evidence))
        return True
    if OFF_STACK.search(subject) and not JVM.search(subject):
        return False
    return bool(JVM.search(subject) or (ROLE.search(subject) and JVM.search(evidence)))


def is_unmatched_auto_record(item):
    """Identify old collector results that current rules would skip at ingestion."""
    source = item.get("source") or ""
    automatic = source.startswith("@") or source in {"Хабр Карьера", "HeadHunter", *PROJECT_SOURCES}
    return bool(automatic and item.get("availability") in {"listed", "telegram_post_unverified"}
                and item.get("origins") and isinstance(item.get("score"), int) and not relevance(item))


def draft_and_score(item, profile, checked):
    title = item["title"]
    evidence = " ".join((title, " ".join(item.get("skills") or []), item.get("source_excerpt") or ""))
    matching = [skill for skill in profile["skills"] if re.search(
        r"(?<!\w)" + re.escape(skill) + r"(?!\w)", evidence, re.I
    )]
    score_breakdown = []

    def add(label, points):
        score_breakdown.append({"label": label, "points": points})

    add("Базовый балл", BASE_SCORE)
    counted_skills = min(len(matching), MAX_COUNTED_SKILLS)
    add(f"Совпадения по стеку ({counted_skills} × {SKILL_POINTS})", SKILL_POINTS * counted_skills)
    grade = " ".join((item.get("grade") or "", title))
    if re.search(r"\bsenior\b|senior\+|ведущ|\btech lead\b", grade, re.I):
        add("Уровень Senior или Tech Lead", SENIOR_BONUS)
    elif re.search(r"\bmiddle\b|мидл", grade, re.I):
        add("Уровень Middle", MIDDLE_BONUS)
    kind = item.get("type") or "unknown"
    if kind in {"part_time", "one_off"}:
        add("Частичная занятость или разовый проект", PROJECT_OR_PART_TIME_BONUS)
    if item.get("work_format") == "remote":
        add("Удалённый формат", REMOTE_BONUS)
    elif item.get("work_format") == "office":
        add("Работа в офисе", OFFICE_PENALTY)
    pay = max(item.get("pay_min") or 0, item.get("pay_max") or 0)
    if item.get("currency") == "RUB" and item.get("pay_unit") == "month" and pay:
        if pay >= profile["reference_monthly_rub"]:
            add("Месячная оплата достигает ориентира профиля", MONTHLY_TARGET_BONUS)
        else:
            add("Месячная оплата ниже ориентира профиля", LOW_MONTHLY_PENALTY)
    if (kind == "one_off" and item.get("currency") == "RUB" and item.get("pay_unit") == "project"
            and pay and pay < profile["reference_project_rub"]):
        add("Бюджет проекта ниже ориентира профиля", LOW_PROJECT_PENALTY)
    published = item.get("published")
    if published:
        try:
            if (datetime.fromisoformat(checked).date() - datetime.fromisoformat(published).date()).days > FRESHNESS_DAYS:
                add(f"Объявлению больше {FRESHNESS_DAYS} дней", STALE_PENALTY)
        except ValueError:
            pass
    raw_score = sum(part["points"] for part in score_breakdown)
    score = min(100, max(0, raw_score))
    if score != raw_score:
        add("Ограничение шкалы 0–100", score - raw_score)
    missing = []
    if kind == "unknown":
        missing.append("тип занятости")
    if not item.get("pay_min") and not item.get("pay_max"):
        missing.append("бюджет" if kind == "one_off" else "зарплатную вилку")
    if item.get("work_format") in (None, "unknown") and kind != "one_off":
        missing.append("формат работы")
    if item.get("work_format") == "remote" and not item.get("location") and kind != "one_off":
        missing.append("из каких стран возможна удалённая работа")
    if kind in {"part_time", "contract_candidate"}:
        missing.append("загрузку в часах в неделю")
    role_title = re.sub(r"^\W+", "", title)
    role_title = re.split(r"\s+(?:с зарплатой|до \d|от \d)", role_title, maxsplit=1, flags=re.I)[0].rstrip(" .")
    strengths = ", ".join(matching[:4])
    if kind == "one_off":
        fit = f"Из описания задачи вижу знакомые области: {strengths}. " if strengths else ""
        letter = (
            f"Здравствуйте! Меня заинтересовала задача «{role_title}». "
            f"{fit}Предлагаю сначала согласовать требования и критерии приёмки, затем оценить объём. "
            "Подскажите, что уже реализовано и к какому сроку нужен результат?"
        )
    else:
        fit = f"По стеку совпадают {strengths}. " if strengths else "Работаю с Java backend. "
        questions = ", ".join(missing[:2])
        closing = f"Подскажите, пожалуйста, {questions}." if questions else "Буду рад обсудить проект и задачи команды."
        letter = (
            f"Здравствуйте! Заинтересовало ваше предложение «{role_title}». "
            f"{fit}Могу рассказать о разработке серверных сервисов и интеграций. {closing}"
        )
    item.update(
        score=score,
        score_breakdown=score_breakdown,
        priority="A" if score >= PRIORITY_A_MIN else "B" if score >= PRIORITY_B_MIN else "C",
        analysis=("Совпадения по стеку: " + ", ".join(matching) + ".") if matching
                 else "Подходящее направление. Нужно сверить конкретные требования.",
        next_action=("Уточнить " + ", ".join(missing) + ".") if missing
                    else "Сверить детали объявления и отправить отклик.",
        matches=matching,
        letter=letter,
    )
    return item
