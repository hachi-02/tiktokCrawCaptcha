"""Realistic Vietnamese Food KOL demo dataset, multi-run discovery generator, and 08:00 AM simulator."""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import db
import email_reporter
from job_manager import CrawlTaskError
from regions import VN_TZ, get_region_label
import scorer

DEMO_CATALOG: list[dict[str, Any]] = [
    {
        "username": "ansapsaigon_real",
        "nickname": "Ăn Sập Sài Gòn",
        "region": "hcm",
        "bio": "Review quán ngon Sài Gòn Q1-Q3-Bình Thạnh. Không nhận PR lố! Booking: ansapsaigon@gmail.com | 0909123456",
        "follower_count": 485_000,
        "heart_count": 14_200_000,
        "video_count": 412,
        "avg_views": 265_000,
        "er_pct": 8.9,
        "posts_per_week": 4.5,
        "trust_profile": "high",
        "niche": "Food Review",
    },
    {
        "username": "bebungbu_foodtour",
        "nickname": "Bé Bụng Bự Food Tour",
        "region": "hcm",
        "bio": "Khám phá ẩm thực vỉa hè TP.HCM, bún bò, hủ tiếu, ốc đêm. Liên hệ: bebungbu@foodmail.vn",
        "follower_count": 142_000,
        "heart_count": 3_600_000,
        "video_count": 218,
        "avg_views": 96_000,
        "er_pct": 7.6,
        "posts_per_week": 3.8,
        "trust_profile": "high",
        "niche": "Street Food",
    },
    {
        "username": "tiemtra_saigon",
        "nickname": "Mây Check-in Cafe",
        "region": "hcm",
        "bio": "Review cafe đẹp, matcha và tiệm bánh tại TP.HCM. Zalo booking: 0918456789",
        "follower_count": 38_500,
        "heart_count": 820_000,
        "video_count": 115,
        "avg_views": 34_000,
        "er_pct": 6.4,
        "posts_per_week": 3.2,
        "trust_profile": "high",
        "niche": "Cafe & Đồ uống",
    },
    {
        "username": "kenh_pr_quangcao",
        "nickname": "Thánh Thử Món Lạ",
        "region": "hcm",
        "bio": "Review mọi quán hot trend Sài Gòn - Thủ Đức. Nhận booking gấp: booking.quangcao@gmail.com",
        "follower_count": 185_000,
        "heart_count": 2_400_000,
        "video_count": 290,
        "avg_views": 78_000,
        "er_pct": 4.1,
        "posts_per_week": 3.5,
        "trust_profile": "low",
        "niche": "Food Review",
    },
    {
        "username": "hanoianngon_chuavi",
        "nickname": "Hà Nội Chuẩn Vị",
        "region": "hanoi",
        "bio": "Phở bò, bún chả phố cổ và quán cơm bình dân Hà Nội. Email: hanoichuanvi@gmail.com",
        "follower_count": 318_000,
        "heart_count": 9_500_000,
        "video_count": 340,
        "avg_views": 210_000,
        "er_pct": 8.3,
        "posts_per_week": 4.2,
        "trust_profile": "high",
        "niche": "Food Review",
    },
    {
        "username": "bepnhaminh_hn",
        "nickname": "Bếp Nhà Minh",
        "region": "hanoi",
        "bio": "Công thức nấu ăn gia đình 15 phút tại Hà Nội. Liên hệ: bepnhaminh@gmail.com | 0987654321",
        "follower_count": 94_000,
        "heart_count": 2_100_000,
        "video_count": 165,
        "avg_views": 72_000,
        "er_pct": 9.2,
        "posts_per_week": 4.0,
        "trust_profile": "high",
        "niche": "Cooking / Công thức",
    },
    {
        "username": "phoco_mukbang",
        "nickname": "Khoai Lang Phố Cổ",
        "region": "hanoi",
        "bio": "Mukbang đồ nướng, lẩu riêu cua khu Đống Đa - Cầu Giấy Hà Nội.",
        "follower_count": 27_400,
        "heart_count": 490_000,
        "video_count": 88,
        "avg_views": 22_000,
        "er_pct": 5.9,
        "posts_per_week": 2.4,
        "trust_profile": "mixed",
        "niche": "Mukbang",
    },
    {
        "username": "hoang_danangfood",
        "nickname": "Hoàng Đà Nẵng Ăn Gì",
        "region": "danang",
        "bio": "Mì quảng, bánh tráng cuốn thịt heo, hải sản tươi sống Đà Nẵng - Sơn Trà. Contact: hoangdn@gmail.com",
        "follower_count": 162_000,
        "heart_count": 4_100_000,
        "video_count": 205,
        "avg_views": 118_000,
        "er_pct": 7.9,
        "posts_per_week": 3.7,
        "trust_profile": "high",
        "niche": "Food Review",
    },
    {
        "username": "cafe_songhan",
        "nickname": "Sông Hàn Coffee & Cake",
        "region": "danang",
        "bio": "Góc cà phê chill và ăn vặt Hải Châu Đà Nẵng.",
        "follower_count": 44_200,
        "heart_count": 910_000,
        "video_count": 130,
        "avg_views": 38_000,
        "er_pct": 6.8,
        "posts_per_week": 2.9,
        "trust_profile": "high",
        "niche": "Cafe & Đồ uống",
    },
    {
        "username": "cantho_monngon",
        "nickname": "Lúa Miền Tây Food",
        "region": "cantho",
        "bio": "Bánh xèo, lẩu mắm, đặc sản Cần Thơ - Ninh Kiều. Email: luamientay@gmail.com",
        "follower_count": 112_000,
        "heart_count": 2_800_000,
        "video_count": 176,
        "avg_views": 88_000,
        "er_pct": 8.1,
        "posts_per_week": 3.6,
        "trust_profile": "high",
        "niche": "Street Food",
    },
    {
        "username": "haiphong_foodtour_chuan",
        "nickname": "Food Tour Đất Cảng",
        "region": "haiphong",
        "bio": "Bánh đa cua, nem cua bể, dừa dầm Hải Phòng chính hiệu. Zalo: 0936222888",
        "follower_count": 78_500,
        "heart_count": 1_750_000,
        "video_count": 144,
        "avg_views": 64_000,
        "er_pct": 7.5,
        "posts_per_week": 3.3,
        "trust_profile": "high",
        "niche": "Food Review",
    },
    {
        "username": "chef_quang_homecook",
        "nickname": "Chef Quang Vào Bếp",
        "region": "nationwide",
        "bio": "Chia sẻ công thức nấu ăn chuẩn nhà hàng tại nhà trên toàn quốc. Booking: chefquang@kitchen.vn",
        "follower_count": 520_000,
        "heart_count": 16_500_000,
        "video_count": 490,
        "avg_views": 340_000,
        "er_pct": 9.4,
        "posts_per_week": 5.0,
        "trust_profile": "high",
        "niche": "Cooking / Công thức",
    },
    {
        "username": "anvat_quan3_hcm",
        "nickname": "Tín Đồ Ăn Vặt Q3",
        "region": "hcm",
        "bio": "Bánh tráng trộn, trà sữa, ăn vặt cổng trường Sài Gòn.",
        "follower_count": 21_500,
        "heart_count": 320_000,
        "video_count": 75,
        "avg_views": 18_500,
        "er_pct": 5.5,
        "posts_per_week": 2.1,
        "trust_profile": "mixed",
        "niche": "Street Food",
    },
    {
        "username": "lifestyle_khongchuyen",
        "nickname": "Minh Anh Daily Vlog",
        "region": "hcm",
        "bio": "Vlog đi làm, phối đồ, du lịch cuối tuần tại Sài Gòn.",
        "follower_count": 65_000,
        "heart_count": 900_000,
        "video_count": 120,
        "avg_views": 25_000,
        "er_pct": 3.2,
        "posts_per_week": 1.8,
        "trust_profile": "neutral",
        "niche": "Lifestyle",
        "non_food": True,
    },
    {
        "username": "amthuc_saigon_dem",
        "nickname": "Sài Gòn Ăn Đêm",
        "region": "hcm",
        "bio": "Tổng hợp hàng quán mở xuyên đêm tại Q1, Q5, Q10 TP.HCM. Contact: saigonandem@gmail.com",
        "follower_count": 88_000,
        "heart_count": 2_050_000,
        "video_count": 192,
        "avg_views": 74_000,
        "er_pct": 7.1,
        "posts_per_week": 3.5,
        "trust_profile": "high",
        "niche": "Street Food",
    },
    {
        "username": "review_hanoi_that",
        "nickname": "Tùng Sành Ăn HN",
        "region": "hanoi",
        "bio": "Đi ăn trả tiền 100% không nhận quảng cáo khu vực Hoàn Kiếm - Ba Đình Hà Nội.",
        "follower_count": 195_000,
        "heart_count": 5_400_000,
        "video_count": 260,
        "avg_views": 145_000,
        "er_pct": 8.4,
        "posts_per_week": 4.1,
        "trust_profile": "high",
        "niche": "Food Review",
    },
]

