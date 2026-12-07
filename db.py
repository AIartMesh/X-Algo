import csv
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DATA_DIR = Path("data")
DB_PATH = DATA_DIR / "x_growth.db"
CSV_EXPORT_PATH = DATA_DIR / "viral_posts_export.csv"

DEFAULT_NICHES = [
    (
        "ai-workflows",
        '("AI tool" OR "AI workflow" OR "local LLM" OR "prompt") min_faves:300 -filter:replies lang:en',
        "LocalLLaMA,artificial,ChatGPT",
        "AI tools",
    ),
    (
        "visual-storytelling",
        '("animation" OR "filmmaking" OR "cinematography" OR "short film") min_faves:400 -filter:replies lang:en',
        "animation,Filmmakers,CineShots",
        "animation filmmaking",
    ),
    (
        "human-psychology",
        '("psychology" OR "human behavior" OR "cognitive bias" OR "habit") min_faves:500 -filter:replies lang:en',
        "psychology,socialskills,DecidingToBeBetter",
        "psychology behavior",
    ),
    (
        "wild-history-facts",
        '("history" OR "nobody talks about" OR "in 19" OR "weird fact") min_faves:500 -filter:replies lang:en',
        "todayilearned,Damnthatsinteresting,history",
        "interesting facts history",
    ),
    (
        "tech-teardowns",
        '("startup" OR "built this" OR "indie hacker" OR "launched") min_faves:300 -filter:replies lang:en',
        "SideProject,Entrepreneur,technology",
        "tech startups",
    ),
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS niche_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                x_query TEXT NOT NULL,
                subreddits TEXT NOT NULL DEFAULT '',
                rss_query TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS viral_posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                niche_name TEXT NOT NULL,
                post_id TEXT UNIQUE NOT NULL,
                post_url TEXT NOT NULL,
                author_handle TEXT DEFAULT '',
                author_followers INTEGER DEFAULT 0,
                text TEXT NOT NULL,
                media_type TEXT DEFAULT 'none',
                likes INTEGER DEFAULT 0,
                replies INTEGER DEFAULT 0,
                quotes INTEGER DEFAULT 0,
                reposts INTEGER DEFAULT 0,
                views INTEGER DEFAULT 0,
                outlier_ratio REAL DEFAULT 0.0,
                eng_rate REAL DEFAULT 0.0,
                source TEXT NOT NULL,
                created_at TEXT DEFAULT '',
                fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS upstream_trends (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                niche_name TEXT NOT NULL,
                source TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT UNIQUE NOT NULL,
                score INTEGER DEFAULT 0,
                comments INTEGER DEFAULT 0,
                fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS drafts_and_replies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                input_summary TEXT NOT NULL,
                output_text TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS live_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                niche_name TEXT NOT NULL,
                views INTEGER DEFAULT 0,
                replies INTEGER DEFAULT 0,
                quotes INTEGER DEFAULT 0,
                follows INTEGER DEFAULT 0,
                notes TEXT DEFAULT '',
                logged_at TEXT NOT NULL
            );
            """
        )


def seed_default_niches() -> int:
    added = 0
    with get_conn() as conn:
        for name, x_query, subs, rss_q in DEFAULT_NICHES:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO niche_candidates (name, x_query, subreddits, rss_query, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (name, x_query, subs, rss_q, _utc_now()),
            )
            added += cur.rowcount
    return added


def add_niche(name: str, x_query: str, subreddits: str = "", rss_query: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO niche_candidates (name, x_query, subreddits, rss_query, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                x_query = excluded.x_query,
                subreddits = excluded.subreddits,
                rss_query = excluded.rss_query
            """,
            (name.strip().lower(), x_query.strip(), subreddits.strip(), rss_query.strip() or name, _utc_now()),
        )


def remove_niche(name: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM niche_candidates WHERE name = ?", (name.strip().lower(),))
        return cur.rowcount > 0


def list_niches() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM niche_candidates ORDER BY name").fetchall()
        return [dict(r) for r in rows]


def compute_metrics(likes: int, replies: int, quotes: int, reposts: int, views: int, followers: int) -> tuple[float, float]:
    # Mirrors Phoenix emphasis on replies & quotes over passive likes
    weighted_eng = (likes * 1.0) + (reposts * 1.5) + (replies * 5.0) + (quotes * 5.0)
    outlier_ratio = round(weighted_eng / max(followers, 100), 2) if followers > 0 else round(weighted_eng / 1000.0, 2)
    eng_rate = round((weighted_eng / views) * 100.0, 2) if views > 0 else 0.0
    return outlier_ratio, eng_rate


def save_viral_post(post: dict[str, Any]) -> bool:
    outlier, eng_rate = compute_metrics(
        int(post.get("likes", 0)),
        int(post.get("replies", 0)),
        int(post.get("quotes", 0)),
        int(post.get("reposts", 0)),
        int(post.get("views", 0)),
        int(post.get("author_followers", 0)),
    )
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT OR REPLACE INTO viral_posts (
                niche_name, post_id, post_url, author_handle, author_followers,
                text, media_type, likes, replies, quotes, reposts, views,
                outlier_ratio, eng_rate, source, created_at, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                post["niche_name"],
                str(post["post_id"]),
                post["post_url"],
                post.get("author_handle", ""),
                int(post.get("author_followers", 0)),
                post["text"][:1000],
                post.get("media_type", "none"),
                int(post.get("likes", 0)),
                int(post.get("replies", 0)),
                int(post.get("quotes", 0)),
                int(post.get("reposts", 0)),
                int(post.get("views", 0)),
                outlier,
                eng_rate,
                post.get("source", "xflux"),
                post.get("created_at", ""),
                _utc_now(),
            ),
        )
        return cur.rowcount > 0


