"""5-pillar TikTok Food KOL scorer, Tier S/A/B/C ranker, and daily growth snapshot builder."""

from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime, timedelta
from typing import Any

import httpx

from regions import VN_TZ, detect_region, get_region_label
from sentiment import evaluate_comments_trust

SUB_NICHE_VOCAB: dict[str, tuple[str, ...]] = {
    "Food Review": (
        "review",
        "quán",
        "ăn sập",
        "food tour",
        "foodtour",
        "địa chỉ",
        "ngon",
        "vỉa hè",
        "buffet",
        "lẩu",
        "nướng",
        "foody",
        "reviewanngon",
    ),
    "Cooking / Công thức": (
        "công thức",
        "nấu ăn",
        "vào bếp",
        "cách làm",
        "bữa cơm",
        "homecook",
        "món ngon mỗi ngày",
        "nấu nướng",
        "bếp",
    ),
    "Cafe & Đồ uống": (
        "cafe",
        "cà phê",
        "trà sữa",
        "coffee",
        "matcha",
        "quán nước",
        "check-in cafe",
        "tiệm trà",
    ),
    "Mukbang": (
        "mukbang",
        "ăn thùng uống vại",
        "thử thách ăn",
        "asmr ăn",
        "ăn cùng",
    ),
    "Street Food": (
        "ăn vặt",
        "bánh tráng",
        "ốc",
        "bún",
        "phở",
        "hủ tiếu",
        "xôi",
        "chè",
        "bánh mì",
        "ẩm thực đường phố",
    ),
}

GENERAL_FOOD_TERMS: tuple[str, ...] = (
    "ẩm thực",
    "đồ ăn",
    "ăn uống",
    "món ngon",
    "ancungtiktok",
    "foodreview",
    "foodie",
    "eatclean",
    "hải sản",
    "cơm tấm",
    "dimsum",
    "ramen",
    "sushi",
    "đặc sản",
)

ALL_FOOD_TERMS: tuple[str, ...] = tuple(
    dict.fromkeys(
        list(GENERAL_FOOD_TERMS)
        + [term for terms in SUB_NICHE_VOCAB.values() for term in terms]
    )
)

_TERM_PATTERNS: dict[str, re.Pattern[str]] = {
    term: re.compile(rf"(?<!\w){re.escape(term)}(?!\w)")
    for term in ALL_FOOD_TERMS
    if " " not in term and len(term) <= 6
}


def _term_in_text(term: str, lowered_text: str) -> bool:
    pat = _TERM_PATTERNS.get(term)
    if pat is not None:
        return bool(pat.search(lowered_text))
    return term in lowered_text


def extract_contacts(bio: str, bio_link: str = "") -> str:
    """Extract email, Vietnamese phone/Zalo, and bio link from profile bio."""
    parts: list[str] = []
    if bio:
        emails = re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", bio)
        for email in emails:
            clean = email.rstrip(".,;:)")
            if clean not in parts:
                parts.append(clean)

        phones = re.findall(r"(?:\+84|0)[35789][\d.\s-]{8,11}", bio)
        for p in phones:
            digits = re.sub(r"[^\d+]", "", p)
            if 10 <= len(digits) <= 12 and digits not in parts:
                parts.append(digits)

    if bio_link and bio_link.strip():
        link = bio_link.strip()
        if link not in parts:
            parts.append(link)

    return " | ".join(parts)


def classify_follower_tier(followers: int) -> str:
    """Bucket follower count into dashboard follower bands."""
    if followers < 10_000:
        return "<10k"
    if followers < 50_000:
        return "10k-50k"
    if followers <= 200_000:
        return "50k-200k"
    return ">200k"


def normalize_timestamp(ts: int | float) -> int:
    val = int(ts or 0)
    if val > 10_000_000_000:
        val //= 1000
    return val


