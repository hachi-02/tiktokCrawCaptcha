from __future__ import annotations

import asyncio
import math
import random
import sqlite3
import time
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np

if TYPE_CHECKING:
    from playwright.async_api import Page

# =========================================================
# 1. CẤU HÌNH ĐƯỜNG DẪN & THÔNG SỐ UI (CHỈ SỬA Ở ĐÂY)
# =========================================================
DB_PATH = r"d:\LOTRINH_JD\KOLCRAW_TEST_TIKTOK\data\captcha_screen.db"
RECORD_NAME = "screen"
TABLE_NAME = "captcha_screens"

SLIDER_SELECTOR = (
    r"#captcha-verify-container-main-page > div.cap-flex.cap-flex-col.cap-w-full.cap-justify-center."
    r"cap-min-h-\[180px\] > div.cap-flex.cap-w-full.cap-mt-6.cap-mb-4 > div"
)

CIRCLE_DIAMETER = 210.0  # Đường kính vòng tròn ngoài (CSS px)
SLIDER_TRACK_W = 348.0   # Chiều rộng thanh trượt mặc định (CSS px)
KNOB_WIDTH = 64.0        # Chiều rộng nút kéo dự phòng (CSS px) nếu không tách được thẻ con từ DOM
TOTAL_REL_DEG = 360.0    # 360.0 nếu kéo max mỗi vòng xoay 180°; đổi 720.0 nếu mỗi vòng xoay 360°


# =========================================================
# 2. ĐỌC & XÓA ẢNH TỪ SQLITE
# =========================================================
def load_image_from_db(db_path: str = DB_PATH, record_name: str = RECORD_NAME) -> tuple[np.ndarray, int, dict]:
    """Đọc bản ghi mới nhất từ bảng captcha_screens và giải mã image_blob sang ảnh OpenCV."""
    if not Path(db_path).exists():
        raise FileNotFoundError(f"Không tìm thấy file database: {db_path}")

    with sqlite3.connect(db_path, timeout=5.0) as conn:
        row = conn.execute(
            f"""
            SELECT rowid, image_blob, mime_type, page_url, captured_at
            FROM {TABLE_NAME}
            WHERE name = ?
            ORDER BY captured_at DESC, rowid DESC
            LIMIT 1
            """,
            (record_name,),
        ).fetchone()

    if row is None or row[1] is None:
        raise ValueError(f"Không có dữ liệu ảnh cho name='{record_name}' trong bảng {TABLE_NAME}.")

    rowid, image_blob, mime_type, page_url, captured_at = row
    buf = np.frombuffer(image_blob, dtype=np.uint8)
    img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Không thể giải mã image_blob thành ảnh (dữ liệu hỏng hoặc sai định dạng).")

    meta = {
        "rowid": rowid,
        "mime_type": mime_type,
        "page_url": page_url,
        "captured_at": captured_at,
    }
    return img, rowid, meta


def delete_record_from_db(db_path: str, rowid: int) -> None:
    """Xóa bản ghi ảnh khỏi bảng captcha_screens sau khi đã xử lý xong."""
    with sqlite3.connect(db_path, timeout=5.0) as conn:
        conn.execute(f"DELETE FROM {TABLE_NAME} WHERE rowid = ?", (rowid,))
        conn.commit()


