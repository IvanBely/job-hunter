"""Import the history exposed by Telegram's public channel previews."""

import base64
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from http.client import HTTPException
import json
import re
import sys
import traceback
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from telegram_jobs import config, save_posts, store


class Preview(HTMLParser):
    def __init__(self, channel):
        super().__init__()
        self.channel = channel
        self.posts = []
        self.post = None
        self.div_depth = 0
        self.text_depth = None

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if tag == "div":
            post = attributes.get("data-post", "")
            if re.fullmatch(rf"{re.escape(self.channel)}/[0-9]+", post, flags=re.I):
                if self.post:
                    self.posts.append(self.post)
                self.div_depth = 0
                self.text_depth = None
                self.post = {"number": int(post.split("/")[-1]), "text": []}
                if attributes.get("data-view"):
                    raw = attributes["data-view"]
                    try:
                        channel_id = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)))["c"]
                        if isinstance(channel_id, int) and channel_id < 0:
                            self.post["channel_id"] = -channel_id
                            if channel_id < -1_000_000_000_000:
                                self.post["channel_id"] -= 1_000_000_000_000
                    except (ValueError, KeyError, TypeError):
                        pass
            self.div_depth += 1
            if self.post and "tgme_widget_message_text" in attributes.get("class", "").split():
                self.text_depth = self.div_depth
        elif tag == "br" and self.text_depth is not None:
            self.post["text"].append("\n")
        elif tag == "time" and self.post and attributes.get("datetime"):
            self.post["date"] = datetime.fromisoformat(attributes["datetime"])
        elif tag == "a" and self.text_depth is not None:
            parsed = urlsplit(attributes.get("href", ""))
            if parsed.scheme == "https" and re.fullmatch(
                r"(?:/(?:vacancy|vacancies)/[0-9]+(?:[-a-zA-Z0-9_/]*)?|/career/vacancy/[a-zA-Z0-9_/-]+)",
                parsed.path,
            ):
                self.post.setdefault("links", set()).add(parsed._replace(query="", fragment="").geturl())

    def handle_endtag(self, tag):
        if tag == "div":
            if self.div_depth == self.text_depth:
                self.text_depth = None
            self.div_depth -= 1

    def handle_data(self, value):
        if self.text_depth is not None:
            self.post["text"].append(value)

    def close(self):
        super().close()
        if self.post:
            self.posts.append(self.post)
            self.post = None


def collect(channel, cutoff, fetched):
    if not re.fullmatch(r"[a-zA-Z0-9_]{5,32}", channel):
        raise ValueError(f"Недопустимое имя канала: {channel}")
    base = f"https://t.me/s/{channel}"
    before = None
    result = []
    for _ in range(12):
        url = f"{base}?{urlencode({'before': before})}" if before else base
        request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(request, timeout=12) as response:
            if urlsplit(response.url).netloc != "t.me" or not urlsplit(response.url).path.startswith("/s/"):
                return result, "нет открытой ленты"
            parser = Preview(channel)
            parser.feed(response.read(2_000_000).decode("utf-8"))
            parser.close()
        posts = [p for p in parser.posts if "date" in p and (before is None or p["number"] < before)]
        if not posts:
            return result, "история исчерпана" if before else "посты не найдены"
        for post in posts:
            body = "".join(post["text"]).strip()
            if post["date"] >= cutoff and body and "channel_id" in post:
                body = "\n".join([body, *sorted(post.get("links", ()))])
                number = post["number"]
                result.append((post["channel_id"], number, channel, post["date"].isoformat(), None,
                               f"https://t.me/{channel}/{number}", body, fetched.isoformat()))
        if max(post["date"] for post in posts) < cutoff:
            return result, "период проверен"
        before = min(post["number"] for post in posts)
    return result, "достигнут предел страниц"


def refresh(channels, days):
    fetched = datetime.now(timezone.utc)
    cutoff = fetched - timedelta(days=days)
    counts = {}
    with closing(store()) as database, ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {channel: pool.submit(collect, channel, cutoff, fetched) for channel in channels}
        for channel, job in jobs.items():
            try:
                posts, detail = job.result()
            except (OSError, HTTPException, ValueError, LookupError, TypeError, AttributeError) as error:
                if isinstance(error, (TypeError, AttributeError)):
                    traceback.print_exception(error, file=sys.stderr)  # a parser defect, not a network failure
                counts[channel] = {"posts": 0, "detail": type(error).__name__}
                continue
            save_posts(database, posts)
            counts[channel] = {"posts": len(posts), "detail": detail}
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    if not 1 <= args.days <= 90:
        parser.error("--days: от 1 до 90")
    counts = refresh(config()["channels"], args.days)
    print(json.dumps(counts, ensure_ascii=False, indent=2))
    return 0 if any(item["posts"] for item in counts.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