HIGH_TRUST_COMMENTS: list[tuple[str, int]] = [
    ("Quán này mình ăn tuần nào cũng ghé, nước dùng đậm đà ngon thật đúng như review.", 480),
    ("Đã đi ăn thử theo video bạn này, giá hợp lý mà review có tâm, cực kỳ uy tín!", 310),
    ("Quán ruột của mình luôn, bạn này nói chuẩn vị không bị tâng bốc lố.", 185),
    ("Đáng tiền nha mọi người, phục vụ nhanh đồ ăn tươi ngon.", 92),
    ("Cho mình xin địa chỉ cụ thể để cuối tuần ghé ăn thử với ạ.", 34),
    ("Tag @minhthu cuối tuần đi ăn quán này nha!", 12),
]

LOW_TRUST_COMMENTS: list[tuple[str, int]] = [
    ("Quán này ăn dở tệ toàn bột ngọt, quảng cáo lố chắc lại nhận tiền PR rồi.", 740),
    ("Chạy mất dép, giá đắt cắt cổ mà vào khen lấy khen để lùa gà quá.", 520),
    ("Thấy nhận book bài liên tục luôn, anh em cân nhắc trước khi đi ăn nhé, thất vọng!", 290),
    ("Không ngon như trên clip đâu mọi người ơi, ăn 1 lần không quay lại.", 140),
    ("Quán này nằm đoạn nào vậy bạn?", 18),
]