# =========================================================
# 3. XỬ LÝ ẢNH OPENCV: TÌM CẶP VÒNG TRÒN & TÍNH GÓC LỆCH
# =========================================================
def _score_dual_circle(img: np.ndarray, cx: int, cy: int, r_out: int) -> tuple[float, int]:
    """Chấm điểm ứng viên hình tròn dựa trên viền ngoài, rãnh cắt vòng trong và nền card."""
    h, w = img.shape[:2]
    pad = max(12, int(r_out * 0.14))
    if cx - r_out - pad < 0 or cy - r_out - pad < 0 or cx + r_out + pad >= w or cy + r_out + pad >= h:
        pad = 2
        if cx - r_out - pad < 0 or cy - r_out - pad < 0 or cx + r_out + pad >= w or cy + r_out + pad >= h:
            return -1.0, 0

    half = r_out + pad
    patch = img[cy - half : cy + half, cx - half : cx + half]
    ph, pw = patch.shape[:2]
    c = (pw // 2, ph // 2)
    max_r = min(c[0], c[1], pw - c[0], ph - c[1])
    if max_r < r_out + 2:
        return -1.0, 0

    polar = cv2.warpPolar(
        patch,
        dsize=(max_r, 180),
        center=c,
        maxRadius=max_r,
        flags=cv2.WARP_POLAR_LINEAR + cv2.INTER_LINEAR,
    )
    polar_lab = cv2.cvtColor(polar, cv2.COLOR_BGR2LAB).astype(np.float32)

    radial_grad = np.linalg.norm(np.diff(polar_lab, axis=1), axis=2)
    med_profile = np.median(radial_grad, axis=0)

    o_lo = max(1, r_out - 4)
    o_hi = min(len(med_profile), r_out + 4)
    outer_peak = float(np.max(med_profile[o_lo:o_hi])) if o_hi > o_lo else 0.0

    i_lo = max(2, int(r_out * 0.45))
    i_hi = min(len(med_profile) - 1, int(r_out * 0.78))
    if i_hi <= i_lo:
        return -1.0, 0

    inner_slice = med_profile[i_lo:i_hi]
    best_r_in = i_lo + int(np.argmax(inner_slice))
    inner_peak = float(np.max(inner_slice))
    baseline = float(np.median(inner_slice)) + 1.0
    seam_prominence = inner_peak / baseline

    bg_bonus = 1.0
    if pad >= 10 and r_out + 10 < max_r:
        lr_rows = np.r_[0:15, 75:105, 165:180]
        bg_ring = polar_lab[lr_rows, r_out + 4 : r_out + 10]
        bg_std = float(np.mean(np.std(bg_ring, axis=(0, 1))))
        bg_bonus = 1.0 / (1.0 + bg_std / 8.0)

    score = (outer_peak * 0.4 + inner_peak * 1.2) * seam_prominence * (0.5 + bg_bonus)
    return score, best_r_in


def find_dual_circle_in_screen(
    full_img: np.ndarray,
    scale_hint: float | None = None,
) -> tuple[int, int, int, int]:
    """Tìm tâm (cx, cy), bán kính ngoài (r_out) và bán kính trong (r_in) trên ảnh."""
    H, W = full_img.shape[:2]

    if abs(W - H) <= 6 and W <= 600:
        cx, cy = W // 2, H // 2
        r_out = min(cx, cy) - 1
        _, r_in = _score_dual_circle(full_img, cx, cy, r_out)
        return cx, cy, r_out, r_in

    if scale_hint is not None:
        r_min = int((CIRCLE_DIAMETER / 2.0) * scale_hint * 0.85)
        r_max = int((CIRCLE_DIAMETER / 2.0) * scale_hint * 1.15)
    else:
        r_min, r_max = 75, 240

    ds = 0.5 if max(H, W) > 900 else 1.0
    work = cv2.resize(full_img, (int(W * ds), int(H * ds)), interpolation=cv2.INTER_AREA) if ds < 1.0 else full_img
    gray = cv2.GaussianBlur(cv2.cvtColor(work, cv2.COLOR_BGR2GRAY), (5, 5), 1.5)

    raw_candidates = []
    for p2 in (35, 25, 18):
        circles = cv2.HoughCircles(
            gray,
            cv2.HOUGH_GRADIENT,
            dp=1.2,
            minDist=max(20, int(60 * ds)),
            param1=90,
            param2=p2,
            minRadius=max(15, int(r_min * ds)),
            maxRadius=max(20, int(r_max * ds)),
        )
        if circles is not None:
            for c in circles[0][:50]:
                raw_candidates.append((
                    int(round(c[0] / ds)),
                    int(round(c[1] / ds)),
                    int(round(c[2] / ds)),
                ))
            if len(raw_candidates) >= 15:
                break

    if not raw_candidates:
        raise ValueError(f"Không tìm thấy hình tròn nào trong ảnh {W}x{H}. Thử truyền scale_hint=1.0 hoặc 1.25.")

    best_coarse = None
    best_score = -1.0
    for cx, cy, r_out in raw_candidates:
        score, r_in = _score_dual_circle(full_img, cx, cy, r_out)
        if score > best_score:
            best_score = score
            best_coarse = (cx, cy, r_out, r_in)

    if best_coarse is None or best_score <= 0:
        raise ValueError("Đã thấy hình tròn nhưng không xác định được rãnh cắt vòng trong.")

    # Tinh chỉnh ở độ phân giải gốc 1.0x
    cx0, cy0, r0, _ = best_coarse
    margin = int(r0 * 1.3)
    x1, y1 = max(0, cx0 - margin), max(0, cy0 - margin)
    x2, y2 = min(W, cx0 + margin), min(H, cy0 + margin)
    roi = full_img[y1:y2, x1:x2]

    roi_gray = cv2.GaussianBlur(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY), (5, 5), 1.5)
    fine_circles = cv2.HoughCircles(
        roi_gray,
        cv2.HOUGH_GRADIENT,
        dp=1.0,
        minDist=max(10, int(r0 * 0.5)),
        param1=80,
        param2=22,
        minRadius=int(r0 * 0.90),
        maxRadius=int(r0 * 1.10),
    )

    best_final = best_coarse
    best_final_score = best_score
    if fine_circles is not None:
        for fc in fine_circles[0][:10]:
            fx = x1 + int(round(fc[0]))
            fy = y1 + int(round(fc[1]))
            fr = int(round(fc[2]))
            sc, fr_in = _score_dual_circle(full_img, fx, fy, fr)
            if sc > best_final_score:
                best_final_score = sc
                best_final = (fx, fy, fr, fr_in)

    return best_final