def compute_video_metrics(
    videos: list[dict[str, Any]],
    now_dt: datetime | None = None,
) -> tuple[int, int, float, float, float]:
    """Return (avg_views, avg_interactions, engagement_rate_pct, posts_per_week, recency_factor)."""
    if not videos:
        return 0, 0, 0.0, 0.0, 0.35

    ref_dt = now_dt or datetime.now(VN_TZ)
    if ref_dt.tzinfo is None:
        ref_dt = ref_dt.replace(tzinfo=VN_TZ)
    now_ts = int(ref_dt.timestamp())

    sample = sorted(videos, key=lambda item: normalize_timestamp(item.get("create_time", 0)), reverse=True)[:10]
    total_views = 0
    total_interactions = 0
    er_list: list[float] = []
    timestamps: list[int] = []

    for v in sample:
        views = max(int(v.get("views", 0)), 0)
        likes = max(int(v.get("likes", 0)), 0)
        comments = max(int(v.get("comments", 0)), 0)
        shares = max(int(v.get("shares", 0)), 0)
        collects = max(int(v.get("collects", 0)), 0)
        interactions = likes + comments + shares + collects

        total_views += views
        total_interactions += interactions
        if views > 0:
            er = (interactions / views) * 100.0
            er_list.append(min(er, 100.0))

        ts = normalize_timestamp(v.get("create_time", 0))
        if ts > 0:
            timestamps.append(ts)

    count = len(sample)
    avg_views = int(round(total_views / count)) if count else 0
    avg_interactions = int(round(total_interactions / count)) if count else 0
    avg_er = round(sum(er_list) / len(er_list), 2) if er_list else 0.0

    if len(timestamps) >= 2:
        newest = max(timestamps)
        oldest = min(timestamps)
        span_days = max((newest - oldest) / 86400.0, 3.0)
        posts_per_week = round(min((len(timestamps) / span_days) * 7.0, 14.0), 2)
    elif len(timestamps) == 1:
        newest = timestamps[0]
        posts_per_week = 1.0
    else:
        newest = 0
        posts_per_week = 0.0

    if newest <= 0:
        recency_factor = 0.5
    else:
        days_since_last = max((now_ts - newest) / 86400.0, 0.0)
        if days_since_last <= 7.0:
            recency_factor = 1.0
        elif days_since_last <= 14.0:
            recency_factor = 0.9
        elif days_since_last <= 30.0:
            recency_factor = 0.65
        else:
            recency_factor = 0.35

    return avg_views, avg_interactions, avg_er, posts_per_week, recency_factor


def check_food_domain(
    profile: dict[str, Any],
    videos: list[dict[str, Any]],
    use_llm: bool = True,
) -> dict[str, Any]:
    """Determine if channel specializes in Vietnamese F&B and classify sub-niche."""
    bio = (profile.get("bio") or "").lower()
    nickname = (profile.get("nickname") or "").lower()
    username = (profile.get("username") or "").lower()
    header_text = f"{username} {nickname} {bio}"

    bio_has_food = any(_term_in_text(term, header_text) for term in ALL_FOOD_TERMS)
    niche_hits: dict[str, int] = {k: 0 for k in SUB_NICHE_VOCAB}
    for term in ALL_FOOD_TERMS:
        if _term_in_text(term, header_text):
            for niche, vocab in SUB_NICHE_VOCAB.items():
                if term in vocab:
                    niche_hits[niche] += 2

    food_video_count = 0
    sample = videos[:10]
    for v in sample:
        desc = (v.get("desc") or "").lower()
        matched_any = False
        for term in ALL_FOOD_TERMS:
            if _term_in_text(term, desc):
                matched_any = True
                for niche, vocab in SUB_NICHE_VOCAB.items():
                    if term in vocab:
                        niche_hits[niche] += 1
        if matched_any:
            food_video_count += 1

    total_videos = max(len(sample), 1)
    food_ratio = food_video_count / total_videos if sample else (1.0 if bio_has_food else 0.0)
    is_food_kol = bool(food_ratio >= 0.4 or bio_has_food)

    best_niche = "Food Review"
    max_hits = 0
    for niche, hits in niche_hits.items():
        if hits > max_hits:
            max_hits = hits
            best_niche = niche

    gemini_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    openai_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if use_llm and (gemini_key or openai_key):
        llm_domain = _try_llm_food_domain(profile, sample)
        if llm_domain is not None:
            return {
                "is_food_kol": llm_domain["is_food_kol"],
                "sub_niche": llm_domain["sub_niche"],
                "food_video_count": food_video_count,
                "sample_count": len(sample),
            }

    return {
        "is_food_kol": is_food_kol,
        "sub_niche": best_niche if is_food_kol else "Tổng hợp / Khác",
        "food_video_count": food_video_count,
        "sample_count": len(sample),
    }


