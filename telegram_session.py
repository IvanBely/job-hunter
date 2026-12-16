"""Optional Telegram integration through an existing, explicitly provided MTProto session.

The daily pipeline does not need it: public_telegram.py reads open channel previews.
This tool can check the channel list, put the channels into a Telegram folder and
collect posts from subscribed channels. It never reads private chats.
Requires `pip install telethon` and TG_API_ID, TG_API_HASH, TG_STRING_SESSION.
"""

import argparse
import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys

from telegram_jobs import config, save_posts, store


def export(path):
    with closing(store()) as connection:
        connection.row_factory = sqlite3.Row
        rows = [dict(row) for row in connection.execute("SELECT * FROM telegram_post ORDER BY published_at DESC")]
    Path(path).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


async def public_channels(client, names, types):
    channels = []
    for name in names:
        try:
            entity = await client.get_entity(name)
        except Exception as error:  # Telethon raises many RPC types; keep logs free of request internals.
            print(f"{name}: не удалось проверить ({type(error).__name__})", file=sys.stderr)
            continue
        # Never accept private chats, users or groups by accident.
        if not isinstance(entity, types.Channel) or not entity.broadcast or not entity.username:
            print(f"{name}: пропущен — не публичный канал")
            continue
        channels.append(entity)
    return channels


def folder_title(dialog_filter):
    title = getattr(dialog_filter, "title", None)
    return getattr(title, "text", title)


async def setup_folder(client, channels, folder_name, functions, types):
    peers = []
    for channel in channels:
        try:
            if channel.left:
                await client(functions.channels.JoinChannelRequest(channel))
            peers.append(await client.get_input_entity(channel))
            print(f"@{channel.username}: подписка подтверждена")
        except Exception as error:
            print(f"@{channel.username}: не добавлен ({type(error).__name__})", file=sys.stderr)
            if type(error).__name__ == "FloodWaitError":
                break
    if not peers:
        raise RuntimeError("Нет доступных каналов: папку не меняю")

    result = await client(functions.messages.GetDialogFiltersRequest())
    filters = getattr(result, "filters", result)
    existing = next((item for item in filters if folder_title(item) == folder_name), None)
    if existing is not None:
        if not isinstance(existing, types.DialogFilter):
            raise RuntimeError("Папка другого типа; не изменяю")
        known = {getattr(peer, "channel_id", None) for peer in existing.include_peers}
        existing.include_peers += [peer for peer in peers if getattr(peer, "channel_id", None) not in known]
        folder = existing
    else:
        used = {getattr(item, "id", -1) for item in filters}
        folder = types.DialogFilter(
            id=next(number for number in range(2, 256) if number not in used),
            title=types.TextWithEntities(text=folder_name, entities=[]),
            pinned_peers=[], include_peers=peers, exclude_peers=[],
        )
    await client(functions.messages.UpdateDialogFilterRequest(id=folder.id, filter=folder))

    check = await client(functions.messages.GetDialogFiltersRequest())
    saved = next((item for item in getattr(check, "filters", check) if getattr(item, "id", None) == folder.id), None)
    if saved is None:
        raise RuntimeError("Папка не подтверждена")
    print(f"Папка {folder_name}: {len(saved.include_peers)} явно добавленных чатов")


async def collect(client, channels, days, limit):
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    fetched = datetime.now(timezone.utc).isoformat()
    with closing(store()) as connection:
        for channel in channels:
            if channel.left:
                print(f"@{channel.username}: не подписан, пропущен")
                continue
            rows = []
            try:
                async for message in client.iter_messages(channel, limit=limit):
                    if message.date < cutoff:
                        break
                    if not message.raw_text:
                        continue
                    rows.append((
                        channel.id, message.id, channel.username, message.date.isoformat(),
                        message.edit_date.isoformat() if message.edit_date else None,
                        f"https://t.me/{channel.username}/{message.id}", message.raw_text, fetched,
                    ))
                save_posts(connection, rows)
                print(f"@{channel.username}: {len(rows)} сообщений")
            except Exception as error:
                print(f"@{channel.username}: сбор не завершён ({type(error).__name__})", file=sys.stderr)
                if type(error).__name__ == "FloodWaitError":
                    break


async def run(args):
    from telethon import TelegramClient, functions, types
    from telethon.sessions import StringSession

    session = os.environ.get("TG_STRING_SESSION")
    api_id = os.environ.get("TG_API_ID")
    api_hash = os.environ.get("TG_API_HASH")
    if not all((session, api_id, api_hash)):
        raise RuntimeError("Не предоставлен защищённый доступ к существующей Telegram-сессии")
    settings = config()
    client = TelegramClient(StringSession(session), int(api_id), api_hash)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError("Сессия не авторизована. Вход выполняет владелец.")
        channels = await public_channels(client, settings["channels"], types)
        if args.cmd == "check":
            for channel in channels:
                print(f"@{channel.username}: {'не подписан' if channel.left else 'подписан'}")
        elif args.cmd == "setup":
            if args.apply:
                await setup_folder(client, channels, settings["folder"], functions, types)
            else:
                print(f"План: {len(channels)} каналов в папке {settings['folder']}. Для изменений нужен --apply.")
        elif args.cmd == "collect":
            await collect(client, channels, args.days, args.limit)
    finally:
        await client.disconnect()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("check")
    commands.add_parser("setup").add_argument("--apply", action="store_true")
    collector = commands.add_parser("collect")
    collector.add_argument("--days", type=int, default=30)
    collector.add_argument("--limit", type=int, default=200)
    commands.add_parser("export").add_argument("path")
    args = parser.parse_args()
    if args.cmd == "export":
        export(args.path)
        return 0
    if args.cmd == "collect" and not (1 <= args.days <= 90 and 1 <= args.limit <= 1000):
        parser.error("--days 1..90, --limit 1..1000")
    try:
        asyncio.run(run(args))
    except Exception as error:
        print(f"Не выполнено: {type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