def solve_image(
    full_img: np.ndarray,
    knob_width: float = KNOB_WIDTH,
    total_rel_deg: float = TOTAL_REL_DEG,
    scale_hint: float | None = None,
    inner_radius_css: float | None = None,
    angle_steps: int = 360,
    save_debug: bool = False,
) -> dict:
    """Tính góc lệch (vòng trong CW, vòng ngoài CCW) và khoảng cách kéo thanh trượt."""
    H, W = full_img.shape[:2]

    cx, cy, r_out, _ = find_dual_circle_in_screen(full_img, scale_hint=scale_hint)
    scale = (2.0 * r_out) / CIRCLE_DIAMETER

    x1, y1 = max(0, cx - r_out), max(0, cy - r_out)
    x2, y2 = min(W, cx + r_out), min(H, cy + r_out)
    crop = full_img[y1:y2, x1:x2]
    ch, cw = crop.shape[:2]
    c = (cw // 2, ch // 2)
    max_r = min(c[0], c[1], cw - c[0], ch - c[1])

    polar_bgr = cv2.warpPolar(
        crop,
        dsize=(max_r, angle_steps),
        center=c,
        maxRadius=max_r,
        flags=cv2.WARP_POLAR_LINEAR + cv2.INTER_LINEAR,
    )
    polar_lab = cv2.cvtColor(polar_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)

    gap = max(2, int(round(2 * scale)))
    band = max(3, int(round(3 * scale)))

    if inner_radius_css is not None:
        r = int(round(inner_radius_css * scale))
    else:
        start_r = max(gap + band + 1, int(max_r * 0.40))
        end_r = min(max_r - gap - band - 1, int(max_r * 0.80))
        radial_grad = np.linalg.norm(np.diff(polar_lab, axis=1), axis=2)
        r = start_r + int(np.argmax(np.median(radial_grad, axis=0)[start_r:end_r]))

    in_start = max(0, r - gap - band)
    in_end = max(in_start + 1, r - gap)
    out_start = min(max_r - 1, r + gap)
    out_end = min(max_r, max(out_start + 1, r + gap + band))

    inner_seam = polar_lab[:, in_start:in_end].mean(axis=1)
    outer_seam = polar_lab[:, out_start:out_end].mean(axis=1)
    inner_edge = np.roll(inner_seam, -1, axis=0) - inner_seam
    outer_edge = np.roll(outer_seam, -1, axis=0) - outer_seam

    best_shift = 0
    min_loss = float("inf")
    for shift in range(angle_steps):
        s_in = np.roll(inner_seam, shift, axis=0)
        s_edge = np.roll(inner_edge, shift, axis=0)
        loss = np.mean(np.abs(s_in - outer_seam)) + 0.5 * np.mean(np.abs(s_edge - outer_edge))
        if loss < min_loss:
            min_loss = loss
            best_shift = shift

    target_rel_deg = (best_shift / angle_steps) * 360.0
    progress = float(np.clip(target_rel_deg / total_rel_deg, 0.0, 1.0))

    max_slider_px = SLIDER_TRACK_W - knob_width
    drag_css_px = progress * max_slider_px
    drag_screen_px = drag_css_px * scale

    if save_debug:
        out_dir = Path(__file__).parent
        debug_full = full_img.copy()
        cv2.circle(debug_full, (cx, cy), r_out, (0, 255, 0), 3)
        cv2.circle(debug_full, (cx, cy), r, (0, 0, 255), 2)
        cv2.circle(debug_full, (cx, cy), 4, (255, 0, 0), -1)
        cv2.imwrite(str(out_dir / "debug_fullscreen.png"), debug_full)

        half_angle = target_rel_deg / 2.0
        rot_in = cv2.warpAffine(crop, cv2.getRotationMatrix2D(c, -half_angle, 1.0), (cw, ch))
        rot_out = cv2.warpAffine(crop, cv2.getRotationMatrix2D(c, +half_angle, 1.0), (cw, ch))
        mask = np.zeros((ch, cw), dtype=np.uint8)
        cv2.circle(mask, c, r, 255, -1)
        preview = rot_out.copy()
        preview[mask == 255] = rot_in[mask == 255]
        cv2.imwrite(str(out_dir / "debug_aligned.png"), preview)

    return {
        "image_size": f"{W}x{H}",
        "circle_center_screen": (cx, cy),
        "outer_radius_screen": r_out,
        "scale_detected": round(scale, 2),
        "inner_radius_css": round(r / scale, 1),
        "target_rel_deg": round(target_rel_deg, 2),
        "drag_percent": round(progress * 100.0, 2),
        "drag_css_px": round(drag_css_px, 2),
        "drag_screen_px": round(drag_screen_px, 2),
    }


def solve_from_db(
    db_path: str = DB_PATH,
    record_name: str = RECORD_NAME,
    delete_after: bool = False,
    **kwargs,
) -> dict:
    """Đọc ảnh từ SQLite, tính khoảng cách kéo và tùy chọn xóa bản ghi sau khi xong."""
    full_img, rowid, meta = load_image_from_db(db_path, record_name)
    res = solve_image(full_img, **kwargs)
    res["captured_at"] = meta["captured_at"]

    if delete_after:
        delete_record_from_db(db_path, rowid)

    return res


# =========================================================
# 4. ĐIỀU KHIỂN CHUỘT PLAYWRIGHT (BẢN ASYNC - TỰ ĐO DOM)
# =========================================================
async def _find_track_and_knob_async(
    page: Page,
    selector: str,
    fallback_knob_w: float = KNOB_WIDTH,
    timeout_ms: int = 10000,
) -> tuple[dict | None, dict]:
    """Tự tìm đồng thời bounding_box của thanh trượt (track) và nút mũi tên (knob)."""
    deadline = time.time() + timeout_ms / 1000.0

    async def _inspect(root):
        loc = root.locator(selector).first
        if await loc.count() == 0 or not await loc.is_visible():
            return None
        box = await loc.bounding_box()
        if not box or box["width"] <= 0 or box["height"] <= 0:
            return None

        # Trường hợp 1: selector trỏ vào nguyên thanh trượt (w > 120) -> tìm thẻ nút kéo nằm bên trong
        if box["width"] > 120:
            knob_box = None
            children = loc.locator(":scope > *")
            cnt = await children.count()
            for idx in range(cnt):
                child = children.nth(idx)
                if not await child.is_visible():
                    continue
                cbox = await child.bounding_box()
                if cbox and 30 <= cbox["width"] <= 110 and cbox["height"] >= box["height"] * 0.6:
                    if knob_box is None or cbox["x"] < knob_box["x"]:
                        knob_box = cbox

            # Nếu nút nằm lồng sâu hơn 1 cấp (chứa thẻ svg mũi tên), lấy thẻ cha trực tiếp của svg
            if knob_box is None:
                svg_parent = loc.locator("svg").first.locator("..")
                if await svg_parent.count() > 0:
                    pbox = await svg_parent.bounding_box()
                    if pbox and 30 <= pbox["width"] <= 110:
                        knob_box = pbox

            # Dự phòng nếu không tách được thẻ con
            if knob_box is None:
                knob_box = {
                    "x": box["x"],
                    "y": box["y"],
                    "width": fallback_knob_w,
                    "height": box["height"],
                }
            return box, knob_box

        # Trường hợp 2: selector trỏ thẳng vào nút mũi tên (w <= 120) -> tìm thẻ cha làm track
        parent = loc.locator("..")
        track_box = None
        if await parent.count() > 0:
            pbox = await parent.bounding_box()
            if pbox and pbox["width"] > 120:
                track_box = pbox
        return track_box, box

    while time.time() < deadline:
        found = await _inspect(page)
        if found:
            return found

        for frame in page.frames:
            if frame == page.main_frame:
                continue
            found = await _inspect(frame)
            if found:
                return found

        await asyncio.sleep(0.2)

    raise TimeoutError(f"Không tìm thấy thanh trượt hoặc nút kéo với selector: {selector}")


async def drag_slider_async(
    page: Page,
    res: dict,
    selector: str = SLIDER_SELECTOR,
    knob_width: float = KNOB_WIDTH,
    duration_sec: float = 0.65,
) -> float:
    """Kéo thanh trượt theo đúng kích thước track & knob đo được từ DOM."""
    track_box, knob_box = await _find_track_and_knob_async(page, selector, fallback_knob_w=knob_width)

    track_w = track_box["width"] if track_box else SLIDER_TRACK_W
    real_knob_w = knob_box["width"]
    max_travel = max(1.0, track_w - real_knob_w)
    distance = (res["drag_percent"] / 100.0) * max_travel

    print(f"[Slider] Track w={track_w:.1f}, Knob w={real_knob_w:.1f}, Max travel={max_travel:.1f}")

    # Nhấn đúng tâm nút mũi tên
    start_x = knob_box["x"] + real_knob_w / 2.0 + random.uniform(-2.0, 2.0)
    start_y = knob_box["y"] + knob_box["height"] / 2.0 + random.uniform(-2.0, 2.0)
    target_x = start_x + distance

    await page.mouse.move(start_x, start_y)
    await asyncio.sleep(random.uniform(0.08, 0.16))
    await page.mouse.down()
    await asyncio.sleep(random.uniform(0.05, 0.12))

    steps = max(20, int(abs(distance) / 4))
    step_delay = duration_sec / steps

    for i in range(1, steps + 1):
        t = i / steps
        eased = 1.0 - (1.0 - t) ** 3
        cur_x = start_x + distance * eased
        jitter_y = math.sin(t * math.pi) * random.uniform(-1.5, 1.5)
        await page.mouse.move(cur_x, start_y + jitter_y)
        await asyncio.sleep(step_delay * random.uniform(0.6, 1.4))

    await page.mouse.move(target_x, start_y)
    await asyncio.sleep(random.uniform(0.10, 0.22))
    await page.mouse.up()

    print(f"[Slider] Đã kéo {distance:.2f} px ({res['drag_percent']}%)")
    return round(distance, 2)


async def solve_and_drag_from_db_async(
    page: Page,
    db_path: str = DB_PATH,
    record_name: str = RECORD_NAME,
    selector: str = SLIDER_SELECTOR,
    knob_width: float = KNOB_WIDTH,
    total_rel_deg: float = TOTAL_REL_DEG,
    delete_after: bool = True,
    duration_sec: float = 0.65,
    save_debug: bool = False,
) -> dict:
    """Đọc ảnh từ SQLite (chạy ở thread phụ không chặn event loop) rồi kéo thanh trượt."""
    res = await asyncio.to_thread(
        solve_from_db,
        db_path=db_path,
        record_name=record_name,
        delete_after=delete_after,
        knob_width=knob_width,
        total_rel_deg=total_rel_deg,
        save_debug=save_debug,
    )
    dragged_px = await drag_slider_async(
        page=page,
        res=res,
        selector=selector,
        knob_width=knob_width,
        duration_sec=duration_sec,
    )
    res["dragged_css_px"] = dragged_px
    return res


# =========================================================
# 5. CHẠY TEST ĐỘC LẬP TÍNH TOÁN TỪ DB (KHÔNG CẦN MỞ TRÌNH DUYỆT)
# =========================================================
if __name__ == "__main__":
    result = solve_from_db(
        db_path=DB_PATH,
        record_name=RECORD_NAME,
        delete_after=False,  # Đổi thành True nếu muốn test xong tự xóa bản ghi trong DB
        save_debug=False,    # Đổi thành True nếu muốn xuất ảnh debug kiểm tra
    )
    for k, v in result.items():
        print(f"{k:22s}: {v}")