"""Private loopback dashboard with persistent application status."""

import argparse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

import hunter
from hh_import import MAX_IMPORT_SIZE, VacancyImportError, read_vacancies, save_vacancies
from report import markup


class Dashboard(BaseHTTPRequestHandler):
    def respond(self, status, content=b"", content_type="text/plain; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        if content:
            self.wfile.write(content)

    def check_host(self):
        return self.headers.get("Host", "").split(":")[0] in {"localhost", "127.0.0.1"}

    def do_GET(self):
        if not self.check_host():
            return self.respond(403)
        if urlsplit(self.path).path != "/":
            return self.respond(404)
        summary_path = Path(hunter.DB).resolve().parent / "last-run.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
        with closing(hunter.db()) as connection:
            page = markup(connection, summary, editable=True)
        return self.respond(200, page.encode(), "text/html; charset=utf-8")

    def do_POST(self):
        if self.path not in {"/status", "/import/hh"}:
            return self.respond(404)
        if not self.check_host() or self.headers.get("Origin") != "http://" + self.headers.get("Host", ""):
            return self.respond(403)
        if self.path == "/import/hh":
            return self.import_hh()
        if self.headers.get_content_type() != "application/json":
            return self.respond(415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                return self.respond(413)
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict) or payload.get("status") not in hunter.STATUSES:
                return self.respond(400)
            url, desired = payload.get("url"), payload["status"]
            if not isinstance(url, str):
                return self.respond(400)
        except (ValueError, TypeError):
            return self.respond(400)
        try:
            with closing(hunter.db()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute("SELECT status FROM opportunity WHERE url=?", (url,)).fetchone()
                if row is None:
                    return self.respond(404)
                if row["status"] != desired:
                    connection.execute("UPDATE opportunity SET status=? WHERE url=?", (desired, url))
                    connection.execute(
                        "INSERT INTO application_event (url,status,note) VALUES (?,?,?)", (url, desired, "Job Hunter")
                    )
        except sqlite3.Error:
            return self.respond(503)
        return self.respond(204)

    def import_hh(self):
        content_type = self.headers.get_content_type()
        if content_type not in {"text/plain", "message/rfc822"}:
            return self.respond(415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_IMPORT_SIZE:
                return self.respond(413, "Размер файла или текста должен быть до 2 МБ.".encode())
            vacancies = read_vacancies(self.rfile.read(length), content_type)
        except VacancyImportError as error:
            return self.respond(422, str(error).encode())
        except (ValueError, LookupError, TypeError):
            return self.respond(400, "Не удалось прочитать письмо или текст.".encode())
        try:
            with closing(hunter.db()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                counts = save_vacancies(connection, vacancies, from_email=content_type == "message/rfc822")
        except sqlite3.Error:
            return self.respond(503, "База занята. Попробуйте ещё раз.".encode())
        return self.respond(200, json.dumps(counts).encode(), "application/json; charset=utf-8")

    def log_message(self, format, *args):
        return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18764)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Dashboard) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
