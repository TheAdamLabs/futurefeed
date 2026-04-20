"""
preprocess.py -- Load feed CSV(s), deduplicate by GUID, and bucket by time.

Supports two modes:
  - Single feed:  load_feed(path)   -- one CSV file
  - Combined:     load_feeds(dir)   -- all CSVs in a directory, merged & deduped

Each post dict contains:
    guid, title, link, pub_date (datetime), author, text, categories (list[str]), blog

Output shape:
    {
        "feed_slug": str,
        "bucket_size": "day" | "week",
        "buckets": {
            "2026-04-07": [post, ...],   # ISO date of bucket start (Monday for weeks)
            ...
        },
        "total_posts": int,
    }
"""

import csv
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dateutil import parser as dateutil_parser


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _parse_date(raw: str) -> datetime:
    dt = dateutil_parser.parse(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _bucket_key(dt: datetime, bucket_size: str) -> str:
    if bucket_size == "day":
        return dt.date().isoformat()
    monday = dt.date() - timedelta(days=dt.weekday())
    return monday.isoformat()


def _parse_row(row: dict) -> dict | None:
    """Parse a CSV row into a post dict. Returns None if date is unparseable."""
    try:
        pub_date = _parse_date(row["pub_date"])
    except Exception:
        return None

    title = row.get("title", "").strip()
    description = row.get("description", "").strip()
    text = " ".join(filter(None, [title, description]))

    raw_cats = row.get("categories", "") or ""
    categories = [c.strip() for c in raw_cats.split(",") if c.strip()]

    return {
        "guid": row.get("guid", "").strip(),
        "title": title,
        "link": row.get("link", "").strip(),
        "pub_date": pub_date,
        "author": row.get("author", "").strip(),
        "text": text,
        "categories": categories,
        "blog": row.get("blog", "").strip(),
    }


def _bucket(posts: list[dict], bucket_size: str) -> dict:
    buckets: dict[str, list] = defaultdict(list)
    for post in posts:
        key = _bucket_key(post["pub_date"], bucket_size)
        buckets[key].append(post)
    return dict(sorted(buckets.items()))


def load_feed(path: str | Path, bucket_size: str | None = None) -> dict:
    """
    Load a single feed CSV, deduplicate by GUID, and bucket by time.

    Args:
        path:        path to the feed CSV
        bucket_size: "day", "week", or None (auto: day if span < 60d, else week)
    """
    path = Path(path)
    feed_slug = _slugify(path.stem)

    seen_guids: set[str] = set()
    posts = []

    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            guid = row.get("guid", "").strip()
            if guid in seen_guids:
                continue
            post = _parse_row(row)
            if post is None:
                continue
            seen_guids.add(guid)
            posts.append(post)

    if not posts:
        raise ValueError(f"No parseable posts found in {path}")

    posts.sort(key=lambda p: p["pub_date"])

    if bucket_size is None:
        span_days = (posts[-1]["pub_date"] - posts[0]["pub_date"]).days
        bucket_size = "day" if span_days < 60 else "week"

    return {
        "feed_slug": feed_slug,
        "bucket_size": bucket_size,
        "buckets": _bucket(posts, bucket_size),
        "total_posts": len(posts),
    }


def load_feeds(directory: str | Path, bucket_size: str | None = None) -> dict:
    """
    Load all CSV files in a directory, deduplicate by GUID globally, and bucket.

    Args:
        directory:   directory containing feed CSVs
        bucket_size: "day", "week", or None (auto-detect from combined span)
    """
    directory = Path(directory)
    csv_files = sorted(directory.glob("*.csv"))
    if not csv_files:
        raise ValueError(f"No CSV files found in {directory}")

    seen_guids: set[str] = set()
    posts = []

    for csv_path in csv_files:
        with open(csv_path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                guid = row.get("guid", "").strip()
                if guid in seen_guids:
                    continue
                post = _parse_row(row)
                if post is None:
                    continue
                seen_guids.add(guid)
                posts.append(post)

    if not posts:
        raise ValueError(f"No parseable posts found in {directory}")

    posts.sort(key=lambda p: p["pub_date"])

    if bucket_size is None:
        span_days = (posts[-1]["pub_date"] - posts[0]["pub_date"]).days
        bucket_size = "day" if span_days < 60 else "week"

    return {
        "feed_slug": "combined",
        "bucket_size": bucket_size,
        "buckets": _bucket(posts, bucket_size),
        "total_posts": len(posts),
    }


def bucket_summary(feed_data: dict) -> str:
    lines = [
        f"Feed: {feed_data['feed_slug']}",
        f"Bucket size: {feed_data['bucket_size']}",
        f"Total unique posts: {feed_data['total_posts']}",
        f"Buckets: {len(feed_data['buckets'])}",
        "",
    ]
    for key, posts in feed_data["buckets"].items():
        blogs = set(p["blog"] for p in posts)
        blog_hint = f"  [{', '.join(sorted(blogs)[:3])}]" if blogs else ""
        lines.append(f"  {key}: {len(posts):>3} posts{blog_hint}")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and Path(sys.argv[1]).is_dir():
        data = load_feeds(sys.argv[1])
    else:
        path = sys.argv[1] if len(sys.argv) > 1 else "feeds/aws_news.csv"
        data = load_feed(path)

    print(bucket_summary(data))
