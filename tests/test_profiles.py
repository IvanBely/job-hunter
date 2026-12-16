"""Two independent search profiles, no live accounts and no network."""

from contextlib import closing, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from candidate import EXAMPLE, contains, read_profile
from demo.build import build_examples
import hunter
from job_sources import hh_jobs
from matching import draft_and_score, relevance, telegram_job
import pipeline


ART = EXAMPLE.parent / "profiles" / "illustrator.json"


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self.art = read_profile(ART)
        self.marketing = read_profile(EXAMPLE)

    def test_profile_changes_jobs_projects_and_drafts(self):
        role = {"title": "Книжный иллюстратор", "type": "employment"}
        brief = {"title": "Нарисовать обложку", "type": "one_off"}
        for item in (role, brief):
            self.assertTrue(relevance(item, self.art))
            self.assertFalse(relevance(item, self.marketing))
        self.assertFalse(relevance({"title": "CRM-маркетолог"}, self.art))
        post = {"body": "Вакансия\nКнижный иллюстратор", "username": "creative",
                "published_at": "2026-12-17", "url": "https://example.org/1"}
        self.assertIsNone(telegram_job(post, "2026-12-17", self.marketing))
        self.assertEqual(telegram_job(post, "2026-12-17", self.art)["title"], role["title"])
        result = draft_and_score(brief.copy(), self.art, "2026-12-17")
        self.assertIn(self.art["reply"]["project"], result["letter"])
        self.assertNotIn("маркетинг", result["letter"].lower())

    def test_matching_is_literal_except_for_suffix_star(self):
        self.assertTrue(contains("SMM — менеджер", ["smm-менеджер"]))
        self.assertTrue(contains("Бюро ищет иллюстратора", ["иллюстратор*"]))
        self.assertFalse(contains("Арт-директор", ["арт.*"]))
        self.assertFalse(contains("картограф", ["арт"]))

    def test_all_demo_items_pass_the_same_rules_and_start_new(self):
        examples = build_examples()
        self.assertEqual(len({item["id"] for item in examples}), 8)
        self.assertEqual(sum(item["kind"] == "Проект" for item in examples), 3)
        self.assertEqual(max(examples, key=lambda i: i["score"])["title"], "Менеджер по маркетингу")
        for item in examples:
            kind = "one_off" if item["kind"] == "Проект" else "employment"
            self.assertTrue(relevance({"title": item["title"], "type": kind}, self.marketing))
            self.assertEqual(item["status"], "new")
            self.assertTrue(item["matches"])
            self.assertEqual(sum(part["points"] for part in item["score_breakdown"]), item["score"])

    def test_search_uses_configured_titles_and_deduplicates(self):
        data = {"items": [{"name": "Иллюстратор", "alternate_url": "https://example.org/1"}]}
        with patch("job_sources.request_json", return_value=data) as fetch:
            rows = list(hh_jobs("2026-12-17", "", "", queries=["иллюстратор", "художник"]))
        self.assertEqual(len(rows), 1)
        self.assertEqual([call.kwargs["params"]["text"] for call in fetch.call_args_list],
                         ["иллюстратор", "художник"])
        self.assertEqual(fetch.call_args.kwargs["params"]["search_field"], "name")

    def test_invalid_profile_stops_before_collection(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "invalid.json"
            self.art["search"]["fl_category"] = "wrong"
            profile.write_text(json.dumps(self.art), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "fl_category"):
                read_profile(profile)

    def test_profile_check_does_not_open_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "unused.sqlite3"
            output = subprocess.check_output(
                [sys.executable, "-B", str(EXAMPLE.parent / "hunter.py"), "check-profile",
                 "--file", str(ART), "--title", "Иллюстратор"],
                env={**os.environ, "JOB_HUNTER_DB": str(db)}, text=True)
            self.assertFalse(db.exists())
            self.assertIn("Подходит", output)

    def test_disabled_sources_are_not_contacted_and_databases_are_isolated(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"JOB_HUNTER_PROFILE": ""}), \
                patch("pipeline.refresh") as telegram, patch("pipeline.fl_jobs") as fl, \
                patch("pipeline.habr_jobs") as habr, patch("pipeline.load_credentials") as credentials:
            for index, profile in enumerate((self.art, self.marketing)):
                root = Path(tmp) / str(index)
                root.mkdir()
                profile["search"].update(hh_queries=[], habr_queries=[], fl_category=None)
                profile["search"]["telegram"]["channels"] = []
                (root / "profile.json").write_text(json.dumps(profile), encoding="utf-8")
                with patch.object(hunter, "DB", root / "hunter.sqlite3"), redirect_stdout(StringIO()):
                    self.assertEqual(pipeline.run(7, root), 0)
                    with closing(hunter.db()) as connection, connection:
                        self.assertEqual(connection.execute("SELECT count(*) FROM opportunity").fetchone()[0], 0)
                        hunter.upsert(connection, {"url": "https://example.test/1", "title": "Пример"})
                    self.assertIn(profile["profession"], (root / "report.html").read_text(encoding="utf-8"))
            for call in (telegram, fl, habr, credentials):
                call.assert_not_called()
