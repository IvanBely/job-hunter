import json
import socket
import tempfile
import threading
import unittest
from contextlib import closing
from html.parser import HTMLParser
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import hunter
from desk import Dashboard


class DashboardPage(HTMLParser):
    """Read the JSON documents consumed by the browser."""

    def __init__(self, html):
        super().__init__()
        self.documents = {}
        self.current_id = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "script" and attributes.get("type") == "application/json":
            self.current_id = attributes.get("id")

    def handle_data(self, data):
        if self.current_id:
            self.documents[self.current_id] = json.loads(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.current_id = None


class DashboardHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Dashboard)
            cls.listening = True
        except PermissionError:
            # Restricted runners can still exchange real HTTP over a local socket pair.
            cls.server = ThreadingHTTPServer(("127.0.0.1", 18764), Dashboard, bind_and_activate=False)
            cls.listening = False
        cls.addClassCleanup(cls.server.server_close)
        if cls.listening:
            worker = threading.Thread(target=cls.server.serve_forever, daemon=True)
            worker.start()
            cls.addClassCleanup(worker.join)
            cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.object(hunter, "DB", Path(directory.name) / "hunter.sqlite3")
        database.start()
        self.addCleanup(database.stop)
        host, port = self.server.server_address
        self.origin = f"http://{host}:{port}"

    def request(self, method, path, body=None, headers=None):
        with closing(HTTPConnection(*self.server.server_address, timeout=5)) as client:
            if not self.listening:
                client.sock, peer = socket.socketpair()
                client.sock.settimeout(5)
            client.request(method, path, body=body, headers=headers or {})
            if not self.listening:
                # Queue the small fixture before the handler can reject headers and close the peer.
                self.server.process_request(peer, self.server.server_address)
            reply = client.getresponse()
            return reply.status, reply.read()

    def post(self, path, content_type, body):
        return self.request("POST", path, body.encode(), {"Origin": self.origin, "Content-Type": content_type})

    def page(self):
        status, content = self.request("GET", "/")
        self.assertEqual(status, 200)
        return DashboardPage(content.decode()).documents

    def test_import_update_and_reload(self):
        page = self.page()
        self.assertEqual(page["dashboard-config"]["mode"], "live")
        self.assertEqual(set(page["dashboard-config"]["statuses"]), set(hunter.STATUSES))
        self.assertEqual(page["fixtures"], [])

        url = "https://hh.ru/vacancy/1000000001"
        title = "Менеджер по маркетингу"
        listing = f"{title} — {url}?from=test"
        status, body = self.post("/import/hh", "text/plain", listing)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"new": 1, "updated": 0, "existing": 0})

        change = json.dumps({"url": url, "status": "review"})
        for _ in range(2):
            self.assertEqual(self.post("/status", "application/json", change), (204, b""))

        status, body = self.post("/import/hh", "text/plain", listing)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"new": 0, "updated": 0, "existing": 1})
        job, = self.page()["fixtures"]
        self.assertEqual((job["id"], job["title"], job["status"]), (url, title, "review"))
        with closing(hunter.db()) as connection:
            events = connection.execute("SELECT status FROM application_event WHERE url=?", (url,)).fetchall()
            self.assertEqual([row["status"] for row in events], ["review"])

    def test_rejected_requests_leave_the_database_empty(self):
        url = "https://hh.ru/vacancy/1000000002"
        missing_origin, _ = self.request("POST", "/import/hh", url.encode(), {"Content-Type": "text/plain"})
        self.assertEqual(missing_origin, 403)
        for path, content_type, body, expected in (
            ("/import/hh", "text/plain", "No vacancy link", 422),
            ("/import/hh", "application/json", "{}", 415),
            ("/status", "application/json", json.dumps({"url": url, "status": "typo"}), 400),
            ("/status", "application/json", json.dumps({"url": url, "status": "offer"}), 404),
        ):
            with self.subTest(path=path, expected=expected):
                status, _ = self.post(path, content_type, body)
                self.assertEqual(status, expected)
        self.assertEqual(self.page()["fixtures"], [])