MIXED_COMMENTS: list[tuple[str, int]] = [
    ("Món chính ăn rồi ngon thật, còn món phụ hơi nhạt xíu nhưng ổn.", 95),
    ("Hơi đắt một chút nhưng review khá chân thật, cho 1 like.", 62),
    ("Mình đi cuối tuần đông quá nên hơi chờ lâu, thấy hơi thất vọng nhẹ.", 45),
    ("Xin địa chỉ quán với ạ.", 22),
]

NEUTRAL_COMMENTS: list[tuple[str, int]] = [
    ("Áo đẹp quá bạn mua ở đâu vậy?", 60),
    ("Góc quay nhìn chill ghê.", 25),
    ("Cuối tuần đi chơi vui nha.", 11),
]


def _build_videos_and_comments(spec: dict[str, Any], now_dt: datetime) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rng = random.Random(spec["username"])
    yesterday_noon = (now_dt - timedelta(days=1)).replace(hour=12, minute=15, second=0, microsecond=0)
    is_non_food = spec.get("non_food", False)
    region_label = get_region_label(spec["region"])
    niche = spec.get("niche", "Food Review")

    food_titles = [
        f"Review quán ăn chuẩn vị tại {region_label} - {niche} cực đỉnh #reviewanngon",
        f"Top món ngon nhất định phải thử ở {region_label} #ancungtiktok #foodreview",
        f"Ăn sập con hẻm ẩm thực {region_label} chỉ với 100k #streetfood",
        f"Test quán lẩu nướng đang hot ở {region_label}, liệu có đáng tiền?",
        f"Công thức pha nước chấm và món ngon tại nhà cực dễ làm #cooking",
        f"Quán cafe và bánh ngọt view xinh tại {region_label} #cafe",
        f"Khám phá đặc sản địa phương {region_label} cùng hội bạn thân",
        f"Thử thách ăn hết menu quán quen tại {region_label} #mukbang",
    ]
    non_food_titles = [
        "Một ngày đi làm và dạo phố cuối tuần cùng mình #dailyvlog",
        "Gợi ý 5 outfit đi dạo phố siêu năng động #ootd",
        "Review chuyến du lịch 2 ngày 1 đêm cực chill #travel",
        "Góc làm việc mới sắp xếp lại siêu gọn gàng #setup",
        "Đi cà phê cuối tuần đọc sách thư giãn #lifestyle",
        "Vlog đi mua sắm đồ gia dụng cuối tháng",
    ]

    videos: list[dict[str, Any]] = []
    avg_views = int(spec["avg_views"])
    er_pct = float(spec["er_pct"])
    step_days = max(7.0 / max(float(spec["posts_per_week"]), 0.5), 1.0)

    for idx in range(8):
        if idx == 0:
            v_dt = yesterday_noon
        else:
            v_dt = yesterday_noon - timedelta(days=int(round(idx * step_days)))
        views = int(avg_views * rng.uniform(0.75, 1.35))
        total_inter = int(views * (er_pct / 100.0) * rng.uniform(0.85, 1.15))
        likes = int(total_inter * 0.84)
        comments_cnt = max(int(total_inter * 0.08), 5)
        shares = max(int(total_inter * 0.05), 2)
        collects = max(total_inter - likes - comments_cnt - shares, 0)
        vid = f"demo_{spec['username']}_{idx + 1}"
        titles = non_food_titles if is_non_food else food_titles
        videos.append(
            {
                "video_id": vid,
                "desc": titles[idx % len(titles)],
                "create_time": int(v_dt.timestamp()),
                "views": views,
                "likes": likes,
                "comments": comments_cnt,
                "shares": shares,
                "collects": collects,
                "cover_url": "",
                "video_url": f"https://www.tiktok.com/@{spec['username']}/video/{vid}",
            }
        )

    trust_profile = spec.get("trust_profile", "high")
    if trust_profile == "high":
        template_pool = HIGH_TRUST_COMMENTS * 2
    elif trust_profile == "low":
        template_pool = LOW_TRUST_COMMENTS * 2
    elif trust_profile == "mixed":
        template_pool = MIXED_COMMENTS * 3
    else:
        template_pool = NEUTRAL_COMMENTS * 3

    comments: list[dict[str, Any]] = []
    for idx, (text, diggs) in enumerate(template_pool):
        video_id = videos[idx % 3]["video_id"]
        comments.append(
            {
                "comment_id": f"cmt_{spec['username']}_{idx + 1}",
                "video_id": video_id,
                "username": spec["username"],
                "author_name": f"Thực khách {idx + 1}",
                "comment_text": text,
                "digg_count": max(int(diggs * rng.uniform(0.8, 1.2)), 1),
            }
        )

    return videos, comments


