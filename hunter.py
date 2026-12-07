"""Job Hunter MVP. Python stdlib only; no secrets, no automated applications."""
import argparse, csv, html, json, os, sqlite3, sys, urllib.parse
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("JOB_HUNTER_DB", ROOT / "hunter.sqlite3"))
STATUSES = ("new", "review", "applied", "interview", "offer", "rejected", "archived")
def db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.executescript("""
    CREATE TABLE IF NOT EXISTS source (url TEXT PRIMARY KEY, payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS opportunity (
      url TEXT PRIMARY KEY, title TEXT NOT NULL, company TEXT, kind TEXT,
      priority TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new',
      payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS application_event (
      id INTEGER PRIMARY KEY, url TEXT NOT NULL REFERENCES opportunity(url),
      status TEXT NOT NULL, note TEXT, recorded_at TEXT DEFAULT CURRENT_TIMESTAMP);
    """)
    c.execute("PRAGMA foreign_keys=ON")
    return c

def upsert(c, o):
    c.execute("""INSERT INTO opportunity(url,title,company,kind,priority,payload)
       VALUES(?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET
       title=excluded.title, company=excluded.company, kind=excluded.kind,
       priority=excluded.priority,payload=excluded.payload""",
       (o["url"],o["title"],o.get("company"),o.get("type"),o.get("priority","B"),json.dumps(o,ensure_ascii=False)))

def init(c):
    with (ROOT/"sources.csv").open(encoding="utf-8-sig", newline="") as f:
        for s in csv.DictReader(f, delimiter=";"):
            c.execute("INSERT OR REPLACE INTO source VALUES (?,?)",(s["url"],json.dumps(s,ensure_ascii=False)))
    # Personal hand-picked listings live next to the database and survive reinstalls.
    seeds=dict.fromkeys([ROOT/"opportunities.json", DB.resolve().parent/"opportunities.json"])
    for o in (o for path in seeds if path.is_file() for o in json.loads(path.read_text(encoding="utf-8"))):
        # Seed never overwrites newer collected details or application history.
        if not c.execute("SELECT 1 FROM opportunity WHERE url=?",(o["url"],)).fetchone():
            upsert(c,o)

def import_feed(c, path):
    items=json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(items,list): raise ValueError("JSON должен быть массивом предложений")
    inserted=updated=skipped=0
    for o in items:
        if not isinstance(o,dict) or not all(isinstance(o.get(k),str) and o[k].strip() for k in ("url","title","source","checked")):
            raise ValueError("Нужны непустые url, title, source, checked")
        parsed=urllib.parse.urlsplit(o["url"])
        if parsed.scheme not in ("https","http") or not parsed.netloc: raise ValueError("Некорректный URL")
        date.fromisoformat(o["checked"])
        if o.get("priority","B") not in ("A","B","C"): raise ValueError("Приоритет A/B/C")
        prior=c.execute("SELECT payload FROM opportunity WHERE url=?",(o["url"],)).fetchone()
        if prior:
            old=json.loads(prior[0])
            if old.get("checked","")>o["checked"]:
                skipped+=1
                continue
            o=old|o
            updated+=1
        else:
            inserted+=1
        upsert(c,o)
    print(f"{path}: +{inserted}, обновлено {updated}, пропущено {skipped}")

def report(c, destination):
    esc=lambda v: html.escape(str(v or "—"))
    out=["""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Job Hunter</title><style>
    body{font:16px system-ui;margin:auto;max-width:1000px;padding:24px;color:#172033;background:#f6f8fb}
    h1{margin-bottom:4px}article{background:white;border:1px solid #ddd;border-radius:12px;padding:18px;margin:12px 0}
    h2{margin:8px 0;font-size:20px}a{color:#1856a0}label{display:block;margin:14px 0}input,select{padding:10px;border:1px solid #aaa;border-radius:6px;max-width:100%}
    .tag{font-size:13px;color:#344966}summary{cursor:pointer;font-weight:600}p{white-space:pre-wrap}
    </style><h1>Job Hunter</h1><p>Вакансии и проекты · локальный снимок базы</p>
    <label>Поиск <input id="q" placeholder="Компания, стек, задача"></label>
    <label>Приоритет <select id="p"><option value="">Все</option><option>A</option><option>B</option><option>C</option></select></label>
    <div id="items">"""]
    for r in c.execute("SELECT * FROM opportunity ORDER BY priority,title"):
        o=json.loads(r["payload"])
        pay=" / ".join(esc(o.get(k)) for k in ("pay_min","pay_max","pay_unit","tax"))
        safe_url=r["url"] if urllib.parse.urlsplit(r["url"]).scheme in ("https","http") else "#"
        out.append(f'<article data-priority="{esc(r["priority"])}"><div class="tag">{esc(r["priority"])} · {esc(r["kind"])} · {esc(r["status"])} · {esc(o.get("availability"))}</div><h2>{esc(r["company"])} — {esc(r["title"])}</h2><p><b>Оплата:</b> {pay}\n<b>Проверено:</b> {esc(o.get("checked"))}</p><p>{esc(o.get("analysis"))}</p><p><b>Следующий шаг:</b> {esc(o.get("next_action"))}</p><details><summary>Черновик отклика</summary><p>{esc(o.get("letter"))}</p></details><p><a href="{esc(safe_url)}" target="_blank" rel="noopener noreferrer">Открыть источник</a></p></article>')
    out.append("""</div><script>const q=document.querySelector('#q'),p=document.querySelector('#p');function filter(){for(const el of document.querySelectorAll('article'))el.hidden=!(el.textContent.toLowerCase().includes(q.value.toLowerCase())&&(!p.value||el.dataset.priority===p.value))}q.addEventListener('input',filter);p.addEventListener('change',filter);</script></html>""")
    Path(destination).write_text("".join(out),encoding="utf-8")

