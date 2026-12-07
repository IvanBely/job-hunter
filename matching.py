"""Explainable matching and draft replies for an editable candidate profile."""

from datetime import datetime
import re
from urllib.parse import urlsplit


JVM = re.compile(r"\b(?:java|kotlin|jvm|spring boot|spring framework)\b", re.I)
ROLE = re.compile(r"backend|б[эе]кенд|разработ|developer|инженер|engineer|архитектор|architect|tech lead", re.I)
OTHER_ROLE = re.compile(
    r"\b(?:qa|sdet|android|ios|react native|frontend|tester|recruiter|intern|junior)\b"
    r"|тестиров|стаж[её]р|джуниор|мобильн|фронтенд", re.I
)
GIG_TASK = re.compile(
    r"\b(?:java|kotlin|spring boot|postgres(?:ql)?|docker|kubernetes|kafka|clickhouse|"
    r"n8n|api|devops|webhook|python)\b|(?:автоматизац|интеграци|телеграм[- ]бот)",
    re.I,
)
OFF_STACK = re.compile(r"\b(?:php|laravel|wordpress|shopify|bitrix|golang|react native|unreal|unity)\b|битрикс", re.I)
JOB_LANGUAGE = re.compile(
    r"ваканси|\bищ(?:ем|ет|ут)\b|требован|обязанност|\b(?:hiring|job|requirements|position)\b"
    r"|кандидат|опыт работы|отклик|задача|заказ|разработать|контракт",
    re.I,
)
MONEY = re.compile(
    r"(?<![\d.])(?P<direction>от|до|from|up to)?\s*"
    r"(?P<a>\d{1,3}(?:[ \xa0\u202f]\d{3})+|\d{1,9})(?:[,.](?P<ad>\d{1,2}))?"
    r"\s*(?P<sa>тыс\.?|[kк])?\s*(?:[–—−-]\s*"
    r"(?P<b>\d{1,3}(?:[ \xa0\u202f]\d{3})+|\d{1,9})(?:[,.](?P<bd>\d{1,2}))?"
    r"\s*(?P<sb>тыс\.?|[kк])?)?\s*(?P<currency>₽|руб(?:\.|лей)?|RUB|USD|EUR|€|\$)?",
    re.I,
)
PAY_LINE = re.compile(r"зарплат|вилк|бюджет|оплата|ставк|salary|payment|gross|net|₽|\b(?:RUB|USD|EUR)\b", re.I)
STOP_POST = re.compile(r"^(?:[^\w\n]+\s*)?(?:акция\b|дайджест\b|опрос\b|резюме\b|ищу работу\b|скидк|вебинар)", re.I)
DIRECT_URL = re.compile(r"https?://[^\s<>\])]+")


def salary_evidence(text, one_off=False):
    def quality(line):
        explicit_range = bool(re.search(r"\d[ \xa0\u202f]*(?:[kк]|тыс\.?)?\s*[–—−-]\s*\d", line, re.I))
        period = bool(re.search(r"в месяц|в час|/\s*(?:час|мес)|monthly|hourly", line, re.I))
        return 2 * explicit_range + period
    for line in sorted(text.splitlines(), key=quality, reverse=True):
        if not PAY_LINE.search(line):
            continue
        line = re.sub(r"(?<=\d)\s+(?=[kк]\b)", "", line)
        line = re.sub(r"([$€])\s*(\d[\d., \xa0\u202f]*(?:[kк])?)", r"\2 \1", line)
        for match in MONEY.finditer(line[:280]):
            data = match.groupdict()
            if not (data["sa"] or data["sb"] or data["currency"]):
                continue
            code = data["currency"] or ""
            code = {"₽": "RUB", "$": "USD", "€": "EUR"}.get(code, code.upper())
            if code.startswith("РУБ"):
                code = "RUB"
            def amount(key, suffix):
                raw = re.sub(r"\s+", "", data[key])
                fractional = data[key + "d"]
                factor = 1000 if suffix and len(raw) <= 3 else 1
                return int(float(f"{raw}.{fractional or 0}") * factor)
            low = amount("a", data["sa"] or data["sb"])
            high = amount("b", data["sb"]) if data["b"] else None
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
                "pay_min": low, "pay_max": high, "currency": code or None,
                "pay_unit": "hour" if hourly else "month" if monthly else "project" if one_off else None,
                "tax": "net" if re.search(r"на руки|\bnet\b|после налог", line, re.I)
                    else "gross" if re.search(r"до (?:вычет|налог)|\bgross\b", line, re.I) else None,
            }
    return {}


