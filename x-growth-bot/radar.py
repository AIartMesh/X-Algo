import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote_plus

import httpx

import db

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; XGrowthRadarBot/1.0; +https://t.me)"}


async def fetch_x_oembed(url: str) -> str:
    """Fetch public tweet text & author via X's free oEmbed endpoint (no API key needed)."""
    endpoint = f"https://publish.x.com/oembed?url={quote_plus(url)}&omit_script=true"
    async with httpx.AsyncClient(timeout=15.0, headers=HEADERS) as client:
        resp = await client.get(endpoint)
        resp.raise_for_status()
        data = resp.json()
    html = data.get("html", "")
    author = data.get("author_name", "Unknown")
    # Strip HTML tags cleanly
    clean_text = re.sub(r"<br\s*/?>", "\n", html)
    clean_text = re.sub(r"<[^>]+>", "", clean_text)
    clean_text = re.sub(r"\s+\n", "\n", clean_text).strip()
    return f"Author: {author}\nPost:\n{clean_text}"


async def fetch_xflux_search(niche_name: str, query: str, api_key: str) -> list[dict[str, Any]]:
    """Query XFlux free tier (1,000 calls/month, no card) for viral X posts."""
    if not api_key:
        return []
    url = "https://www.xfluxapi.com/api/v1/search"
    headers = {"Authorization": f"Bearer {api_key}", **HEADERS}
    saved = []

    async with httpx.AsyncClient(timeout=20.0, headers=headers) as client:
        resp = await client.get(url, params={"q": query, "count": 20})
        if resp.status_code != 200:
            return []
        payload = resp.json()

    items = payload.get("tweets") or payload.get("data") or payload.get("results") or []
    if not isinstance(items, list):
        return []

    for item in items:
        post_id = str(item.get("id") or item.get("tweet_id") or "")
        text = item.get("text") or item.get("full_text") or ""
        if not post_id or not text:
            continue

        author = item.get("author") or item.get("user") or {}
        handle = author.get("username") or author.get("screen_name") or item.get("username") or "unknown"
        followers = int(author.get("followers_count") or author.get("followers") or item.get("author_followers") or 0)

        metrics = item.get("public_metrics") or item.get("metrics") or item
        likes = int(metrics.get("like_count") or metrics.get("likes") or metrics.get("favorite_count") or 0)
        replies = int(metrics.get("reply_count") or metrics.get("replies") or 0)
        quotes = int(metrics.get("quote_count") or metrics.get("quotes") or 0)
        reposts = int(metrics.get("retweet_count") or metrics.get("reposts") or 0)
        views = int(metrics.get("impression_count") or metrics.get("views") or 0)

        media = item.get("media") or item.get("attachments") or []
        media_type = "none"
        if isinstance(media, list) and media:
            first = media[0]
            media_type = first.get("type", "media") if isinstance(first, dict) else "media"
        elif isinstance(media, dict) and media:
            media_type = "media"

        record = {
            "niche_name": niche_name,
            "post_id": post_id,
            "post_url": item.get("url") or f"https://x.com/{handle}/status/{post_id}",
            "author_handle": handle,
            "author_followers": followers,
            "text": text,
            "media_type": media_type,
            "likes": likes,
            "replies": replies,
            "quotes": quotes,
            "reposts": reposts,
            "views": views,
            "source": "xflux",
            "created_at": item.get("created_at", ""),
        }
        db.save_viral_post(record)
        saved.append(record)

    return saved


