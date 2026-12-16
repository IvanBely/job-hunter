import json
from html.parser import HTMLParser
import sqlite3
import unittest

from demo.build import build_examples
from matching import draft_and_score
from report import explain_prior_score, markup, render_page


class Assets(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.contents = {}
        self.current = None
        self.themes = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "input" and dict(attrs).get("name") == "theme":
            self.themes.append((dict(attrs).get("type"), dict(attrs).get("value")))
        if tag in {"script", "style"}:
            self.current = dict(attrs).get("id") or tag
            self.contents[self.current] = self.contents.get(self.current, [])

    def handle_data(self, data):
        if self.current:
            self.contents[self.current].append(data)

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.current = None


class DashboardViewsTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE opportunity(url TEXT, payload TEXT, status TEXT);
            CREATE TABLE application_event(url TEXT);
        """)

    def test_one_interface_with_mode_specific_storage_and_controls(self):
        live = markup(self.db, {}, editable=True)
        snapshot = markup(self.db, {})
        demo = render_page(build_examples(), "demo")
        views = list(map(Assets, (live, snapshot, demo)))
        for view in views:
            self.assertEqual(view.contents["style"], views[0].contents["style"])
            self.assertEqual(view.contents["script"][-1], views[0].contents["script"][-1])
        self.assertIn('id="hh-import"', live)
        self.assertIn('id="reset"', demo)
        self.assertNotIn('id="reset"', live)
        for page in [snapshot, demo]:
            self.assertNotIn('id="hh-import"', page)
            self.assertNotIn('fetch(', page)
        self.assertEqual(json.loads(views[1].contents["fixtures"][0]), [])
        self.assertEqual(len(json.loads(views[2].contents["fixtures"][0])), 8)

    def test_theme_controls_are_available_in_all_three_views(self):
        for mode in ("demo", "live", "snapshot"):
            with self.subTest(mode=mode):
                page = render_page([], mode)
                self.assertEqual(Assets(page).themes, [("radio", theme) for theme in ("light", "dark", "retro")])
                self.assertIn('id="landscape"', page)
                self.assertIn('Оформление', page)

    def test_historical_explanation_requires_dates_and_recorded_results(self):
        profile = {"skills": ["CRM"], "reference_monthly_rub": 200000, "reference_project_rub": 10000}
        item = draft_and_score({"title": "CRM-маркетолог", "checked": "2026-12-07", "published": "2026-12-01"},
                               profile, "2026-12-07")
        factors = item.pop("score_breakdown")
        self.assertEqual(explain_prior_score(item, profile), factors)
        self.assertIsNone(explain_prior_score(item | {"score": 96}, profile))
        self.assertIsNone(explain_prior_score(item | {"matches": []}, profile))
        self.assertIsNone(explain_prior_score(item | {"published": None}, profile))
        self.assertIsNone(explain_prior_score(item | {"checked": "неизвестно"}, profile))
        self.assertNotIn("score_breakdown", item)

    def test_legacy_record_keeps_status_priority_and_safe_sources(self):
        url = "https://example.test/jobs/123"
        title = 'CRM <проект> & «рассылки»'
        item = {"title": title, "priority": "A", "type": "part_time",
                "origins": [{"url": "about:blank", "source": "Не ссылка"},
                            {"url": url + "?from=catalog&a=1", "source": "Каталог"}]}
        self.db.execute("INSERT INTO opportunity VALUES (?,?,?)", (url, json.dumps(item), "interview"))
        live = markup(self.db, {"sources": [{"source": "HeadHunter", "status": "disabled"}]}, editable=True)
        job, = json.loads(Assets(live).contents["fixtures"][0])
        self.assertEqual(job["title"], title)
        self.assertNotIn("<проект>", live)
        self.assertEqual((job["kind"], job["status"], job["priority"], job["score"]),
                         ("Проект", "interview", "A", None))
        self.assertEqual([link["url"] for link in job["origins"]], [url, url + "?from=catalog&a=1"])
        self.assertIn("Не подключён", live)
