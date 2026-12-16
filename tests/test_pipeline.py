"""Offline collection boundaries, repost identification and preservation of application history."""

from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from candidate import read_profile, EXAMPLE
import hunter
import pipeline
import public_telegram
import telegram_jobs
from dedup import same_post


DAY = "2026-12-07"
PROFILE = read_profile(EXAMPLE)
PROFILE["search"]["telegram"]["channels"] = ["demo_channel"]


def opportunity(source, identifier, **fields):
    return {"source": source, "url": f"https://example.org/{identifier}", "title": "Senior Marketing Manager",
            "checked": DAY, "published": DAY, "type": "employment", **fields}


class RepostsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.object(hunter, "DB", Path(directory.name) / "test.sqlite3")
        database.start()
        self.addCleanup(database.stop)
        self.connection = hunter.db()
        self.addCleanup(self.connection.close)
        self.telegram = opportunity("@demo_channel", "telegram", company="Opla", published="2026-12-04")
        self.catalog = opportunity("Connect", "market", title="Senior Marketing Manager в OPLA",
                                   company=None, published=None, source_excerpt="Компания OPLA, студия дизайна.")

    def save(self, *rows):
        return pipeline.save_results(self.connection, [row.copy() for row in rows], PROFILE, DAY)

    def test_company_in_catalog_title_merges_with_telegram_in_either_order(self):
        for rows in [(self.telegram, self.catalog), (self.catalog, self.telegram)]:
            with self.subTest(first=rows[0]["source"]):
                self.connection.execute("DELETE FROM opportunity")
                self.assertEqual(self.save(*rows), {"new": 1, "updated": 0, "duplicates": 1})
                self.save(*reversed(rows))
                payloads = [json.loads(row[0]) for row in self.connection.execute("SELECT payload FROM opportunity")]
                self.assertEqual(len(payloads), 1)
                self.assertEqual({origin["url"] for origin in payloads[0]["origins"]}, {row["url"] for row in rows})
                self.assertEqual(payloads[0]["source"], "Connect")

    def test_similar_roles_do_not_merge_without_employer_and_recency_evidence(self):
        unrelated = [
            self.catalog | {"company": "Different Org"},
            self.catalog | {"source_excerpt": "Мы обслуживаем клиентов OPLA"},
            self.catalog | {"checked": "2026-12-20"},
            self.catalog | {"checked": "2026-12-03"},
            self.catalog | {"title": "Middle Marketing Manager в OPLA"},
            self.telegram | {"url": "https://example.org/another"},
        ]
        for item in unrelated:
            with self.subTest(item=item):
                self.assertFalse(same_post(self.telegram, item))

    def test_legacy_pair_keeps_tracked_key_and_source_links(self):
        for row in (self.telegram, self.catalog):
            hunter.upsert(self.connection, row)
        url = self.telegram["url"]
        self.connection.execute("UPDATE opportunity SET status='applied' WHERE url=?", (url,))
        self.connection.execute("INSERT INTO application_event (url,status,note) VALUES (?, 'applied', 'synthetic')", (url,))
        self.assertEqual(self.save()["duplicates"], 1)
        record, = self.connection.execute("SELECT url,status,payload FROM opportunity")
        self.assertEqual((record["url"], record["status"]), (url, "applied"))
        links = {item["url"] for item in json.loads(record["payload"])["origins"]}
        self.assertEqual(links, {url, self.catalog["url"]})
        self.assertEqual(self.connection.execute("SELECT note FROM application_event WHERE url=?", (url,)).fetchone()[0], "synthetic")

    def test_two_cards_with_history_remain_independent(self):
        for row in (self.telegram, self.catalog):
            hunter.upsert(self.connection, row)
            self.connection.execute("INSERT INTO application_event (url,status) VALUES (?, 'review')", (row["url"],))
        self.assertEqual(self.save()["duplicates"], 0)
        self.assertEqual(self.connection.execute("SELECT count(*) FROM opportunity").fetchone()[0], 2)


class CollectionTest(unittest.TestCase):
    def test_changed_structure_preserves_rows_and_marks_source_partial(self):
        item = opportunity("Тест", "ok")
        for exception in (AttributeError, TypeError):
            def collect():
                yield item
                raise exception("fixture")
            with redirect_stderr(StringIO()) as log:
                rows, status = pipeline.as_jsonable("Тест", collect)
            self.assertEqual(rows, [item])
            self.assertEqual((status["status"], status["detail"]),
                             ("partial", f"ошибка в коде источника ({exception.__name__})"))
            self.assertIn("Traceback", log.getvalue())

    def test_malformed_listing_isolated_before_matching(self):
        valid = opportunity("Тест", "ok")
        rows, status = pipeline.as_jsonable("Тест", lambda: [valid | {"skills": [None]}, valid, None])
        self.assertEqual(rows, [valid])
        self.assertEqual(status["status"], "partial")

    def test_individual_telegram_channel_error_is_partial(self):
        def collect(channel, cutoff, fetched):
            if channel == "broken":
                raise AttributeError("fixture")
            return [], "период проверен"
        with tempfile.TemporaryDirectory() as directory, patch.object(hunter, "DB", Path(directory) / "test.sqlite3"), \
                patch.object(public_telegram, "collect", collect), \
                patch.object(pipeline, "config", return_value={"channels": ["valid", "broken"]}):
            stats, status = pipeline.collect_telegram(2)
        self.assertEqual((status["status"], status["channels"]), ("partial", 1))
        self.assertEqual(stats["broken"]["detail"], "AttributeError")

    def test_run_uses_requested_days_and_completes_when_source_fails(self):
        recent = datetime.now(timezone.utc) - timedelta(days=1)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            path = output / "hunter.sqlite3"
            profile = output / "profile.json"
            profile.write_text(json.dumps(PROFILE), encoding="utf-8")
            with patch.object(hunter, "DB", path), \
                    patch.object(pipeline, "profile_path", return_value=profile), \
                    patch.object(pipeline, "habr_jobs", side_effect=TypeError("fixture")), \
                    patch.object(pipeline, "fl_jobs", return_value=[]), \
                    patch.object(pipeline, "load_credentials", return_value=None), \
                    patch.object(pipeline, "refresh", return_value={"demo_channel": {"detail": "период проверен", "posts": 0}}) as refresh:
                with closing(telegram_jobs.store()) as database:
                    telegram_jobs.save_posts(database, [
                        (1, index, "demo_channel", timestamp.isoformat(), None, f"https://example.org/{index}",
                         "Вакансия Marketing Manager\nКомпания: Demo", recent.isoformat())
                        for index, timestamp in enumerate([recent, recent - timedelta(days=8)])
                    ])
                with redirect_stdout(StringIO()):
                    self.assertEqual(pipeline.run(2, output), 2)
                self.assertEqual(refresh.call_args.args[1], 2)
                summary = json.loads((output / "last-run.json").read_text())
                sources = {item["source"]: item["status"] for item in summary["sources"]}
                self.assertEqual(sources["Хабр Карьера"], "error")
                self.assertEqual(sources["Telegram"], "ok")
                self.assertTrue((output / "report.html").is_file())
                with closing(hunter.db()) as connection:
                    urls = {row[0] for row in connection.execute("SELECT url FROM opportunity WHERE url LIKE 'https://example.org/%'")}
                self.assertEqual(urls, {"https://example.org/0"})


if __name__ == "__main__":
    unittest.main()