async def fetch_reddit_rising(niche_name: str, subreddits_csv: str, limit: int = 5) -> list[dict[str, Any]]:
    """Fetch fast-rising English posts from niche subreddits before they peak on X."""
    subs = [s.strip() for s in subreddits_csv.split(",") if s.strip()]
    found = []
    async with httpx.AsyncClient(timeout=15.0, headers=HEADERS, follow_redirects=True) as client:
        for sub in subs[:3]:
            try:
                resp = await client.get(f"https://www.reddit.com/r/{sub}/rising.json?limit={limit}")
                if resp.status_code != 200:
                    continue
                children = resp.json().get("data", {}).get("children", [])
                for c in children:
                    d = c.get("data", {})
                    if d.get("stickied") or d.get("over_18"):
                        continue
                    title = d.get("title", "").strip()
                    permalink = f"https://reddit.com{d.get('permalink', '')}"
                    score = int(d.get("score", 0))
                    comments = int(d.get("num_comments", 0))
                    if title and (score >= 15 or comments >= 8):
                        is_new = db.save_upstream_trend(niche_name, f"r/{sub}", title, permalink, score, comments)
                        if is_new:
                            found.append({"niche": niche_name, "source": f"r/{sub}", "title": title, "url": permalink, "score": score, "comments": comments})
            except Exception:
                continue
    return found


async def fetch_google_trends(geo: str = "US", limit: int = 8) -> list[dict[str, Any]]:
    """Fetch live Google Trends RSS spikes (free, no key)."""
    found = []
    try:
        async with httpx.AsyncClient(timeout=15.0, headers=HEADERS) as client:
            resp = await client.get(f"https://trends.google.com/trending/rss?geo={geo}")
            if resp.status_code != 200:
                return []
        root = ET.fromstring(resp.text)
        for item in root.findall(".//item")[:limit]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if title and link:
                is_new = db.save_upstream_trend("general-trends", f"GoogleTrends-{geo}", title, link, 100, 0)
                if is_new:
                    found.append({"niche": "general-trends", "source": f"Trends-{geo}", "title": title, "url": link, "score": 100})
    except Exception:
        pass
    return found


async def fetch_hacker_news(niche_name: str = "tech-teardowns", limit: int = 6) -> list[dict[str, Any]]:
    """Fetch rising Hacker News stories for tech/AI niches."""
    found = []
    try:
        async with httpx.AsyncClient(timeout=15.0, headers=HEADERS) as client:
            ids = (await client.get("https://hacker-news.firebaseio.com/v0/topstories.json")).json()[:limit]
            for sid in ids:
                item = (await client.get(f"https://hacker-news.firebaseio.com/v0/item/{sid}.json")).json()
                if not item or not item.get("title"):
                    continue
                score = int(item.get("score", 0))
                comments = int(item.get("descendants", 0))
                url = item.get("url") or f"https://news.ycombinator.com/item?id={sid}"
                if score >= 80:
                    is_new = db.save_upstream_trend(niche_name, "HackerNews", item["title"], url, score, comments)
                    if is_new:
                        found.append({"niche": niche_name, "source": "HN", "title": item["title"], "url": url, "score": score, "comments": comments})
    except Exception:
        pass
    return found


async def run_full_scan(xflux_key: str = "") -> tuple[str, int]:
    """Execute Stage 0 Radar across all tracked candidate niches and store everything in SQLite."""
    niches = db.list_niches()
    if not niches:
        return "No niches configured. Run /seed_niches first.", 0

    total_x = 0
    new_trends: list[dict[str, Any]] = []

    for n in niches:
        if xflux_key:
            x_hits = await fetch_xflux_search(n["name"], n["x_query"], xflux_key)
            total_x += len(x_hits)
        if n["subreddits"]:
            r_hits = await fetch_reddit_rising(n["name"], n["subreddits"])
            new_trends.extend(r_hits)

    new_trends.extend(await fetch_google_trends("US", limit=6))
    if any(n["name"] in ("tech-teardowns", "ai-workflows") for n in niches):
        new_trends.extend(await fetch_hacker_news("tech-teardowns", limit=5))

    lines = [
        "STAGE 0 RADAR SCAN COMPLETE",
        f"• XFlux viral posts saved/updated: {total_x}" + ("" if xflux_key else " (set XFLUX_API_KEY to enable direct X search)"),
        f"• New upstream spikes found: {len(new_trends)}",
    ]

    if new_trends:
        lines.append("\nTOP FRESH SPIKES TO SPIN:")
        for t in new_trends[:10]:
            lines.append(f"- [{t['niche']} | {t['source']}] {t['title']}\n  {t['url']}")

    return "\n".join(lines), total_x + len(new_trends)