def save_upstream_trend(niche_name: str, source: str, title: str, url: str, score: int, comments: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO upstream_trends (niche_name, source, title, url, score, comments, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (niche_name, source, title[:300], url, int(score), int(comments), _utc_now()),
        )
        return cur.rowcount > 0


def save_generation(kind: str, input_summary: str, output_text: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO drafts_and_replies (kind, input_summary, output_text, created_at) VALUES (?, ?, ?, ?)",
            (kind, input_summary[:500], output_text, _utc_now()),
        )


def log_live_result(niche_name: str, views: int, replies: int, quotes: int, follows: int, notes: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO live_results (niche_name, views, replies, quotes, follows, notes, logged_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (niche_name.strip().lower(), views, replies, quotes, follows, notes, _utc_now()),
        )


def build_niche_report() -> str:
    niches = list_niches()
    if not niches:
        return "No niches tracked yet. Run /seed_niches or /add_niche first."

    lines = ["NICHE EVALUATION SCORECARD", "=" * 28]
    ranked = []

    with get_conn() as conn:
        for n in niches:
            name = n["name"]
            vp = conn.execute(
                """
                SELECT COUNT(*) as cnt,
                       AVG(outlier_ratio) as avg_outlier,
                       SUM(CASE WHEN author_followers > 0 AND author_followers <= 10000 THEN 1 ELSE 0 END) as small_acct_hits,
                       SUM(CASE WHEN media_type != 'none' THEN 1 ELSE 0 END) as media_hits,
                       AVG(replies + quotes) as avg_conv
                FROM viral_posts WHERE niche_name = ?
                """,
                (name,),
            ).fetchone()

            tr = conn.execute(
                "SELECT COUNT(*) as cnt, AVG(score) as avg_score FROM upstream_trends WHERE niche_name = ?",
                (name,),
            ).fetchone()

            lr = conn.execute(
                """
                SELECT COUNT(*) as posts, COALESCE(SUM(views), 0) as views,
                       COALESCE(SUM(replies + quotes), 0) as conv,
                       COALESCE(SUM(follows), 0) as follows
                FROM live_results WHERE niche_name = ?
                """,
                (name,),
            ).fetchone()

            vp_cnt = vp["cnt"] or 0
            avg_outlier = round(vp["avg_outlier"] or 0.0, 2)
            small_hits = vp["small_acct_hits"] or 0
            media_pct = round(((vp["media_hits"] or 0) / vp_cnt) * 100) if vp_cnt else 0
            avg_conv = round(vp["avg_conv"] or 0.0, 1)
            tr_cnt = tr["cnt"] or 0

            # Composite score: favors small-account outliers, conversation pull, and steady upstream supply
            score = round((avg_outlier * 2.0) + (small_hits * 1.5) + min(tr_cnt, 30) * 0.4 + (avg_conv * 0.1), 2)

            live_str = "No live tests logged yet"
            if lr["posts"]:
                fpk = round((lr["follows"] / max(lr["views"], 1)) * 1000, 2)
                conv_rate = round((lr["conv"] / max(lr["views"], 1)) * 100, 2)
                live_str = f"{lr['posts']} posts | {lr['views']} views | {fpk} follows/1K | {conv_rate}% reply+quote"

            ranked.append(
                (
                    score,
                    f"\n[{name}] (Score: {score})\n"
                    f"• X Viral Posts Saved: {vp_cnt} (Small <10K hits: {small_hits})\n"
                    f"• Avg Outlier Ratio: {avg_outlier} | Avg Replies+Quotes: {avg_conv}\n"
                    f"• Media Posts: {media_pct}% | Upstream Trends Found: {tr_cnt}\n"
                    f"• Live Proof: {live_str}",
                )
            )

        ranked.sort(key=lambda x: x[0], reverse=True)
        for idx, (_, block) in enumerate(ranked, start=1):
            lines.append(f"\n#{idx}{block}")

        top_posts = conn.execute(
            """
            SELECT niche_name, author_handle, author_followers, outlier_ratio, likes, replies, post_url
            FROM viral_posts
            ORDER BY outlier_ratio DESC LIMIT 5
            """
        ).fetchall()

        if top_posts:
            lines.append("\n\nTOP 5 OUTLIER POSTS OVERALL")
            for p in top_posts:
                lines.append(
                    f"- [{p['niche_name']}] @{p['author_handle']} ({p['author_followers']} flw) "
                    f"| Outlier {p['outlier_ratio']} | {p['likes']}L/{p['replies']}R\n  {p['post_url']}"
                )

    return "\n".join(lines)


def export_viral_csv() -> Path | None:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM viral_posts ORDER BY niche_name, outlier_ratio DESC").fetchall()
        if not rows:
            return None
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(CSV_EXPORT_PATH, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(rows[0].keys())
            for r in rows:
                writer.writerow(list(r))
    return CSV_EXPORT_PATH
