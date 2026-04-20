"""
AWS Blog RSS Scraper
Fetches ~1 year of posts from multiple AWS blog RSS feeds via WordPress pagination.
Output: aws_blog_rss_lastyear.csv
"""

import urllib.request
import xml.etree.ElementTree as ET
import csv
import re
import html
from datetime import datetime, timezone

CUTOFF = datetime(2025, 4, 1, tzinfo=timezone.utc)

BLOGS = [
    ("AWS News",        "https://aws.amazon.com/blogs/aws/feed/"),
    ("Machine Learning","https://aws.amazon.com/blogs/machine-learning/feed/"),
    ("Security",        "https://aws.amazon.com/blogs/security/feed/"),
    ("Big Data",        "https://aws.amazon.com/blogs/big-data/feed/"),
    ("Compute",         "https://aws.amazon.com/blogs/compute/feed/"),
    ("Database",        "https://aws.amazon.com/blogs/database/feed/"),
    ("DevOps",          "https://aws.amazon.com/blogs/devops/feed/"),
    ("Containers",      "https://aws.amazon.com/blogs/containers/feed/"),
    ("Storage",         "https://aws.amazon.com/blogs/storage/feed/"),
    ("Networking",      "https://aws.amazon.com/blogs/networking-and-content-delivery/feed/"),
    ("Open Source",     "https://aws.amazon.com/blogs/opensource/feed/"),
    ("Developer",       "https://aws.amazon.com/blogs/developer/feed/"),
    ("Architecture",    "https://aws.amazon.com/blogs/architecture/feed/"),
    ("Infrastructure",  "https://aws.amazon.com/blogs/infrastructure-and-automation/feed/"),
    ("Management",      "https://aws.amazon.com/blogs/mt/feed/"),
    ("What's New",      "https://aws.amazon.com/about-aws/whats-new/recent/feed/"),
]

FIELDNAMES = ["blog", "title", "link", "pub_date", "author", "description", "categories", "guid"]
OUTPUT_FILE = "aws_blog_rss_lastyear.csv"
MAX_PAGES = 40

def strip_tags(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()

def parse_date(s):
    for fmt in ["%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S +0000", "%a, %d %b %Y %H:%M:%S GMT"]:
        try:
            return datetime.strptime(s.strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None

def fetch_feed(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read()

def scrape_blog(blog_name, base_url):
    rows = []
    for page in range(1, MAX_PAGES + 1):
        url = f"{base_url}?paged={page}" if page > 1 else base_url
        try:
            data = fetch_feed(url)
            root = ET.fromstring(data)
            channel = root.find("channel")
            items = channel.findall("item")
            if not items:
                break
            reached_cutoff = False
            for item in items:
                pub_date_str = item.findtext("pubDate", "").strip()
                pub_date = parse_date(pub_date_str)
                if pub_date and pub_date < CUTOFF:
                    reached_cutoff = True
                    continue
                cats = [c.text for c in item.findall("category") if c.text]
                rows.append({
                    "blog": blog_name,
                    "title": item.findtext("title", "").strip(),
                    "link": item.findtext("link", "").strip(),
                    "pub_date": pub_date_str,
                    "author": item.findtext("{http://purl.org/dc/elements/1.1/}creator", "").strip(),
                    "description": strip_tags(item.findtext("description", ""))[:500],
                    "categories": ", ".join(cats),
                    "guid": item.findtext("guid", "").strip(),
                })
            if reached_cutoff or len(items) < 10:
                break
        except Exception as e:
            print(f"  [{blog_name}] page {page} error: {e}")
            break
    return rows

def main():
    all_rows = []
    for blog_name, base_url in BLOGS:
        rows = scrape_blog(blog_name, base_url)
        print(f"  {blog_name}: {len(rows)} items")
        all_rows.extend(rows)

    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(all_rows)

    print(f"\nDone. {len(all_rows)} total rows saved to '{OUTPUT_FILE}'")

if __name__ == "__main__":
    main()