def _try_llm_food_domain(profile: dict[str, Any], videos: list[dict[str, Any]]) -> dict[str, Any] | None:
    gemini_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    openai_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    captions = [f"- {(v.get('desc') or '')[:120]}" for v in videos[:8]]
    prompt = (
        f"Kênh @{profile.get('username')} ({profile.get('nickname')}) | Bio: {profile.get('bio')}\n"
        "Video gần đây:\n"
        + "\n".join(captions)
        + '\nTrả về JSON: {"is_food_kol": bool, "sub_niche": "Food Review | Street Food | Cooking / Công thức | Cafe & Đồ uống | Mukbang | Tổng hợp / Khác"}'
    )
    try:
        if gemini_key:
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"gemini-2.5-flash:generateContent?key={gemini_key}"
            )
            resp = httpx.post(
                url,
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
                },
                timeout=12.0,
            )
            resp.raise_for_status()
            parsed = json.loads(resp.json()["candidates"][0]["content"]["parts"][0]["text"])
        else:
            base_url = (os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
            resp = httpx.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {openai_key}"},
                json={
                    "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                    "response_format": {"type": "json_object"},
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.1,
                },
                timeout=12.0,
            )
            resp.raise_for_status()
            parsed = json.loads(resp.json()["choices"][0]["message"]["content"])
        return {
            "is_food_kol": bool(parsed["is_food_kol"]),
            "sub_niche": str(parsed.get("sub_niche") or "Food Review"),
        }
    except Exception:
        return None


def compute_five_pillars(
    *,
    is_food_kol: bool,
    trust_score: float,
    follower_count: int,
    heart_count: int,
    avg_views: int,
    avg_interactions: int,
    engagement_rate: float,
    posts_per_week: float,
    recency_factor: float,
) -> dict[str, Any]:
    """Compute all 5 pillar scores summing to 100 and assign Tier S/A/B/C."""
    er_part = min(max(engagement_rate, 0.0) / 10.0, 1.0) * 15.0
    abs_part = min(math.log10(max(avg_interactions, 10)) / 4.5, 1.0) * 10.0
    engagement_score = round(min(max(er_part + abs_part, 0.0), 25.0), 1)

    views_part = min(max((math.log10(max(avg_views, 100)) - 2.0) / 4.0, 0.0), 1.0) * 10.0
    hearts_part = min(max((math.log10(max(heart_count, 1000)) - 3.0) / 4.5, 0.0), 1.0) * 5.0
    viral_ratio = avg_views / max(follower_count, 1)
    viral_part = min(max(viral_ratio / 1.5, 0.0), 1.0) * 5.0
    popularity_score = round(min(max(views_part + hearts_part + viral_part, 0.0), 20.0), 1)

    follower_score = round(
        min(max((math.log10(max(follower_count, 10_000)) - 4.0) / 2.0, 0.0), 1.0) * 15.0,
        1,
    )

    frequency_score = round(
        min(max(posts_per_week, 0.0) / 4.0, 1.0) * 15.0 * recency_factor,
        1,
    )

    trust_clamped = round(min(max(trust_score, 0.0), 25.0), 1)
    total_score = round(
        min(
            trust_clamped + engagement_score + popularity_score + follower_score + frequency_score,
            100.0,
        ),
        1,
    )

    if not is_food_kol:
        tier = "C"
    elif total_score >= 80.0:
        tier = "S"
    elif total_score >= 65.0:
        tier = "A"
    elif total_score >= 50.0:
        tier = "B"
    else:
        tier = "C"

    return {
        "trust_score": trust_clamped,
        "engagement_score": engagement_score,
        "popularity_score": popularity_score,
        "follower_score": follower_score,
        "frequency_score": frequency_score,
        "total_score": total_score,
        "tier": tier,
    }


