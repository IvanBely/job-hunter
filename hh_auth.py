"""Use the HeadHunter application token without exposing it in logs or arguments."""

import argparse
from getpass import getpass
import json
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


HH = "https://api.hh.ru"
MISSING = "Нужен токен одобренного приложения HH"


class HeadHunterError(ValueError):
    """A fixed diagnostic safe to save in the search journal."""


class SameEndpoint(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json(endpoint, *, params=None, token=None, fields=None, contact=""):
    agent = f"JobHunter/0.3 ({contact})" if contact else "JobHunter/0.3"
    headers = {"Accept": "application/json", "User-Agent": agent, "HH-User-Agent": agent}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if fields is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    query = "?" + urlencode(params, doseq=True) if params else ""
    data = urlencode(fields).encode("ascii") if fields is not None else None
    try:
        with build_opener(SameEndpoint()).open(Request(HH + endpoint + query, data, headers), timeout=20) as response:
            result = json.load(response)
    except HTTPError as error:
        with error:
            try:
                body = json.loads(error.read(65536))
                auth_error = body.get("error")
            except (ValueError, AttributeError):
                auth_error = None
        if endpoint == "/token" and (auth_error in ("invalid_client", "unauthorized_client") or error.code in (401, 403)):
            detail = "HH не принял ключи приложения или заявка ещё не одобрена"
        elif error.code == 401:
            detail = "HH отклонил токен приложения"
        elif error.code == 403:
            detail = "Токен HH не даёт доступ к поиску вакансий (HTTP 403)"
        elif error.code == 429:
            detail = "Достигнут лимит запросов HH (HTTP 429)"
        else:
            detail = f"HeadHunter вернул HTTP {error.code}"
        raise HeadHunterError(detail) from None
    except OSError:
        raise HeadHunterError("HeadHunter недоступен по сети") from None
    except (TypeError, ValueError):
        raise HeadHunterError("HeadHunter вернул неожиданный ответ") from None
    if not isinstance(result, dict):
        raise HeadHunterError("HeadHunter вернул неожиданный ответ")
    return result


def local_path(state):
    return Path(state) / "credentials" / "headhunter.json"


def verify_value(value, name):
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,2048}", value):
        raise HeadHunterError(f"Проверь значение {name}")
    return value


def validate_email(email):
    if not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", email):
        raise HeadHunterError("Укажи контактный email приложения HH")
    return email


def load_credentials(state):
    token_file = os.environ.get("HH_ACCESS_TOKEN_FILE")
    context = os.environ.get("CREDENTIALS_DIRECTORY")
    if not token_file and context and (Path(context) / "hh-token").is_file():
        token_file = Path(context) / "hh-token"
    contact = os.environ.get("HH_CONTACT_EMAIL", "")
    if token_file or os.environ.get("HH_ACCESS_TOKEN"):
        token = Path(token_file).read_text(encoding="utf-8").strip() if token_file else os.environ["HH_ACCESS_TOKEN"].strip()
        return verify_value(token, "access_token"), validate_email(contact) if contact else ""
    path = local_path(state)
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), encoding="utf-8") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise HeadHunterError("Файл токена HH должен принадлежать текущему пользователю и иметь права 600")
            prepared = json.load(file)
    except FileNotFoundError:
        return None
    except json.JSONDecodeError:
        raise HeadHunterError("Локальная конфигурация HH повреждена") from None
    if not isinstance(prepared, dict):
        raise HeadHunterError("Локальная конфигурация HH повреждена")
    return verify_value(prepared.get("access_token"), "access_token"), validate_email(prepared.get("contact_email", ""))


def check_search(token, contact):
    result = request_json("/vacancies", params={"text": "Java", "area": 113, "per_page": 1},
                          token=token, contact=contact)
    if not isinstance(result.get("items"), list) or not isinstance(result.get("found"), int):
        raise HeadHunterError("Ответ HH не похож на результат поиска вакансий")
    return result["found"]


def save_credentials(path, token, contact):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump({"access_token": token, "contact_email": contact}, file)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def configure(state):
    if not sys.stdin.isatty():
        raise HeadHunterError("Для скрытого ввода открой настройку в Терминале")
    print("Подключение HeadHunter к Job Hunter")
    print("1. Использовать токен приложения из dev.hh.ru/admin")
    print("2. Выпустить токен по client_id и client_secret")
    method = input("Режим [1]: ").strip() or "1"
    if method not in ("1", "2"):
        raise HeadHunterError("Выбери 1 или 2")
    contact = validate_email(input("Контактный email приложения: ").strip())
    if method == "1":
        token = verify_value(getpass("Токен приложения (скрытый ввод): ").strip(), "access_token")
    else:
        print("HeadHunter отзывает прежний токен при выпуске нового. Если токен уже есть, выбери режим 1.")
        if input("Для выпуска введи ВЫПУСТИТЬ: ").strip() != "ВЫПУСТИТЬ":
            raise HeadHunterError("Выпуск токена отменён")
        client_id = verify_value(input("Client ID: ").strip(), "client_id")
        secret = verify_value(getpass("Client Secret (скрытый ввод): ").strip(), "client_secret")
        response = request_json("/token", fields={
            "grant_type": "client_credentials", "client_id": client_id, "client_secret": secret,
        }, contact=contact)
        token = verify_value(response.get("access_token"), "access_token")
    found = check_search(token, contact)
    save_credentials(local_path(state), token, contact)
    print(f"Доступ к поиску HH подтверждён. Найдено вакансий по пробному запросу Java: {found}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("configure", "check"))
    parser.add_argument("--state", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "configure":
            configure(args.state)
        else:
            credentials = load_credentials(args.state)
            if not credentials:
                raise HeadHunterError(MISSING)
            found = check_search(*credentials)
            print(f"Доступ к поиску HH подтверждён. Найдено вакансий по пробному запросу Java: {found}.")
    except (EOFError, KeyboardInterrupt):
        print("Настройка отменена.", file=sys.stderr)
        return 2
    except HeadHunterError as error:
        print(error, file=sys.stderr)
        return 2
    except OSError:
        print("Локальный файл авторизации HeadHunter недоступен.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