def hh(c, query, pages):
    from hh_auth import MISSING, load_credentials
    from job_sources import hh_jobs

    credentials = load_credentials(DB.resolve().parent)
    if not credentials:
        raise ValueError(MISSING)
    for item in hh_jobs(date.today().isoformat(), *credentials, queries=(query,), pages=pages):
        prior = c.execute("SELECT payload FROM opportunity WHERE url=?", (item["url"],)).fetchone()
        opportunity = json.loads(prior[0]) if prior else {}
        opportunity.update(item)
        opportunity.setdefault("priority", "B")
        opportunity.setdefault("analysis", "Требуется проверка полного описания и формата занятости.")
        opportunity.setdefault("next_action", "Проверить и классифицировать")
        upsert(c, opportunity)

def main():
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest="cmd",required=True)
    sub.add_parser("init")
    sub.add_parser("list")
    sub.add_parser("export")
    im=sub.add_parser("import-feed"); im.add_argument("files",nargs="+")
    rp=sub.add_parser("report"); rp.add_argument("destination",nargs="?",default="report.html")
    sub.add_parser("backup").add_argument("destination")
    sh=sub.add_parser("show"); sh.add_argument("url")
    a=sub.add_parser("status"); a.add_argument("url"); a.add_argument("status",choices=STATUSES); a.add_argument("--note",default="")
    h=sub.add_parser("hh"); h.add_argument("--query",default="Java backend"); h.add_argument("--pages",type=int,default=2)
    args=p.parse_args()
    c=db()
    with c:
        if args.cmd=="init": init(c)
        elif args.cmd=="list":
            for r in c.execute("SELECT * FROM opportunity ORDER BY priority, title"):
                o=json.loads(r["payload"])
                print(f'{r["priority"]} | {r["status"]} | {r["kind"]} | {r["company"]} | {r["title"]} | {o.get("pay_min")}..{o.get("pay_max")} {o.get("pay_unit")} {o.get("tax")} | {r["url"]}')
        elif args.cmd=="import-feed":
            for file in args.files: import_feed(c,file)
        elif args.cmd=="report": report(c,args.destination)
        elif args.cmd=="export":
            print(json.dumps([dict(r)|{"payload":json.loads(r["payload"])} for r in c.execute("SELECT * FROM opportunity ORDER BY priority,title")],ensure_ascii=False,indent=2))
        elif args.cmd=="backup":
            dest=Path(args.destination)
            if dest.resolve()==DB.resolve(): raise ValueError("Резерв не может совпадать с исходной БД")
            if dest.exists(): raise ValueError("Файл резерва уже существует")
            dest.parent.mkdir(parents=True,exist_ok=True)
            with sqlite3.connect(dest) as copy: c.backup(copy)
        elif args.cmd=="show":
            r=c.execute("SELECT * FROM opportunity WHERE url=?",(args.url,)).fetchone()
            if not r: p.error("Предложение не найдено")
            print(json.dumps(dict(r)|{"payload":json.loads(r["payload"])},ensure_ascii=False,indent=2))
        elif args.cmd=="status":
            r=c.execute("UPDATE opportunity SET status=? WHERE url=?",(args.status,args.url))
            if not r.rowcount: p.error("Предложение не найдено")
            c.execute("INSERT INTO application_event(url,status,note) VALUES (?,?,?)",(args.url,args.status,args.note))
        elif args.cmd=="hh":
            if not 1<=args.pages<=10: p.error("--pages: 1..10")
            hh(c, args.query, args.pages)
    c.close()

if __name__=="__main__":
    try: main()
    except (ValueError,OSError,sqlite3.Error) as e:
        print(f"Ошибка: {e}",file=sys.stderr); sys.exit(1)