def evaluate_growth_and_snapshot(
    profile: dict[str, Any],
    videos: list[dict[str, Any]],
    engagement_rate: float,
    prev_snapshot: dict[str, Any] | None,
    now_dt: datetime | None = None,
) -> tuple[str, dict[str, Any]]:
    """Compare today's crawl against yesterday's baseline snapshot and inspect yesterday's videos."""
    ref_dt = now_dt or datetime.now(VN_TZ)
    if ref_dt.tzinfo is None:
        ref_dt = ref_dt.replace(tzinfo=VN_TZ)

    today_str = ref_dt.strftime("%Y-%m-%d")
    yesterday_date = ref_dt.date() - timedelta(days=1)

    yesterday_videos: list[dict[str, Any]] = []
    yesterday_views = 0
    for v in videos:
        ts = normalize_timestamp(v.get("create_time", 0))
        if ts <= 0:
            continue
        if datetime.fromtimestamp(ts, VN_TZ).date() == yesterday_date:
            v_views = int(v.get("views", 0))
            yesterday_views += v_views
            yesterday_videos.append(
                {
                    "video_id": str(v.get("video_id", "")),
                    "desc": (v.get("desc") or "")[:120],
                    "views": v_views,
                    "likes": int(v.get("likes", 0)),
                    "video_url": v.get("video_url")
                    or f"https://www.tiktok.com/@{profile['username']}/video/{v.get('video_id', '')}",
                }
            )

    current_followers = int(profile.get("follower_count", 0))

    if prev_snapshot is not None:
        prev_followers = int(prev_snapshot.get("follower_count", 0))
        delta_followers = current_followers - prev_followers
        delta_followers_pct = round((delta_followers / max(prev_followers, 1)) * 100.0, 2)
        delta_engagement = round(engagement_rate - float(prev_snapshot.get("engagement_rate", 0.0)), 2)

        if delta_followers_pct >= 1.5 or (delta_followers >= 1000 and delta_engagement >= 0.0):
            growth_level = "Bùng nổ"
        elif delta_followers_pct >= 0.25 or (delta_followers > 0 and delta_engagement >= -0.3):
            growth_level = "Tăng trưởng tốt"
        elif delta_followers >= 0 or delta_followers_pct >= -0.15:
            growth_level = "Ổn định"
        else:
            growth_level = "Sụt giảm"
    else:
        delta_followers = 0
        delta_followers_pct = 0.0
        delta_engagement = 0.0
        growth_level = "Mới theo dõi"

    snapshot_dict = {
        "snapshot_date": today_str,
        "follower_count": current_followers,
        "delta_followers": delta_followers,
        "delta_followers_pct": delta_followers_pct,
        "engagement_rate": engagement_rate,
        "delta_engagement": delta_engagement,
        "videos_yesterday_count": len(yesterday_videos),
        "videos_yesterday_views": yesterday_views,
        "videos_yesterday": yesterday_videos,
        "videos_yesterday_json": json.dumps(yesterday_videos, ensure_ascii=False),
        "growth_level": growth_level,
        "created_at": ref_dt.isoformat(),
    }
    return growth_level, snapshot_dict