def _generate_extra_kol_spec(region: str, idx: int) -> dict[str, Any]:
    """Generate fresh non-repeating demo KOLs when user discovers repeatedly beyond catalog."""
    reg = region if region != "all" else "nationwide"
    reg_label = get_region_label(reg)
    rng = random.Random(f"{reg}_{idx}")
    niches = ["Food Review", "Street Food", "Cooking / Công thức", "Cafe & Đồ uống", "Mukbang"]
    niche = niches[idx % len(niches)]
    followers = rng.randint(15_000, 320_000)
    trust_profile = "high" if idx % 4 != 3 else "mixed"
    return {
        "username": f"kol_{reg}_food_{idx}",
        "nickname": f"{niche} {reg_label} #{idx}",
        "region": reg,
        "bio": f"Chuyên {niche} và khám phá quán ngon tại {reg_label}. Booking: kol{reg}{idx}@gmail.com",
        "follower_count": followers,
        "heart_count": followers * rng.randint(15, 32),
        "video_count": rng.randint(65, 280),
        "avg_views": int(followers * rng.uniform(0.45, 1.15)),
        "er_pct": round(rng.uniform(5.2, 9.5), 2),
        "posts_per_week": round(rng.uniform(2.5, 4.8), 1),
        "trust_profile": trust_profile,
        "niche": niche,
    }


