"""Job Hunter: отдельный сборщик публичных каналов, не читает личные чаты.
Авторизация только через существующую, явно предоставленную MTProto-сессию.
"""
import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
import re
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "telegram_channels.json"
DB = Path(os.environ.get("JOB_HUNTER_DB", ROOT / "hunter.sqlite3"))

def config():
    c = json.loads(CONFIG.read_text(encoding="utf-8"))
    names = c["channels"]
    if len(set(n.lower() for n in names)) != len(names):
        raise ValueError("Дубли в списке каналов")
    return c

def store():
    DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS telegram_post (
      channel_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
      username TEXT NOT NULL, published_at TEXT NOT NULL, edited_at TEXT,
      url TEXT NOT NULL, body TEXT NOT NULL, fetched_at TEXT NOT NULL,
      PRIMARY KEY(channel_id,message_id))""")
    return conn

def save_posts(conn, rows):
    conn.executemany("""INSERT INTO telegram_post VALUES (?,?,?,?,?,?,?,?)
      ON CONFLICT(channel_id,message_id) DO UPDATE SET
      username=excluded.username,published_at=excluded.published_at,edited_at=excluded.edited_at,
      url=excluded.url,body=excluded.body,fetched_at=excluded.fetched_at
      WHERE telegram_post.body<>excluded.body OR
      coalesce(telegram_post.edited_at,'')<>coalesce(excluded.edited_at,'')""", rows)
    conn.commit()

def dump(conn, path):
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM telegram_post ORDER BY published_at DESC")]
    Path(path).write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf-8")

def classify(text):
    low=text.lower()
    if not re.search(r"\b(java|kotlin|jvm|spring|backend)\b|бэкенд|бэкенд",low):
        return None
    if not re.search(r"ваканси|разработчик|developer|инженер|ищем|ищет|проект|подработ|контракт",low):
        return None
    if re.search(r"part[ -]?time|частичн|подработ",low): kind="part_time"
    elif re.search(r"разов[а-я]* заказ|задач[ау] под ключ|фиксированн[а-я]* бюджет",low): kind="one_off"
    elif re.search(r"контракт|аутстафф|outstaff|почасов",low): kind="contract_candidate"
    elif re.search(r"полная занятость|full[ -]?time|трудовой договор|тк рф",low): kind="employment"
    else: kind="unknown"
    snippets=[ln.strip()[:240] for ln in text.splitlines() if re.search(r"₽|руб|зарплат|вилка|ставка|salary|\d+\s*[kк]\b",ln,re.I)][:4]
    return {"type":kind,"work_format":"remote" if re.search(r"удал[её]н|remote",low) else "unknown",
        "pay_evidence":snippets,"priority":"B","availability":"telegram_post_unverified",
        "analysis":"Предварительный фильтр. Проверить актуальность, условия и совпадение с профилем.",
        "next_action":"Проверить исходное сообщение и подготовить индивидуальный отклик"}

def candidates(conn,path):
    conn.row_factory=sqlite3.Row
    data=[]
    for row in conn.execute("SELECT * FROM telegram_post ORDER BY published_at DESC"):
        match=classify(row["body"])
        if match is not None:
            title=next((x.strip()[:160] for x in row["body"].splitlines() if x.strip() and not x.strip().startswith("#")),"Telegram: проверить")
            data.append(dict(match,source="@"+row["username"],url=row["url"],title=title,published=row["published_at"],checked=row["fetched_at"][:10],source_excerpt=row["body"]))
    Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Кандидаты для анализа: {len(data)}")

async def run(args):
    from telethon import TelegramClient, functions, types
    from telethon.sessions import StringSession
    # Do not open or write the existing utility collector's session file.
    session=os.environ.get("TG_STRING_SESSION")
    api_id=os.environ.get("TG_API_ID")
    api_hash=os.environ.get("TG_API_HASH")
    if not all((session,api_id,api_hash)):
        raise RuntimeError("Не предоставлен защищённый доступ к существующей Telegram-сессии")
    cfg=config()
    client=TelegramClient(StringSession(session),int(api_id),api_hash)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError("Сессия не авторизована. Вход выполняет владелец.")
        entities=[]
        for name in cfg["channels"]:
            try:
                entity=await client.get_entity(name)
                # Never accept private DMs, users, or groups by accident.
                if not isinstance(entity,types.Channel) or not entity.broadcast or not entity.username:
                    print(f"{name}: пропущен — не публичный канал")
                    continue
                entities.append(entity)
            except Exception as exc:
                # Keep logs free of request internals and credentials.
                print(f"{name}: не удалось проверить ({type(exc).__name__})",file=sys.stderr)
        if args.cmd=="check":
            for e in entities:
                print(f"@{e.username}: {'подписан' if not e.left else 'не подписан'}")
            return
        if args.cmd=="setup":
            if not args.apply:
                print(f"План: {len(entities)} каналов в папке {cfg['folder']}. Для изменений нужен --apply.")
                return
            peers=[]
            for e in entities:
                try:
                    if e.left:
                        await client(functions.channels.JoinChannelRequest(e))
                    peers.append(await client.get_input_entity(e))
                    print(f"@{e.username}: подписка подтверждена запросом")
                except Exception as exc:
                    print(f"@{e.username}: не добавлен ({type(exc).__name__})",file=sys.stderr)
                    if type(exc).__name__=="FloodWaitError": break
            if not peers: raise RuntimeError("Нет доступных каналов: папку не меняю")
            result=await client(functions.messages.GetDialogFiltersRequest())
            filters=getattr(result,"filters",result)
            title=lambda f: getattr(getattr(f,"title",None),"text",getattr(f,"title",None))
            existing=next((f for f in filters if title(f)==cfg["folder"]),None)
            if existing is not None:
                if not isinstance(existing,types.DialogFilter): raise RuntimeError("Папка другого типа; не изменяю")
                ids={getattr(p,"channel_id",None) for p in existing.include_peers}
                existing.include_peers += [p for p in peers if getattr(p,"channel_id",None) not in ids]
                folder=existing
            else:
                used={getattr(f,"id",-1) for f in filters}
                fid=next(i for i in range(2,256) if i not in used)
                folder=types.DialogFilter(id=fid,title=types.TextWithEntities(text=cfg["folder"],entities=[]),pinned_peers=[],include_peers=peers,exclude_peers=[])
            await client(functions.messages.UpdateDialogFilterRequest(id=folder.id,filter=folder))
            check=await client(functions.messages.GetDialogFiltersRequest())
            saved=next((f for f in getattr(check,"filters",check) if getattr(f,"id",None)==folder.id),None)
            if saved is None: raise RuntimeError("Папка не подтверждена")
            print(f"Папка {cfg['folder']}: {len(saved.include_peers)} явно добавленных чатов")
            return
        if args.cmd=="collect":
            cutoff=datetime.now(timezone.utc)-timedelta(days=args.days)
            fetched=datetime.now(timezone.utc).isoformat()
            with store() as conn:
                for e in entities:
                    if e.left:
                        print(f"@{e.username}: не подписан, пропущен")
                        continue
                    rows=[]
                    try:
                        async for m in client.iter_messages(e,limit=args.limit):
                            if m.date < cutoff: break
                            if not m.raw_text: continue
                            rows.append((e.id,m.id,e.username,m.date.isoformat(),m.edit_date.isoformat() if m.edit_date else None,f"https://t.me/{e.username}/{m.id}",m.raw_text,fetched))
                        save_posts(conn,rows)
                        print(f"@{e.username}: {len(rows)} сообщений")
                    except Exception as exc:
                        print(f"@{e.username}: сбор не завершён ({type(exc).__name__})",file=sys.stderr)
                        if type(exc).__name__=="FloodWaitError": break

    finally:
        await client.disconnect()

def main():
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest="cmd",required=True)
    sub.add_parser("check")
    s=sub.add_parser("setup"); s.add_argument("--apply",action="store_true")
    c=sub.add_parser("collect"); c.add_argument("--days",type=int,default=30); c.add_argument("--limit",type=int,default=200)
    e=sub.add_parser("export"); e.add_argument("path")
    k=sub.add_parser("candidates"); k.add_argument("path")
    args=p.parse_args()
    if args.cmd in ("export","candidates"):
        with store() as conn:
            (dump if args.cmd=="export" else candidates)(conn,args.path)
    else:
        if args.cmd=="collect" and not (1<=args.days<=90 and 1<=args.limit<=1000): p.error("days 1..90, limit 1..1000")
        try: asyncio.run(run(args))
        except Exception as exc:
            print(f"Не выполнено: {type(exc).__name__}",file=sys.stderr)
            return 1
    return 0

if __name__=="__main__":
    sys.exit(main())
