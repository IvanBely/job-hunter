import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from deploy import install_runtime


class RuntimeInstallTest(unittest.TestCase):
    def test_installed_dashboard_renders_without_the_checkout(self):
        smoke = """
import sys
from contextlib import closing
sys.path.insert(0, sys.argv[1])
import desk, hunter, pipeline
from report import markup
with closing(hunter.db()) as connection:
    hunter.init(connection)
    html = markup(connection, {}, editable=True)
    assert '<title>Job Hunter</title>' in html
    assert 'id="detail"' in html
    assert 'id="hh-import"' in html
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, private in (("mac", True), ("linux", False)):
                with self.subTest(name=name):
                    target = root / name
                    install_runtime.install(install_runtime.ROOT, target, private)
                    installed_css = target / "demo/style.css"
                    self.assertEqual(installed_css.read_bytes(), (install_runtime.ROOT / "demo/style.css").read_bytes())
                    self.assertEqual(stat.S_IMODE(installed_css.stat().st_mode), 0o600 if private else 0o644)
                    self.assertFalse((target / "demo/opportunities.json").exists())
                    subprocess.run(
                        [sys.executable, "-IB", "-c", smoke, str(target)], cwd=tmp, check=True,
                        env={**os.environ, "JOB_HUNTER_DB": str(root / name / "test.sqlite3")},
                    )

    def test_incomplete_update_leaves_existing_installation_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "download", Path(tmp) / "code"
            source.mkdir()
            target.mkdir()
            (source / "app.py").write_text("new")
            (target / "app.py").write_text("old")
            with patch.object(install_runtime, "RUNTIME_FILES", ("app.py", "missing.css")):
                with self.assertRaises(FileNotFoundError):
                    install_runtime.install(source, target, private=True)
            self.assertEqual((target / "app.py").read_text(), "old")
