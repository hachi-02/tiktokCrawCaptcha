"""Comment sentiment classification and like-weighted Trust Score calculation."""

from __future__ import annotations

import json
import math
import os
from typing import Any

import httpx

NEGATIVE_FOOD_MARKERS: tuple[str, ...] = (
    "không ngon",
    "ko ngon",
    "k ngon",
    "chả ngon",
    "chẳng ngon",
    "đâu có ngon",
    "dở tệ",
    "quá dở",
    "ăn dở",
    "dở ẹc",
    "tệ lắm",
    "tệ quá",
    "mặn chát",
    "nhạt nhẽo",
    "tanh",
    "ôi thiu",
    "mất vệ sinh",
    "bẩn",
    "đau bụng",
    "ngộ độc",
    "đắt cắt cổ",
    "mắc quá",
    "chặt chém",
    "phí tiền",
    "uổng tiền",
    "chạy mất dép",
    "không quay lại",
    "ko quay lại",
    "né gấp",
    "lùa gà",
    "nhận tiền",
    "nhận pr",
    "nhận book",
    "quảng cáo lố",
    "review lố",
    "khen lố",
    "khen lấy khen để",
    "seeding",
    "bất chấp",
    "thất vọng",
    "toàn bột ngọt",
    "treo đầu dê",
    "bịp",
    "xạo",
    "pr lộ",
)

POSITIVE_FOOD_MARKERS: tuple[str, ...] = (
    "ngon thật",
    "ngon thiệt",
    "ngon xuất sắc",
    "ngon đỉnh",
    "ngon xỉu",
    "siêu ngon",
    "rất ngon",
    "ngon lắm",
    "ăn rồi ngon",
    "xác nhận ngon",
    "chuẩn vị",
    "đậm đà",
    "review có tâm",
    "review chuẩn",
    "nói chuẩn",
    "đúng như review",
    "uy tín",
    "đáng tiền",
    "xứng đáng",
    "rẻ mà ngon",
    "giá hợp lý",
    "quán ruột",
    "ăn hoài",
    "tuần nào cũng ăn",
    "tươi ngon",
    "chất lượng",
    "hợp khẩu vị",
    "10 điểm",
    "chân thật",
    "công tâm",
    "thử rồi ok",
    "mê quán này",
)


def classify_comment_text(text: str) -> str:
    """Classify a Vietnamese viewer comment into positive, negative, or neutral."""
    lowered = (text or "").strip().lower()
    if not lowered:
        return "neutral"

    # Negative/fake-PR markers take priority so phrases like "không ngon" never match "ngon".
    for marker in NEGATIVE_FOOD_MARKERS:
        if marker in lowered:
            return "negative"

    for marker in POSITIVE_FOOD_MARKERS:
        if marker in lowered:
            return "positive"

    return "neutral"


def _try_llm_batch_sentiment(comments: list[dict[str, Any]]) -> list[str] | None:
    """Optional Gemini/OpenAI batch sentiment classification when API keys exist."""
    gemini_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    openai_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not gemini_key and not openai_key or not comments:
        return None

    sample = comments[:40]
    lines = [f"{idx}: {(c.get('comment_text') or c.get('text') or '')[:180]}" for idx, c in enumerate(sample)]
    prompt = (
        "Phân loại từng bình luận dưới video review đồ ăn sau vào đúng 1 trong 3 nhãn: "
        '"positive" (xác nhận ngon thật, review có tâm), '
        '"negative" (chê dở/đắt/mất vệ sinh hoặc tố nhận tiền PR lố/seeding), '
        '"neutral" (hỏi địa chỉ, giá, tag bạn).\n'
        "Trả về JSON dạng {\"labels\": [\"positive\", ...] đúng số lượng dòng}.\n"
        + "\n".join(lines)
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
                timeout=15.0,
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
                timeout=15.0,
            )
            resp.raise_for_status()
            parsed = json.loads(resp.json()["choices"][0]["message"]["content"])

        labels = parsed.get("labels", [])
        if isinstance(labels, list) and len(labels) == len(sample):
            normalized = []
            for lbl in labels:
                s = str(lbl).strip().lower()
                normalized.append(s if s in ("positive", "negative", "neutral") else "neutral")
            return normalized
    except Exception:
        return None
    return None


def evaluate_comments_trust(
    comments: list[dict[str, Any]],
    username: str = "",
    use_llm: bool = True,
) -> dict[str, Any]:
    """Evaluate viewer comments using digg_count weights and return Trust Score (0..25)."""
    if not comments:
        return {
            "trust_score": 12.5,
            "positive_pct": 0.0,
            "neutral_pct": 100.0,
            "negative_pct": 0.0,
            "analyzed_comments_count": 0,
            "classified_comments": [],
        }

    llm_labels = _try_llm_batch_sentiment(comments) if use_llm else None

    clean_user = username.lstrip("@").strip().lower()
    classified: list[dict[str, Any]] = []
    pos_count = 0
    neg_count = 0
    neu_count = 0
    weighted_pos = 0.0
    weighted_neg = 0.0

    for idx, c in enumerate(comments):
        text = (c.get("comment_text") or c.get("text") or "").strip()
        if not text:
            continue
        cid = str(c.get("comment_id") or c.get("cid") or f"{clean_user}_c_{idx}")
        vid = str(c.get("video_id") or c.get("aweme_id") or "")
        diggs = max(int(c.get("digg_count", 0)), 0)
        weight = round(1.0 + math.log(1.0 + diggs), 3)

        sentiment = (
            llm_labels[idx]
            if llm_labels is not None and idx < len(llm_labels)
            else classify_comment_text(text)
        )

        if sentiment == "positive":
            pos_count += 1
            weighted_pos += 1.0 * weight
        elif sentiment == "negative":
            neg_count += 1
            weighted_neg += 1.5 * weight
        else:
            neu_count += 1

        classified.append(
            {
                "comment_id": cid,
                "video_id": vid,
                "username": clean_user,
                "author_name": str(c.get("author_name") or c.get("nickname") or "Người xem"),
                "comment_text": text,
                "digg_count": diggs,
                "sentiment": sentiment,
                "weight_score": weight,
            }
        )

    total = len(classified)
    if total == 0:
        return {
            "trust_score": 12.5,
            "positive_pct": 0.0,
            "neutral_pct": 100.0,
            "negative_pct": 0.0,
            "analyzed_comments_count": 0,
            "classified_comments": [],
        }

    pos_pct = round((pos_count / total) * 100.0, 1)
    neg_pct = round((neg_count / total) * 100.0, 1)
    neu_pct = round(max(100.0 - pos_pct - neg_pct, 0.0), 1)

    denom = weighted_pos + weighted_neg
    if denom <= 0.0:
        trust_score = 12.5
    else:
        t_ratio = (weighted_pos - weighted_neg) / denom
        raw_score = 25.0 * ((t_ratio + 0.6) / 1.6)
        trust_score = round(min(max(raw_score, 1.0), 25.0), 1)

    classified.sort(key=lambda item: item["digg_count"], reverse=True)
    return {
        "trust_score": trust_score,
        "positive_pct": pos_pct,
        "neutral_pct": neu_pct,
        "negative_pct": neg_pct,
        "analyzed_comments_count": total,
        "classified_comments": classified,
    }
