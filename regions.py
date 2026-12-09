"""Region definitions, discovery keywords/hashtags, and geo-detection helpers."""

from __future__ import annotations

from datetime import timedelta, timezone, tzinfo
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _get_vn_tz() -> tzinfo:
    try:
        return ZoneInfo("Asia/Ho_Chi_Minh")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=7))


VN_TZ = _get_vn_tz()

REGIONS: dict[str, dict] = {
    "hcm": {
        "code": "hcm",
        "label": "TP.HCM (Sài Gòn)",
        "keywords": [
            "ăn sập sài gòn",
            "review đồ ăn sài gòn",
            "quán ngon tphcm",
            "food tour sài gòn",
        ],
        "hashtags": ["ansapsaigon", "foodysaigon", "reviewanngon"],
        "markers": [
            "sài gòn",
            "saigon",
            "tphcm",
            "tp.hcm",
            "hcm",
            "quận 1",
            "quận 3",
            "quận 5",
            "quận 7",
            "bình thạnh",
            "thủ đức",
            "phú nhuận",
            "gò vấp",
        ],
    },
    "hanoi": {
        "code": "hanoi",
        "label": "Hà Nội",
        "keywords": [
            "ăn sập hà nội",
            "review đồ ăn hà nội",
            "quán ngon hà nội",
            "food tour phố cổ",
        ],
        "hashtags": ["ansaphanoi", "foodyhanoi", "hanoifood"],
        "markers": [
            "hà nội",
            "hanoi",
            "hn",
            "phố cổ",
            "đống đa",
            "cầu giấy",
            "hoàn kiếm",
            "hai bà trưng",
            "tây hồ",
            "ba đình",
        ],
    },
    "danang": {
        "code": "danang",
        "label": "Đà Nẵng",
        "keywords": [
            "review đồ ăn đà nẵng",
            "ăn ngon đà nẵng",
            "ẩm thực đà nẵng",
        ],
        "hashtags": ["danangfood", "ansapdanang"],
        "markers": ["đà nẵng", "danang", "hải châu", "sơn trà"],
    },
    "cantho": {
        "code": "cantho",
        "label": "Cần Thơ & Miền Tây",
        "keywords": [
            "review đồ ăn cần thơ",
            "ẩm thực miền tây",
            "ăn ngon cần thơ",
        ],
        "hashtags": ["canthofood", "mientayfood"],
        "markers": ["cần thơ", "cantho", "miền tây", "ninh kiều"],
    },
    "haiphong": {
        "code": "haiphong",
        "label": "Hải Phòng",
        "keywords": [
            "food tour hải phòng",
            "ăn sập hải phòng",
            "quán ngon hải phòng",
        ],
        "hashtags": ["foodtourhaiphong", "ansaphaiphong"],
        "markers": ["hải phòng", "haiphong"],
    },
    "nationwide": {
        "code": "nationwide",
        "label": "Toàn quốc",
        "keywords": [
            "review đồ ăn",
            "food reviewer việt nam",
            "nấu ăn tại nhà",
            "mukbang việt nam",
            "review cafe",
        ],
        "hashtags": ["reviewanngon", "ancungtiktok", "foodreview"],
        "markers": [],
    },
}


def get_region_label(region_code: str) -> str:
    """Return human-readable Vietnamese label for a region code."""
    info = REGIONS.get(region_code)
    return info["label"] if info else REGIONS["nationwide"]["label"]


def detect_region(text: str, default_region: str = "nationwide") -> str:
    """Detect Vietnamese region code from bio/caption text using marker tokens."""
    if not text:
        return default_region
    lowered = text.lower()
    best_region = default_region
    best_hits = 0

    for code, cfg in REGIONS.items():
        if code == "nationwide":
            continue
        hits = 0
        for marker in cfg["markers"]:
            # Use boundary matching for short abbreviations like "hn" or "hcm"
            if len(marker) <= 3:
                if re.search(rf"(?<!\w){re.escape(marker)}(?!\w)", lowered):
                    hits += 1
            elif marker in lowered:
                hits += 1
        if hits > best_hits:
            best_hits = hits
            best_region = code

    return best_region
