"""Build the standalone Job Hunter demo from synthetic examples and the application matcher."""

import argparse
from datetime import date
import json
from pathlib import Path
import sys
import tempfile


DEMO_DIR = Path(__file__).resolve().parent
PROJECT_DIR = DEMO_DIR.parent
PAGE = PROJECT_DIR / "docs" / "index.html"
sys.dont_write_bytecode = True
sys.path.insert(0, str(PROJECT_DIR))

from matching import draft_and_score, salary_evidence
from report import FORMATS


def posted_label(published, checked):
    age = (date.fromisoformat(checked) - date.fromisoformat(published)).days
    if age == 0:
        return "Сегодня"
    if age == 1:
        return "Вчера"
    if 2 <= age <= 4:
        return f"{age} дня назад"
    return date.fromisoformat(published).strftime("%d.%m.%Y")


def build_examples():
    source = json.loads((DEMO_DIR / "opportunities.json").read_text(encoding="utf-8"))
    profile = json.loads((PROJECT_DIR / "profile.example.json").read_text(encoding="utf-8"))
    examples = []
    for row in source["opportunities"]:
        one_off = row["type"] == "one_off"
        item = {
            "title": row["title"], "source": row["source"], "skills": row["stack"],
            "type": row["type"], "work_format": row["work_format"], "location": row["location"],
            "source_excerpt": " ".join([row["description"], *row["tasks"]]),
            "published": row["published"], **salary_evidence(row["salary"], one_off),
        }
        ranked = draft_and_score(item, profile, source["checked"])
        public = {key: value for key, value in row.items() if key not in {"type", "work_format", "published"}}
        public["mode"] = FORMATS[row["work_format"]]
        public["kind"] = {"employment": "Вакансия", "one_off": "Проект"}[row["type"]]
        public["posted"] = posted_label(row["published"], source["checked"])
        public.update({key: ranked[key] for key in ("score", "matches", "letter", "score_breakdown")})
        examples.append(public)
    return examples


def build_page(data):
    template = (DEMO_DIR / "index.template.html").read_text(encoding="utf-8")
    style = (DEMO_DIR / "style.css").read_text(encoding="utf-8").rstrip("\n")
    app = (DEMO_DIR / "app.js").read_text(encoding="utf-8").rstrip("\n")
    # JSON inside an HTML script is raw text. A synthetic value may contain an HTML end tag.
    safe_data = data.replace("<", r"\u003c")
    inserts = {
        "<!-- DEMO_STYLE -->": f"<style>\n{style}\n</style>",
        "<!-- DEMO_DATA -->": f'<script type="application/json" id="fixtures">\n{safe_data}\n</script>',
        "<!-- DEMO_APP -->": f"<script>\n{app}\n</script>",
    }
    lines = template.splitlines()
    markers = [line.strip() for line in lines]
    for marker in inserts:
        if markers.count(marker) != 1:
            raise ValueError(f"{marker} must appear once on its own line in index.template.html")
    return "\n".join(inserts.get(line.strip(), line) for line in lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="check the generated HTML without writing files")
    mode.add_argument("--stdout", action="store_true", help="print the derived example records as JSON")
    args = parser.parse_args()
    data = json.dumps(build_examples(), ensure_ascii=False, indent=2)
    if args.stdout:
        print(data)
        return 0
    page = build_page(data).encode("utf-8")
    if args.check:
        if PAGE.is_file() and PAGE.read_bytes() == page:
            return 0
        print("docs/index.html is out of date. Run python3 demo/build.py.", file=sys.stderr)
        return 1
    PAGE.parent.mkdir(exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=PAGE.parent, delete=False) as output:
            temporary = Path(output.name)
            output.write(page)
        temporary.chmod(0o644)
        temporary.replace(PAGE)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
