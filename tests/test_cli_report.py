"""Both offline entry points produce the same dashboard for the same database."""

import os
from pathlib import Path
from subprocess import run
import sys
import tempfile
import unittest

from contextlib import closing
from unittest.mock import patch

import hunter
from report import write_report


class CliReportTests(unittest.TestCase):
    def test_legacy_report_command_uses_the_dashboard_renderer(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            database = directory / "test.sqlite3"
            canonical = directory / "canonical.html"
            with patch.object(hunter, "DB", database), closing(hunter.db()) as connection, connection:
                hunter.upsert(connection, {
                    "url": "https://example.test/1", "title": "Менеджер по рекламе", "checked": "2026-12-07",
                    "source": "Fixture", "company": "Компания 1",
                })
                write_report(connection, canonical, {})
            output = directory / "cli.html"
            run([sys.executable, "-B", str(hunter.ROOT / "hunter.py"), "report", str(output)],
                env=os.environ | {"JOB_HUNTER_DB": str(database)}, check=True)
            self.assertEqual(output.read_bytes(), canonical.read_bytes())
