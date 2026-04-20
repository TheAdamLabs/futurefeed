/**
 * AWS Blog RSS Scraper (Node.js)
 * Fetches ~1 year of posts from multiple AWS blog RSS feeds via WordPress pagination.
 * Output: aws_blog_rss_lastyear.csv
 *
 * Requirements: Node.js >= 18 (uses built-in fetch)
 * No external dependencies needed.
 *
 * Run: node aws_rss_scraper.js
 */

const https = require("https");
const fs = require("fs");
const { parseStringPromise } = require("xml2js").Parser
  ? require("xml2js")
  : { parseStringPromise: null };

// ─── Config ──────────────────────────────────────────────────────────────────

const CUTOFF = new Date("2025-04-01T00:00:00Z");
const MAX_PAGES = 40;
const OUTPUT_FILE = "aws_blog_rss_lastyear.csv";

const BLOGS = [
  ["AWS News",        "https://aws.amazon.com/blogs/aws/feed/"],
  ["Machine Learning","https://aws.amazon.com/blogs/machine-learning/feed/"],
  ["Security",        "https://aws.amazon.com/blogs/security/feed/"],
  ["Big Data",        "https://aws.amazon.com/blogs/big-data/feed/"],
  ["Compute",         "https://aws.amazon.com/blogs/compute/feed/"],
  ["Database",        "https://aws.amazon.com/blogs/database/feed/"],
  ["DevOps",          "https://aws.amazon.com/blogs/devops/feed/"],
  ["Containers",      "https://aws.amazon.com/blogs/containers/feed/"],
  ["Storage",         "https://aws.amazon.com/blogs/storage/feed/"],
  ["Networking",      "https://aws.amazon.com/blogs/networking-and-content-delivery/feed/"],
  ["Open Source",     "https://aws.amazon.com/blogs/opensource/feed/"],
  ["Developer",       "https://aws.amazon.com/blogs/developer/feed/"],
  ["Architecture",    "https://aws.amazon.com/blogs/architecture/feed/"],
  ["Infrastructure",  "https://aws.amazon.com/blogs/infrastructure-and-automation/feed/"],
  ["Management",      "https://aws.amazon.com/blogs/mt/feed/"],
  ["What's New",      "https://aws.amazon.com/about-aws/whats-new/recent/feed/"],
];

// ─── Helpers ─────────────────────────────────────────────────────────────────

function stripTags(str = "") {
  return str.replace(/<[^>]+>/g, "").replace(/&amp;/g, "&").replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#039;/g, "'").trim();
}

function escapeCsv(val = "") {
  const s = String(val).replace(/"/g, '""');
  return /[",\n\r]/.test(s) ? `"${s}"` : s;
}

function fetchUrl(url) {
  return new Promise((resolve, reject) => {
    https.get(url, { headers: { "User-Agent": "Mozilla/5.0" } }, (res) => {
      if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) {
        return fetchUrl(res.headers.location).then(resolve).catch(reject);
      }
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => resolve(Buffer.concat(chunks).toString("utf-8")));
      res.on("error", reject);
    }).on("error", reject);
  });
}

// Minimal XML parser — extracts <item> blocks with regex (no deps needed)
function parseItems(xml) {
  const items = [];
  const itemRegex = /<item>([\s\S]*?)<\/item>/g;
  let match;
  while ((match = itemRegex.exec(xml)) !== null) {
    const block = match[1];
    const get = (tag) => {
      const m = block.match(new RegExp(`<${tag}[^>]*><!\\[CDATA\\[([\\s\\S]*?)\\]\\]><\\/${tag}>|<${tag}[^>]*>([^<]*)<\\/${tag}>`));
      return m ? (m[1] !== undefined ? m[1] : m[2] || "") : "";
    };
    const cats = [...block.matchAll(/<category[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?<\/category>/g)].map(m => m[1].trim());
    items.push({
      title: get("title").trim(),
      link: get("link").trim(),
      pubDate: get("pubDate").trim(),
      author: (get("dc:creator") || get("creator")).trim(),
      description: stripTags(get("description")).slice(0, 500),
      categories: cats.join(", "),
      guid: get("guid").trim(),
    });
  }
  return items;
}

async function scrapeBlog(blogName, baseUrl) {
  const rows = [];
  for (let page = 1; page <= MAX_PAGES; page++) {
    const url = page === 1 ? baseUrl : `${baseUrl}?paged=${page}`;
    let xml;
    try {
      xml = await fetchUrl(url);
    } catch (e) {
      console.log(`  [${blogName}] page ${page} fetch error: ${e.message}`);
      break;
    }
    const items = parseItems(xml);
    if (!items.length) break;
    let reachedCutoff = false;
    for (const item of items) {
      const d = new Date(item.pubDate);
      if (!isNaN(d) && d < CUTOFF) { reachedCutoff = true; continue; }
      rows.push({ blog: blogName, ...item });
    }
    if (reachedCutoff || items.length < 10) break;
  }
  return rows;
}

// ─── Main ─────────────────────────────────────────────────────────────────────

async function main() {
  const FIELDS = ["blog", "title", "link", "pubDate", "author", "description", "categories", "guid"];
  const lines = [FIELDS.join(",")];
  let total = 0;

  for (const [name, url] of BLOGS) {
    const rows = await scrapeBlog(name, url);
    console.log(`  ${name}: ${rows.length} items`);
    for (const row of rows) {
      lines.push(FIELDS.map((f) => escapeCsv(row[f] || "")).join(","));
    }
    total += rows.length;
  }

  fs.writeFileSync(OUTPUT_FILE, lines.join("\n"), "utf-8");
  console.log(`\nDone. ${total} total rows saved to '${OUTPUT_FILE}'`);
}

main().catch(console.error);