def demo_discover_region(
    region: str,
    target_new: int,
    min_followers: int,
    existing_usernames: set[str],
    now_dt: datetime | None = None,
) -> list[tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]]:
    """Return target_new fresh Food KOLs matching region & min_followers, never repeating existing_usernames."""
    ref_dt = now_dt or datetime.now(VN_TZ)
    results: list[tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]] = []
    seen = set(u.lower() for u in existing_usernames)

    # First prioritize matching region from catalog, then nationwide fallback
    ordered_specs = [
        s for s in DEMO_CATALOG if (region in ("nationwide", "all") or s["region"] == region)
    ]
    if region not in ("nationwide", "all"):
        ordered_specs += [s for s in DEMO_CATALOG if s["region"] != region]

    for spec in ordered_specs:
        if len(results) >= target_new:
            break
        uname = spec["username"].lower()
        if uname in seen or int(spec["follower_count"]) < min_followers:
            continue
        seen.add(uname)
        videos, comments = _build_videos_and_comments(spec, ref_dt)
        results.append((dict(spec), videos, comments))

    extra_idx = 1
    while len(results) < target_new:
        spec = _generate_extra_kol_spec(region, extra_idx)
        extra_idx += 1
        uname = spec["username"].lower()
        if uname in seen or int(spec["follower_count"]) < min_followers:
            continue
        seen.add(uname)
        videos, comments = _build_videos_and_comments(spec, ref_dt)
        results.append((spec, videos, comments))

    return results


