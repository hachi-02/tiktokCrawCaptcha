"""SQLite persistence layer (8 tables, WAL mode) for TikTok Food KOL system."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from regions import VN_TZ, get_region_label
BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "kol_food.db"
DEFAULT_CAPTCHA_DB_PATH = BASE_DIR / "data" / "captcha_screen.db"

DEFAULT_SETTINGS: dict[str, str] = {
    "auto_crawl_enabled": "false",
    "auto_crawl_time": "08:00",
    "auto_crawl_mode": "demo",
    "min_followers": "10000",
    "smtp_host": os.getenv("SMTP_HOST", "smtp.gmail.com"),
    "smtp_port": os.getenv("SMTP_PORT", "587"),
    "smtp_sender_email": os.getenv("SMTP_SENDER_EMAIL", ""),
    "smtp_app_password": os.getenv("SMTP_APP_PASSWORD", ""),
    "report_recipient_email": os.getenv("REPORT_RECIPIENT_EMAIL", ""),
    "last_auto_run_date": "",
    "last_report_at": "",
    "discovery_cursor_offset": "0",
}


def resolve_db_path(db_path: str | Path | None = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    env_path = os.getenv("KOL_DB_PATH")
    return Path(env_path) if env_path else DEFAULT_DB_PATH


@contextmanager
def get_conn(db_path: str | Path | None = None):
    path = resolve_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | Path | None = None) -> None:
    """Create all 8 tables and seed default settings if missing."""
    with get_conn(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS kols (
                username TEXT PRIMARY KEY,
                sec_uid TEXT DEFAULT '',
                nickname TEXT NOT NULL,
                bio TEXT DEFAULT '',
                avatar_url TEXT DEFAULT '',
                profile_url TEXT DEFAULT '',
                region TEXT DEFAULT 'nationwide',
                sub_niche TEXT DEFAULT 'Food Review',
                contact_info TEXT DEFAULT '',
                follower_count INTEGER DEFAULT 0,
                heart_count INTEGER DEFAULT 0,
                video_count INTEGER DEFAULT 0,
                avg_views INTEGER DEFAULT 0,
                avg_interactions INTEGER DEFAULT 0,
                engagement_rate REAL DEFAULT 0.0,
                posts_per_week REAL DEFAULT 0.0,
                is_food_kol INTEGER DEFAULT 1,
                trust_score REAL DEFAULT 12.5,
                engagement_score REAL DEFAULT 0.0,
                popularity_score REAL DEFAULT 0.0,
                follower_score REAL DEFAULT 0.0,
                frequency_score REAL DEFAULT 0.0,
                total_score REAL DEFAULT 0.0,
                positive_pct REAL DEFAULT 0.0,
                neutral_pct REAL DEFAULT 0.0,
                negative_pct REAL DEFAULT 0.0,
                analyzed_comments_count INTEGER DEFAULT 0,
                tier TEXT DEFAULT 'C',
                follower_tier TEXT DEFAULT '10k-50k',
                growth_level TEXT DEFAULT 'Mới theo dõi',
                ai_reason TEXT DEFAULT '',
                is_auto_tracked INTEGER DEFAULT 0,
                source_mode TEXT DEFAULT 'demo',
                created_at TEXT NOT NULL,
                last_crawled_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS kol_videos (
                video_id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                desc TEXT DEFAULT '',
                create_time INTEGER DEFAULT 0,
                views INTEGER DEFAULT 0,
                likes INTEGER DEFAULT 0,
                comments INTEGER DEFAULT 0,
                shares INTEGER DEFAULT 0,
                collects INTEGER DEFAULT 0,
                cover_url TEXT DEFAULT '',
                video_url TEXT DEFAULT '',
                crawled_at TEXT NOT NULL,
                FOREIGN KEY (username) REFERENCES kols(username) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS kol_comments (
                comment_id TEXT PRIMARY KEY,
                video_id TEXT DEFAULT '',
                username TEXT NOT NULL,
                author_name TEXT DEFAULT '',
                comment_text TEXT NOT NULL,
                digg_count INTEGER DEFAULT 0,
                sentiment TEXT NOT NULL,
                weight_score REAL DEFAULT 1.0,
                crawled_at TEXT NOT NULL,
                FOREIGN KEY (username) REFERENCES kols(username) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS kol_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_date TEXT NOT NULL,
                username TEXT NOT NULL,
                follower_count INTEGER DEFAULT 0,
                delta_followers INTEGER DEFAULT 0,
                delta_followers_pct REAL DEFAULT 0.0,
                engagement_rate REAL DEFAULT 0.0,
                delta_engagement REAL DEFAULT 0.0,
                videos_yesterday_count INTEGER DEFAULT 0,
                videos_yesterday_views INTEGER DEFAULT 0,
                videos_yesterday_json TEXT DEFAULT '[]',
                growth_level TEXT DEFAULT 'Mới theo dõi',
                created_at TEXT NOT NULL,
                UNIQUE(username, snapshot_date),
                FOREIGN KEY (username) REFERENCES kols(username) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS daily_reports (
                report_date TEXT PRIMARY KEY,
                subject TEXT DEFAULT '',
                recipient_email TEXT DEFAULT '',
                email_status TEXT DEFAULT 'pending',
                email_error TEXT DEFAULT '',
                summary_json TEXT DEFAULT '{}',
                html_body TEXT DEFAULT '',
                sent_at TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS error_notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_type TEXT NOT NULL,
                target_kol TEXT DEFAULT '',
                error_code TEXT NOT NULL,
                reason TEXT NOT NULL,
                retry_count INTEGER DEFAULT 3,
                is_read INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS crawl_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_type TEXT NOT NULL,
                region TEXT DEFAULT '',
                mode TEXT DEFAULT 'demo',
                status TEXT NOT NULL,
                summary TEXT DEFAULT '',
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_kols_region ON kols(region);
            CREATE INDEX IF NOT EXISTS idx_kols_tier ON kols(tier);
            CREATE INDEX IF NOT EXISTS idx_kol_videos_user_time ON kol_videos(username, create_time DESC);
            CREATE INDEX IF NOT EXISTS idx_kol_comments_user_digg ON kol_comments(username, digg_count DESC);
            CREATE INDEX IF NOT EXISTS idx_snapshots_date ON kol_snapshots(snapshot_date DESC, username);
            CREATE INDEX IF NOT EXISTS idx_err_unread ON error_notifications(is_read, id DESC);
            """
        )

        for key, val in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, val),
            )