def process_crawled_kol(
    profile: dict[str, Any],
    videos: list[dict[str, Any]],
    comments: list[dict[str, Any]],
    target_region: str,
    prev_snapshot: dict[str, Any] | None = None,
    source_mode: str = "demo",
    is_auto_tracked: bool = False,
    now_dt: datetime | None = None,
    use_llm: bool = True,
    create_snapshot: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any] | None]:
    """Run full pipeline (metrics, food gate, comment trust, 5 pillars, snapshot) for 1 KOL."""
    username = profile["username"].lstrip("@").strip().lower()
    bio = profile.get("bio") or ""
    bio_link = profile.get("bio_link") or ""

    normalized_videos: list[dict[str, Any]] = []
    for v in videos[:10]:
        vid = str(v.get("video_id") or "")
        if not vid:
            continue
        normalized_videos.append(
            {
                "video_id": vid,
                "desc": v.get("desc") or "",
                "create_time": normalize_timestamp(v.get("create_time", 0)),
                "views": int(v.get("views", 0)),
                "likes": int(v.get("likes", 0)),
                "comments": int(v.get("comments", 0)),
                "shares": int(v.get("shares", 0)),
                "collects": int(v.get("collects", 0)),
                "cover_url": v.get("cover_url") or "",
                "video_url": v.get("video_url") or f"https://www.tiktok.com/@{username}/video/{vid}",
            }
        )

    avg_views, avg_interactions, engagement_rate, posts_per_week, recency_factor = compute_video_metrics(
        normalized_videos,
        now_dt=now_dt,
    )

    combined_text = f"{bio} " + " ".join(v["desc"] for v in normalized_videos[:5])
    resolved_region = profile.get("region") or detect_region(combined_text, default_region=target_region)
    if target_region != "nationwide" and resolved_region == "nationwide":
        resolved_region = target_region

    domain_info = check_food_domain(
        {**profile, "username": username, "region": resolved_region},
        normalized_videos,
        use_llm=use_llm,
    )

    trust_eval = evaluate_comments_trust(comments, username=username, use_llm=use_llm)

    followers = int(profile.get("follower_count", 0))
    hearts = int(profile.get("heart_count", 0))
    pillars = compute_five_pillars(
        is_food_kol=domain_info["is_food_kol"],
        trust_score=trust_eval["trust_score"],
        follower_count=followers,
        heart_count=hearts,
        avg_views=avg_views,
        avg_interactions=avg_interactions,
        engagement_rate=engagement_rate,
        posts_per_week=posts_per_week,
        recency_factor=recency_factor,
    )

    growth_level, snapshot_dict = evaluate_growth_and_snapshot(
        {**profile, "username": username},
        normalized_videos,
        engagement_rate=engagement_rate,
        prev_snapshot=prev_snapshot,
        now_dt=now_dt,
    )

    region_label = get_region_label(resolved_region)
    if domain_info["is_food_kol"]:
        trust_note = (
            f"Tin tưởng {pillars['trust_score']}/25 "
            f"({trust_eval['positive_pct']}% khen thật, {trust_eval['negative_pct']}% chê/nghi PR)"
            if trust_eval["analyzed_comments_count"] > 0
            else "Chưa có đủ bình luận kiểm chứng (tạm tính trung tính 12.5/25)"
        )
        ai_reason = (
            f"{domain_info['food_video_count']}/{domain_info['sample_count']} video thuộc ngách "
            f"{domain_info['sub_niche']} tại {region_label}. {trust_note}. "
            f"Tần suất {posts_per_week:.1f} video/tuần, ER {engagement_rate:.2f}%."
        )
    else:
        ai_reason = (
            f"Chỉ {domain_info['food_video_count']}/{domain_info['sample_count']} video liên quan ẩm thực; "
            f"kênh lệch ngách nên khóa ở Hạng C."
        )

    kol_record = {
        "username": username,
        "sec_uid": profile.get("sec_uid", ""),
        "nickname": profile.get("nickname") or username,
        "bio": bio,
        "avatar_url": profile.get("avatar_url", ""),
        "profile_url": profile.get("profile_url") or f"https://www.tiktok.com/@{username}",
        "region": resolved_region,
        "sub_niche": domain_info["sub_niche"],
        "contact_info": extract_contacts(bio, bio_link),
        "follower_count": followers,
        "heart_count": hearts,
        "video_count": int(profile.get("video_count", len(normalized_videos))),
        "avg_views": avg_views,
        "avg_interactions": avg_interactions,
        "engagement_rate": engagement_rate,
        "posts_per_week": posts_per_week,
        "is_food_kol": domain_info["is_food_kol"],
        **pillars,
        "positive_pct": trust_eval["positive_pct"],
        "neutral_pct": trust_eval["neutral_pct"],
        "negative_pct": trust_eval["negative_pct"],
        "analyzed_comments_count": trust_eval["analyzed_comments_count"],
        "follower_tier": classify_follower_tier(followers),
        "growth_level": growth_level if create_snapshot or prev_snapshot else "Mới quét",
        "ai_reason": ai_reason,
        "is_auto_tracked": is_auto_tracked,
        "source_mode": source_mode,
    }
    return (
        kol_record,
        normalized_videos,
        trust_eval["classified_comments"],
        snapshot_dict if create_snapshot else None,
    )