def demo_fetch_single_kol(
    username: str,
    *,
    existing_kol: dict[str, Any] | None = None,
    simulate_fail: bool = False,
    now_dt: datetime | None = None,
    apply_daily_drift: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Fetch/refresh a single KOL profile + videos + comments in demo mode."""
    clean = username.lstrip("@").strip().lower()
    if simulate_fail or clean == "kol_loi_ket_noi":
        raise CrawlTaskError(
            "NETWORK_TIMEOUT",
            f"Kết nối tới TikTok cho @{clean} quá thời gian chờ.",
        )

    ref_dt = now_dt or datetime.now(VN_TZ)
    catalog_match = next((s for s in DEMO_CATALOG if s["username"] == clean), None)
    if catalog_match:
        spec = dict(catalog_match)
    elif existing_kol:
        spec = {
            "username": clean,
            "nickname": existing_kol.get("nickname") or clean,
            "region": existing_kol.get("region") or "nationwide",
            "bio": existing_kol.get("bio") or "",
            "follower_count": int(existing_kol.get("follower_count", 25_000)),
            "heart_count": int(existing_kol.get("heart_count", 350_000)),
            "video_count": int(existing_kol.get("video_count", 80)),
            "avg_views": max(int(existing_kol.get("avg_views", 20_000)), 5_000),
            "er_pct": max(float(existing_kol.get("engagement_rate", 6.0)), 3.0),
            "posts_per_week": max(float(existing_kol.get("posts_per_week", 3.0)), 1.5),
            "trust_profile": "low" if float(existing_kol.get("trust_score", 15.0)) < 11.0 else "high",
            "niche": existing_kol.get("sub_niche") or "Food Review",
        }
    else:
        raise CrawlTaskError(
            "KOL_NOT_FOUND_OR_PRIVATE",
            f"Không tìm thấy kênh @{clean} trên TikTok hoặc kênh đã đặt Riêng tư.",
        )

    if existing_kol and apply_daily_drift:
        rng = random.Random(f"{clean}_{ref_dt.strftime('%Y-%m-%d_%H_%M_%S')}")
        base_f = int(existing_kol.get("follower_count", spec["follower_count"]))
        delta = rng.choice([rng.randint(350, 3200), rng.randint(80, 950), rng.randint(-220, 120)])
        spec["follower_count"] = max(base_f + delta, 10_000)
        spec["heart_count"] = int(existing_kol.get("heart_count", spec["heart_count"])) + max(delta * 12, 0)
        spec["video_count"] = int(existing_kol.get("video_count", spec["video_count"])) + rng.choice([0, 1, 1])
        spec["er_pct"] = round(max(float(existing_kol.get("engagement_rate", spec["er_pct"])) + rng.uniform(-0.45, 0.75), 1.5), 2)

    videos, comments = _build_videos_and_comments(spec, ref_dt)
    if existing_kol:
        # Ensure video IDs refresh cleanly with unique suffix for today's yesterday-posted videos
        videos[0]["video_id"] = f"demo_{clean}_{ref_dt.strftime('%Y%m%d')}_1"
    return spec, videos, comments


def seed_initial_demo_if_empty(db_path: str | Path | None = None) -> bool:
    """Populate 6 initial KOLs (4 tracked with yesterday->today snapshots) on empty DB."""
    if db.get_existing_usernames(db_path):
        return False

    now_dt = datetime.now(VN_TZ)
    yesterday_dt = now_dt - timedelta(days=1)

    seed_usernames = [
        ("ansapsaigon_real", True),
        ("hanoianngon_chuavi", True),
        ("hoang_danangfood", True),
        ("kenh_pr_quangcao", True),
        ("bepnhaminh_hn", False),
        ("cantho_monngon", False),
    ]

    for uname, tracked in seed_usernames:
        spec = dict(next(s for s in DEMO_CATALOG if s["username"] == uname))
        if tracked:
            # Save yesterday baseline snapshot first
            y_spec = dict(spec)
            y_delta = -1450 if uname != "kenh_pr_quangcao" else 380
            y_spec["follower_count"] = max(spec["follower_count"] + y_delta, 10_000)
            y_spec["er_pct"] = max(spec["er_pct"] - (0.35 if uname != "kenh_pr_quangcao" else -0.45), 1.5)
            y_videos, y_comments = _build_videos_and_comments(y_spec, yesterday_dt)
            y_kol, y_vids, y_cmts, y_snap = scorer.process_crawled_kol(
                y_spec,
                y_videos,
                y_comments,
                target_region=spec["region"],
                prev_snapshot=None,
                source_mode="demo",
                is_auto_tracked=True,
                now_dt=yesterday_dt,
                use_llm=False,
                create_snapshot=True,
            )
            db.upsert_kol_bundle(y_kol, y_vids, y_cmts, y_snap, db_path=db_path)

            # Now record today's 08:00 AM comparison snapshot
            t_videos, t_comments = _build_videos_and_comments(spec, now_dt)
            prev_snap = db.get_previous_snapshot(uname, now_dt.strftime("%Y-%m-%d"), db_path=db_path)
            t_kol, t_vids, t_cmts, t_snap = scorer.process_crawled_kol(
                spec,
                t_videos,
                t_comments,
                target_region=spec["region"],
                prev_snapshot=prev_snap,
                source_mode="demo",
                is_auto_tracked=True,
                now_dt=now_dt,
                use_llm=False,
                create_snapshot=True,
            )
            db.upsert_kol_bundle(t_kol, t_vids, t_cmts, t_snap, db_path=db_path)
        else:
            t_videos, t_comments = _build_videos_and_comments(spec, now_dt)
            t_kol, t_vids, t_cmts, _ = scorer.process_crawled_kol(
                spec,
                t_videos,
                t_comments,
                target_region=spec["region"],
                prev_snapshot=None,
                source_mode="demo",
                is_auto_tracked=False,
                now_dt=now_dt,
                use_llm=False,
                create_snapshot=False,
            )
            db.upsert_kol_bundle(t_kol, t_vids, t_cmts, None, db_path=db_path)

    report_data = db.get_daily_report(snapshot_date=now_dt.strftime("%Y-%m-%d"), db_path=db_path)
    subject, _plain, html_body = email_reporter.build_daily_report_email(report_data)
    db.save_daily_report_record(
        report_date=now_dt.strftime("%Y-%m-%d"),
        subject=subject,
        recipient_email="",
        email_status="not_configured",
        email_error="",
        summary_dict=report_data["summary"],
        html_body=html_body,
        db_path=db_path,
    )
    return True