def direct_vacancy_url(text):
    for link in DIRECT_URL.findall(text):
        parsed = urlsplit(link.rstrip(".,;:"))
        host = (parsed.hostname or "").lower()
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
    if not title or OTHER_ROLE.search(title):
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
    if item["type"] == "one_off" and item["source"] == "Connect":
        return bool(GIG_TASK.search(evidence) and not OFF_STACK.search(title)
                    and not re.search(r"ферм\w* (?:плат|аккаунт)|прогрев аккаунтов|холодн\w* лид", evidence, re.I))
    return bool(not OTHER_ROLE.search(title) and (JVM.search(title) or (ROLE.search(title) and JVM.search(evidence))))


def draft_and_score(item, profile, checked):
    title = item["title"]
    evidence = " ".join((title, " ".join(item.get("skills") or []), item.get("source_excerpt") or ""))
    matching = [skill for skill in profile["skills"] if re.search(
        r"(?<!\w)" + re.escape(skill) + r"(?!\w)", evidence, re.I
    )]
    score_breakdown = []

    def add(label, points):
        score_breakdown.append({"label": label, "points": points})

    add("Базовый балл", 44)
    counted_skills = min(len(matching), 6)
    add(f"Совпадения по стеку ({counted_skills} × 4)", 4 * counted_skills)
    grade = " ".join((item.get("grade") or "", title))
    if re.search(r"\bsenior\b|senior\+|ведущ|\btech lead\b", grade, re.I):
        add("Уровень Senior или Tech Lead", 12)
    elif re.search(r"\bmiddle\b|мидл", grade, re.I):
        add("Уровень Middle", 6)
    kind = item.get("type") or "unknown"
    if kind in {"part_time", "one_off"}:
        add("Частичная занятость или разовый проект", 8)
    if item.get("work_format") == "remote":
        add("Удалённый формат", 8)
    elif item.get("work_format") == "office":
        add("Работа в офисе", -5)
    pay = max(item.get("pay_min") or 0, item.get("pay_max") or 0)
    if item.get("currency") == "RUB" and item.get("pay_unit") == "month" and pay:
        if pay >= profile["reference_monthly_rub"]:
            add("Месячная оплата достигает ориентира профиля", 7)
        else:
            add("Месячная оплата ниже ориентира профиля", -4)
    if kind == "one_off" and item.get("pay_unit") == "project" and pay and pay < profile["reference_project_rub"]:
        add("Бюджет проекта ниже ориентира профиля", -9)
    published = item.get("published")
    if published:
        try:
            if (datetime.fromisoformat(checked).date() - datetime.fromisoformat(published).date()).days > 14:
                add("Объявлению больше 14 дней", -9)
        except ValueError:
            pass
    raw_score = sum(part["points"] for part in score_breakdown)
    score = min(99, max(0, raw_score))
    if score != raw_score:
        add("Ограничение шкалы 0–99", score - raw_score)
    missing = []
    if kind in {"unknown", "employment_or_contract"}:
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
        priority="A" if score >= 76 else "B" if score >= 57 else "C",
        analysis=("Совпадения по стеку: " + ", ".join(matching) + ".") if matching
                 else "Подходящее направление. Нужно сверить конкретные требования.",
        next_action=("Уточнить " + ", ".join(missing) + ".") if missing
                    else "Сверить детали объявления и отправить отклик.",
        matches=matching,
        letter=letter,
    )
    return item