def get_existing_usernames(db_path: str | Path | None = None) -> set[str]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT username FROM kols").fetchall()
        return {row["username"].lower() for row in rows}


def get_kol_by_username(username: str, db_path: str | Path | None = None) -> dict[str, Any] | None:
    clean = username.lstrip("@").strip().lower()
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM kols WHERE username = ?", (clean,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["region_label"] = get_region_label(item["region"])
        item["is_auto_tracked"] = bool(item["is_auto_tracked"])
        item["is_food_kol"] = bool(item["is_food_kol"])
        return item


def get_previous_snapshot(
    username: str,
    before_date: str,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Return the most recent snapshot strictly prior to before_date."""
    clean = username.lstrip("@").strip().lower()
    with get_conn(db_path) as conn:
        row = conn.execute(
            """
            SELECT * FROM kol_snapshots
            WHERE username = ? AND snapshot_date < ?
            ORDER BY snapshot_date DESC
            LIMIT 1
            """,
            (clean, before_date),
        ).fetchone()
        return dict(row) if row else None


def upsert_snapshot_in_conn(
    conn: sqlite3.Connection,
    username: str,
    snapshot_dict: dict[str, Any],
    now_iso: str,
) -> None:
    videos_json = snapshot_dict.get("videos_yesterday_json")
    if videos_json is None:
        videos_json = json.dumps(snapshot_dict.get("videos_yesterday", []), ensure_ascii=False)
    conn.execute(
        """
        INSERT INTO kol_snapshots (
            snapshot_date, username, follower_count,
            delta_followers, delta_followers_pct,
            engagement_rate, delta_engagement,
            videos_yesterday_count, videos_yesterday_views, videos_yesterday_json,
            growth_level, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(username, snapshot_date) DO UPDATE SET
            follower_count = excluded.follower_count,
            delta_followers = excluded.delta_followers,
            delta_followers_pct = excluded.delta_followers_pct,
            engagement_rate = excluded.engagement_rate,
            delta_engagement = excluded.delta_engagement,
            videos_yesterday_count = excluded.videos_yesterday_count,
            videos_yesterday_views = excluded.videos_yesterday_views,
            videos_yesterday_json = excluded.videos_yesterday_json,
            growth_level = excluded.growth_level,
            created_at = excluded.created_at
        """,
        (
            snapshot_dict["snapshot_date"],
            username,
            int(snapshot_dict.get("follower_count", 0)),
            int(snapshot_dict.get("delta_followers", 0)),
            float(snapshot_dict.get("delta_followers_pct", 0.0)),
            float(snapshot_dict.get("engagement_rate", 0.0)),
            float(snapshot_dict.get("delta_engagement", 0.0)),
            int(snapshot_dict.get("videos_yesterday_count", 0)),
            int(snapshot_dict.get("videos_yesterday_views", 0)),
            videos_json,
            snapshot_dict.get("growth_level", "Mới theo dõi"),
            snapshot_dict.get("created_at") or now_iso,
        ),
    )


def upsert_kol_bundle(
    kol_dict: dict[str, Any],
    videos_list: list[dict[str, Any]],
    comments_list: list[dict[str, Any]],
    snapshot_dict: dict[str, Any] | None = None,
    db_path: str | Path | None = None,
) -> None:
    """Upsert KOL profile, videos, audited comments, and optional daily snapshot."""
    now_iso = datetime.now(VN_TZ).isoformat()
    username = kol_dict["username"].lstrip("@").strip().lower()

    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO kols (
                username, sec_uid, nickname, bio, avatar_url, profile_url,
                region, sub_niche, contact_info,
                follower_count, heart_count, video_count,
                avg_views, avg_interactions, engagement_rate, posts_per_week,
                is_food_kol,
                trust_score, engagement_score, popularity_score, follower_score, frequency_score, total_score,
                positive_pct, neutral_pct, negative_pct, analyzed_comments_count,
                tier, follower_tier, growth_level, ai_reason,
                is_auto_tracked, source_mode, created_at, last_crawled_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?,
                ?,
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?
            )
            ON CONFLICT(username) DO UPDATE SET
                sec_uid = COALESCE(NULLIF(excluded.sec_uid, ''), kols.sec_uid),
                nickname = excluded.nickname,
                bio = excluded.bio,
                avatar_url = COALESCE(NULLIF(excluded.avatar_url, ''), kols.avatar_url),
                profile_url = excluded.profile_url,
                region = excluded.region,
                sub_niche = excluded.sub_niche,
                contact_info = excluded.contact_info,
                follower_count = excluded.follower_count,
                heart_count = excluded.heart_count,
                video_count = excluded.video_count,
                avg_views = excluded.avg_views,
                avg_interactions = excluded.avg_interactions,
                engagement_rate = excluded.engagement_rate,
                posts_per_week = excluded.posts_per_week,
                is_food_kol = excluded.is_food_kol,
                trust_score = excluded.trust_score,
                engagement_score = excluded.engagement_score,
                popularity_score = excluded.popularity_score,
                follower_score = excluded.follower_score,
                frequency_score = excluded.frequency_score,
                total_score = excluded.total_score,
                positive_pct = excluded.positive_pct,
                neutral_pct = excluded.neutral_pct,
                negative_pct = excluded.negative_pct,
                analyzed_comments_count = excluded.analyzed_comments_count,
                tier = excluded.tier,
                follower_tier = excluded.follower_tier,
                growth_level = excluded.growth_level,
                ai_reason = excluded.ai_reason,
                source_mode = excluded.source_mode,
                last_crawled_at = excluded.last_crawled_at
            """,
            (
                username,
                kol_dict.get("sec_uid", ""),
                kol_dict.get("nickname") or username,
                kol_dict.get("bio", ""),
                kol_dict.get("avatar_url", ""),
                kol_dict.get("profile_url") or f"https://www.tiktok.com/@{username}",
                kol_dict.get("region", "nationwide"),
                kol_dict.get("sub_niche", "Food Review"),
                kol_dict.get("contact_info", ""),
                int(kol_dict.get("follower_count", 0)),
                int(kol_dict.get("heart_count", 0)),
                int(kol_dict.get("video_count", 0)),
                int(kol_dict.get("avg_views", 0)),
                int(kol_dict.get("avg_interactions", 0)),
                float(kol_dict.get("engagement_rate", 0.0)),
                float(kol_dict.get("posts_per_week", 0.0)),
                1 if kol_dict.get("is_food_kol", True) else 0,
                float(kol_dict.get("trust_score", 12.5)),
                float(kol_dict.get("engagement_score", 0.0)),
                float(kol_dict.get("popularity_score", 0.0)),
                float(kol_dict.get("follower_score", 0.0)),
                float(kol_dict.get("frequency_score", 0.0)),
                float(kol_dict.get("total_score", 0.0)),
                float(kol_dict.get("positive_pct", 0.0)),
                float(kol_dict.get("neutral_pct", 0.0)),
                float(kol_dict.get("negative_pct", 0.0)),
                int(kol_dict.get("analyzed_comments_count", 0)),
                kol_dict.get("tier", "C"),
                kol_dict.get("follower_tier", "10k-50k"),
                kol_dict.get("growth_level", "Mới theo dõi"),
                kol_dict.get("ai_reason", ""),
                1 if kol_dict.get("is_auto_tracked", False) else 0,
                kol_dict.get("source_mode", "demo"),
                kol_dict.get("created_at") or now_iso,
                kol_dict.get("last_crawled_at") or now_iso,
            ),
        )

        for v in videos_list:
            vid = str(v.get("video_id") or "").strip()
            if not vid:
                continue
            conn.execute(
                """
                INSERT INTO kol_videos (
                    video_id, username, desc, create_time,
                    views, likes, comments, shares, collects,
                    cover_url, video_url, crawled_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(video_id) DO UPDATE SET
                    desc = excluded.desc,
                    create_time = excluded.create_time,
                    views = excluded.views,
                    likes = excluded.likes,
                    comments = excluded.comments,
                    shares = excluded.shares,
                    collects = excluded.collects,
                    cover_url = COALESCE(NULLIF(excluded.cover_url, ''), kol_videos.cover_url),
                    video_url = COALESCE(NULLIF(excluded.video_url, ''), kol_videos.video_url),
                    crawled_at = excluded.crawled_at
                """,
                (
                    vid,
                    username,
                    v.get("desc", ""),
                    int(v.get("create_time", 0)),
                    int(v.get("views", 0)),
                    int(v.get("likes", 0)),
                    int(v.get("comments", 0)),
                    int(v.get("shares", 0)),
                    int(v.get("collects", 0)),
                    v.get("cover_url", ""),
                    v.get("video_url") or f"https://www.tiktok.com/@{username}/video/{vid}",
                    now_iso,
                ),
            )

        if comments_list:
            conn.execute("DELETE FROM kol_comments WHERE username = ?", (username,))
            for c in comments_list:
                cid = str(c.get("comment_id") or "").strip()
                text = (c.get("comment_text") or "").strip()
                if not cid or not text:
                    continue
                conn.execute(
                    """
                    INSERT OR REPLACE INTO kol_comments (
                        comment_id, video_id, username, author_name,
                        comment_text, digg_count, sentiment, weight_score, crawled_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        str(c.get("video_id") or ""),
                        username,
                        c.get("author_name") or "Người xem",
                        text,
                        int(c.get("digg_count", 0)),
                        c.get("sentiment", "neutral"),
                        float(c.get("weight_score", 1.0)),
                        now_iso,
                    ),
                )

        if snapshot_dict is not None:
            upsert_snapshot_in_conn(conn, username, snapshot_dict, now_iso)


def list_kols(
    region: str | None = None,
    tier: str | None = None,
    follower_tier: str | None = None,
    search: str | None = None,
    tracked_only: bool = False,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if region and region != "all":
        clauses.append("k.region = ?")
        params.append(region)
    if tier and tier != "all":
        clauses.append("k.tier = ?")
        params.append(tier.upper())
    if follower_tier and follower_tier != "all":
        clauses.append("k.follower_tier = ?")
        params.append(follower_tier)
    if tracked_only:
        clauses.append("k.is_auto_tracked = 1")
    if search and search.strip():
        q = f"%{search.strip().lower()}%"
        clauses.append(
            "(LOWER(k.username) LIKE ? OR LOWER(k.nickname) LIKE ? OR LOWER(k.sub_niche) LIKE ? OR LOWER(k.bio) LIKE ?)"
        )
        params.extend([q, q, q, q])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    sql = f"""
        SELECT
            k.*,
            COALESCE(ls.delta_followers, 0) AS latest_delta_followers,
            COALESCE(ls.delta_followers_pct, 0.0) AS latest_delta_pct,
            COALESCE(ls.videos_yesterday_count, 0) AS latest_yesterday_videos,
            ls.snapshot_date AS latest_snapshot_date
        FROM kols k
        LEFT JOIN kol_snapshots ls
            ON ls.username = k.username
            AND ls.snapshot_date = (
                SELECT MAX(s2.snapshot_date)
                FROM kol_snapshots s2
                WHERE s2.username = k.username
            )
        {where_sql}
        ORDER BY
            CASE k.tier WHEN 'S' THEN 1 WHEN 'A' THEN 2 WHEN 'B' THEN 3 ELSE 4 END ASC,
            k.total_score DESC,
            k.follower_count DESC
    """

    with get_conn(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["region_label"] = get_region_label(item["region"])
            item["is_auto_tracked"] = bool(item["is_auto_tracked"])
            item["is_food_kol"] = bool(item["is_food_kol"])
            result.append(item)
        return result


def get_kol_detail(username: str, db_path: str | Path | None = None) -> dict[str, Any] | None:
    clean_user = username.lstrip("@").strip().lower()
    with get_conn(db_path) as conn:
        kol_row = conn.execute("SELECT * FROM kols WHERE username = ?", (clean_user,)).fetchone()
        if not kol_row:
            return None

        kol = dict(kol_row)
        kol["region_label"] = get_region_label(kol["region"])
        kol["is_auto_tracked"] = bool(kol["is_auto_tracked"])
        kol["is_food_kol"] = bool(kol["is_food_kol"])

        video_rows = conn.execute(
            """
            SELECT * FROM kol_videos
            WHERE username = ?
            ORDER BY create_time DESC
            LIMIT 10
            """,
            (clean_user,),
        ).fetchall()

        comment_rows = conn.execute(
            """
            SELECT * FROM kol_comments
            WHERE username = ?
            ORDER BY digg_count DESC
            LIMIT 12
            """,
            (clean_user,),
        ).fetchall()

        snap_rows = conn.execute(
            """
            SELECT * FROM kol_snapshots
            WHERE username = ?
            ORDER BY snapshot_date DESC
            LIMIT 14
            """,
            (clean_user,),
        ).fetchall()

        snapshots = []
        for s in reversed(snap_rows):
            sd = dict(s)
            try:
                sd["videos_yesterday"] = json.loads(sd.get("videos_yesterday_json") or "[]")
            except json.JSONDecodeError:
                sd["videos_yesterday"] = []
            snapshots.append(sd)

        return {
            "kol": kol,
            "videos": [dict(v) for v in video_rows],
            "comments": [dict(c) for c in comment_rows],
            "snapshots": snapshots,
        }


def set_kol_tracked(username: str, is_tracked: bool, db_path: str | Path | None = None) -> bool:
    clean_user = username.lstrip("@").strip().lower()
    with get_conn(db_path) as conn:
        cur = conn.execute(
            "UPDATE kols SET is_auto_tracked = ? WHERE username = ?",
            (1 if is_tracked else 0, clean_user),
        )
        return cur.rowcount > 0


def set_batch_tracked(
    usernames: list[str] | None,
    is_tracked: bool,
    db_path: str | Path | None = None,
) -> int:
    with get_conn(db_path) as conn:
        if usernames is None:
            cur = conn.execute("UPDATE kols SET is_auto_tracked = ?", (1 if is_tracked else 0,))
            return cur.rowcount
        cleaned = [u.lstrip("@").strip().lower() for u in usernames if u.strip()]
        if not cleaned:
            return 0
        placeholders = ",".join("?" for _ in cleaned)
        cur = conn.execute(
            f"UPDATE kols SET is_auto_tracked = ? WHERE username IN ({placeholders})",
            [1 if is_tracked else 0, *cleaned],
        )
        return cur.rowcount


def delete_kol(username: str, db_path: str | Path | None = None) -> bool:
    clean_user = username.lstrip("@").strip().lower()
    with get_conn(db_path) as conn:
        cur = conn.execute("DELETE FROM kols WHERE username = ?", (clean_user,))
        return cur.rowcount > 0


def save_daily_report_record(
    report_date: str,
    subject: str,
    recipient_email: str,
    email_status: str,
    email_error: str,
    summary_dict: dict[str, Any],
    html_body: str,
    sent_at: str = "",
    db_path: str | Path | None = None,
) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO daily_reports (
                report_date, subject, recipient_email, email_status,
                email_error, summary_json, html_body, sent_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(report_date) DO UPDATE SET
                subject = excluded.subject,
                recipient_email = excluded.recipient_email,
                email_status = excluded.email_status,
                email_error = excluded.email_error,
                summary_json = excluded.summary_json,
                html_body = excluded.html_body,
                sent_at = excluded.sent_at
            """,
            (
                report_date,
                subject,
                recipient_email,
                email_status,
                email_error,
                json.dumps(summary_dict, ensure_ascii=False),
                html_body,
                sent_at or datetime.now(VN_TZ).isoformat(),
            ),
        )


def get_daily_report(
    snapshot_date: str | None = None,
    region: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    with get_conn(db_path) as conn:
        date_rows = conn.execute(
            "SELECT DISTINCT snapshot_date FROM kol_snapshots ORDER BY snapshot_date DESC"
        ).fetchall()
        available_dates = [r["snapshot_date"] for r in date_rows]

        target_date = snapshot_date
        if not target_date:
            target_date = available_dates[0] if available_dates else datetime.now(VN_TZ).strftime("%Y-%m-%d")

        clauses = ["s.snapshot_date = ?"]
        params: list[Any] = [target_date]
        if region and region != "all":
            clauses.append("k.region = ?")
            params.append(region)

        rows_raw = conn.execute(
            f"""
            SELECT
                s.*,
                k.nickname, k.region, k.sub_niche, k.tier, k.follower_tier,
                k.trust_score, k.total_score,
                k.positive_pct, k.negative_pct,
                k.contact_info, k.profile_url, k.avatar_url
            FROM kol_snapshots s
            JOIN kols k ON s.username = k.username
            WHERE {' AND '.join(clauses)}
            ORDER BY
                CASE k.tier WHEN 'S' THEN 1 WHEN 'A' THEN 2 WHEN 'B' THEN 3 ELSE 4 END ASC,
                s.delta_followers DESC,
                k.total_score DESC
            """,
            params,
        ).fetchall()

        rows: list[dict[str, Any]] = []
        total_delta_followers = 0
        total_videos_yesterday = 0
        total_views_yesterday = 0
        booming_count = 0
        declining_count = 0

        for r in rows_raw:
            item = dict(r)
            item["region_label"] = get_region_label(item["region"])
            try:
                item["videos_yesterday"] = json.loads(item.get("videos_yesterday_json") or "[]")
            except json.JSONDecodeError:
                item["videos_yesterday"] = []
            rows.append(item)

            total_delta_followers += int(item.get("delta_followers", 0))
            total_videos_yesterday += int(item.get("videos_yesterday_count", 0))
            total_views_yesterday += int(item.get("videos_yesterday_views", 0))
            if item.get("growth_level") in ("Bùng nổ", "Tăng trưởng tốt"):
                booming_count += 1
            elif item.get("growth_level") == "Sụt giảm":
                declining_count += 1

        email_row = conn.execute(
            "SELECT * FROM daily_reports WHERE report_date = ?",
            (target_date,),
        ).fetchone()
        email_record = dict(email_row) if email_row else None

        return {
            "report_date": target_date,
            "available_dates": available_dates,
            "summary": {
                "total_kols": len(rows),
                "total_delta_followers": total_delta_followers,
                "total_videos_yesterday": total_videos_yesterday,
                "total_views_yesterday": total_views_yesterday,
                "booming_count": booming_count,
                "declining_count": declining_count,
            },
            "rows": rows,
            "email_record": email_record,
        }


def add_error_notification(
    job_type: str,
    target_kol: str,
    error_code: str,
    reason: str,
    retry_count: int = 3,
    db_path: str | Path | None = None,
) -> int:
    now_iso = datetime.now(VN_TZ).isoformat()
    with get_conn(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO error_notifications (
                job_type, target_kol, error_code, reason, retry_count, is_read, created_at
            ) VALUES (?, ?, ?, ?, ?, 0, ?)
            """,
            (job_type, target_kol, error_code, reason, retry_count, now_iso),
        )
        return int(cur.lastrowid or 0)


def list_error_notifications(
    limit: int = 30,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM error_notifications ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["is_read"] = bool(item["is_read"])
            out.append(item)
        return out


def mark_errors_read(
    error_ids: list[int] | None = None,
    db_path: str | Path | None = None,
) -> int:
    with get_conn(db_path) as conn:
        if error_ids:
            placeholders = ",".join("?" for _ in error_ids)
            cur = conn.execute(
                f"UPDATE error_notifications SET is_read = 1 WHERE id IN ({placeholders})",
                error_ids,
            )
        else:
            cur = conn.execute("UPDATE error_notifications SET is_read = 1 WHERE is_read = 0")
        return cur.rowcount


def count_unread_errors(db_path: str | Path | None = None) -> int:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM error_notifications WHERE is_read = 0").fetchone()
        return int(row["cnt"] or 0)


def get_settings(db_path: str | Path | None = None) -> dict[str, str]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        data = dict(DEFAULT_SETTINGS)
        for r in rows:
            data[r["key"]] = r["value"]
        return data


def update_settings(updates: dict[str, Any], db_path: str | Path | None = None) -> dict[str, str]:
    with get_conn(db_path) as conn:
        for key, val in updates.items():
            if isinstance(val, bool):
                str_val = "true" if val else "false"
            else:
                str_val = str(val)
            conn.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, str_val),
            )
    return get_settings(db_path)


def add_crawl_log(
    job_type: str,
    region: str,
    mode: str,
    status: str,
    summary: str,
    started_at: str,
    finished_at: str,
    db_path: str | Path | None = None,
) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO crawl_logs (job_type, region, mode, status, summary, started_at, finished_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (job_type, region, mode, status, summary, started_at, finished_at),
        )


def get_crawl_logs(limit: int = 12, db_path: str | Path | None = None) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM crawl_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_dashboard_summary(db_path: str | Path | None = None) -> dict[str, Any]:
    with get_conn(db_path) as conn:
        counts = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN is_auto_tracked = 1 THEN 1 ELSE 0 END) AS tracked,
                SUM(CASE WHEN tier = 'S' THEN 1 ELSE 0 END) AS tier_s,
                SUM(CASE WHEN tier = 'A' THEN 1 ELSE 0 END) AS tier_a,
                SUM(CASE WHEN tier = 'B' THEN 1 ELSE 0 END) AS tier_b,
                SUM(CASE WHEN tier = 'C' THEN 1 ELSE 0 END) AS tier_c
            FROM kols
            """
        ).fetchone()

        latest_date_row = conn.execute(
            "SELECT MAX(snapshot_date) AS max_date FROM kol_snapshots"
        ).fetchone()
        latest_date = latest_date_row["max_date"] if latest_date_row else None

        latest_delta_followers = 0
        latest_yesterday_videos = 0
        latest_yesterday_views = 0
        if latest_date:
            snap_agg = conn.execute(
                """
                SELECT
                    COALESCE(SUM(delta_followers), 0) AS sum_delta,
                    COALESCE(SUM(videos_yesterday_count), 0) AS sum_videos,
                    COALESCE(SUM(videos_yesterday_views), 0) AS sum_views
                FROM kol_snapshots
                WHERE snapshot_date = ?
                """,
                (latest_date,),
            ).fetchone()
            latest_delta_followers = int(snap_agg["sum_delta"])
            latest_yesterday_videos = int(snap_agg["sum_videos"])
            latest_yesterday_views = int(snap_agg["sum_views"])

        return {
            "total_kols": int(counts["total"] or 0),
            "tracked_kols": int(counts["tracked"] or 0),
            "tiers": {
                "S": int(counts["tier_s"] or 0),
                "A": int(counts["tier_a"] or 0),
                "B": int(counts["tier_b"] or 0),
                "C": int(counts["tier_c"] or 0),
            },
            "latest_report_date": latest_date,
            "latest_delta_followers": latest_delta_followers,
            "latest_yesterday_videos": latest_yesterday_videos,
            "latest_yesterday_views": latest_yesterday_views,
        }


def resolve_captcha_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve the temporary SQLite database path used for CAPTCHA screen captures."""
    if db_path is not None:
        return Path(db_path)
    env_path = os.getenv("KOL_CAPTCHA_DB_PATH")
    return Path(env_path) if env_path else DEFAULT_CAPTCHA_DB_PATH


def init_captcha_screen_db(db_path: str | Path | None = None) -> Path:
    """Create the temporary CAPTCHA screen SQLite database and table if missing."""
    path = resolve_captcha_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with get_conn(path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS captcha_screens (
                name TEXT PRIMARY KEY,
                mime_type TEXT NOT NULL DEFAULT 'image/png',
                image_blob BLOB NOT NULL,
                page_url TEXT DEFAULT '',
                captured_at TEXT NOT NULL
            )
            """
        )
    return path


def save_captcha_screen(
    image_bytes: bytes,
    *,
    name: str = "screen",
    page_url: str = "",
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Save or overwrite a temporary CAPTCHA screenshot (default name 'screen') in SQLite."""
    path = init_captcha_screen_db(db_path)
    now_iso = datetime.now(VN_TZ).isoformat()
    payload = bytes(image_bytes)
    with get_conn(path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO captcha_screens
                (name, mime_type, image_blob, page_url, captured_at)
            VALUES (?, 'image/png', ?, ?, ?)
            """,
            (name, payload, page_url, now_iso),
        )
    return {
        "name": name,
        "mime_type": "image/png",
        "size_bytes": len(payload),
        "page_url": page_url,
        "captured_at": now_iso,
        "db_path": str(path),
    }


def get_captcha_screen(
    name: str = "screen",
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Fetch a stored temporary CAPTCHA screenshot record by name."""
    path = init_captcha_screen_db(db_path)
    with get_conn(path) as conn:
        row = conn.execute(
            "SELECT name, mime_type, image_blob, page_url, captured_at FROM captcha_screens WHERE name = ?",
            (name,),
        ).fetchone()
    return dict(row) if row else None


def clear_captcha_screen(
    name: str = "screen",
    db_path: str | Path | None = None,
) -> None:
    """Delete a temporary CAPTCHA screenshot record by name."""
    path = init_captcha_screen_db(db_path)
    with get_conn(path) as conn:
        conn.execute("DELETE FROM captcha_screens WHERE name = ?", (name,))
