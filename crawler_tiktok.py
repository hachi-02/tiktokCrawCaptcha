"""Real TikTok Web crawler with Visual Animated SVG Spider UI choreography & Network Interception."""

from __future__ import annotations
from slider_solver import DB_PATH, solve_and_drag_from_db_async
import asyncio
import ctypes
from ctypes import wintypes
import json
import os
import random
import re
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote

from playwright.async_api import BrowserContext, Page, Response, async_playwright

from db import clear_captcha_screen, save_captcha_screen
from job_manager import CrawlTaskError, execute_with_retry
from regions import REGIONS
from spider_overlay import (
    ensure_spider,
    install_spider,
    spider_clear_highlight,
    spider_crawl_to_locator,
    spider_park_for_captcha,
    spider_say,
    spider_update_basket,
)

BASE_DIR = Path(__file__).resolve().parent
BROWSER_PROFILE_DIR = BASE_DIR / "data" / "tiktok_browser_profile"

_browser_lock = asyncio.Lock()

KolBundle = tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]


def _run_coro_in_new_proactor_loop(coro_fn: Callable[..., Awaitable[Any]], *args: Any, **kwargs: Any) -> Any:
    """Execute a Playwright coroutine inside a dedicated ProactorEventLoop on Windows."""
    loop = asyncio.ProactorEventLoop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro_fn(*args, **kwargs))
    finally:
        try:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
        except Exception:
            pass
        loop.close()


async def _run_on_proactor_if_needed(coro_fn: Callable[..., Awaitable[Any]], *args: Any, **kwargs: Any) -> Any:
    """Bridge Playwright onto a Windows ProactorEventLoop when uvicorn --reload forces SelectorEventLoop."""
    if sys.platform == "win32" and isinstance(asyncio.get_running_loop(), asyncio.SelectorEventLoop):
        return await asyncio.to_thread(_run_coro_in_new_proactor_loop, coro_fn, *args, **kwargs)
    return await coro_fn(*args, **kwargs)


async def _launch_persistent_context(p, *, headless: bool = False) -> BrowserContext:
    """Open real Chrome/Edge maximized with native sandbox enabled (no warning banner) and Visual Spider."""
    BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    common_args: dict[str, Any] = {
        "user_data_dir": str(BROWSER_PROFILE_DIR),
        "headless": headless,
        "chromium_sandbox": True,
        "ignore_default_args": ["--enable-automation", "--no-sandbox"],
        "locale": "vi-VN",
        "timezone_id": "Asia/Ho_Chi_Minh",
        "args": [
            "--start-maximized",
            "--window-position=0,0",
            "--no-default-browser-check",
            "--no-first-run",
        ],
    }
    if headless:
        common_args["viewport"] = {"width": 1920, "height": 1080}
    else:
        # Allow page viewport to fill the entire maximized screen without fixed 1366x820 borders
        common_args["no_viewport"] = True

    ctx: BrowserContext | None = None
    for channel in ("chrome", "msedge", None):
        try:
            if channel:
                ctx = await p.chromium.launch_persistent_context(channel=channel, **common_args)
            else:
                ctx = await p.chromium.launch_persistent_context(**common_args)
            break
        except Exception:
            continue

    if ctx is None:
        raise CrawlTaskError(
            "BROWSER_ERROR",
            "Không thể khởi động trình duyệt Chrome/Edge hoặc hồ sơ trình duyệt đang bị khóa.",
            is_fatal_session=True,
        )

    await install_spider(ctx)
    return ctx


def _get_descendant_pids_win32(root_pid: int) -> set[int]:
    """Return all child/descendant process IDs spawned under root_pid on Windows."""
    if sys.platform != "win32":
        return set()

    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return set()

    children_map: dict[int, list[int]] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                children_map.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
                if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snap)

    descendants: set[int] = set()
    stack = list(children_map.get(root_pid, []))
    while stack:
        pid = stack.pop()
        if pid not in descendants:
            descendants.add(pid)
            stack.extend(children_map.get(pid, []))
    return descendants


def _pop_crawler_browser_to_front_win32(*, release_topmost: bool = True) -> int:
    """Maximize and bring Playwright's child Chrome/Edge window directly in front on 64-bit Windows."""
    if sys.platform != "win32":
        return 0
    try:
        child_pids = _get_descendant_pids_win32(os.getpid())
        if not child_pids:
            return 0

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]

        matched_hwnds: list[int] = []

        def _enum_cb(hwnd, _lparam):
            if not hwnd or not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) not in child_pids:
                return True
            cls_buf = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls_buf, 64)
            if cls_buf.value == "Chrome_WidgetWin_1":
                matched_hwnds.append(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)

        HWND_TOPMOST = wintypes.HWND(-1)
        HWND_NOTOPMOST = wintypes.HWND(-2)
        SWP_FLAGS = 0x0001 | 0x0002 | 0x0040  # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW

        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        cur_tid = kernel32.GetCurrentThreadId()

        for hwnd in matched_hwnds:
            target_tid = user32.GetWindowThreadProcessId(hwnd, None)
            attached_fg = False
            attached_cur = False
            try:
                if fg_tid and fg_tid != target_tid:
                    attached_fg = bool(user32.AttachThreadInput(fg_tid, target_tid, True))
                if cur_tid and cur_tid != target_tid:
                    attached_cur = bool(user32.AttachThreadInput(cur_tid, target_tid, True))

                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
                user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_FLAGS)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                if release_topmost:
                    user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_FLAGS)
            finally:
                if attached_cur:
                    user32.AttachThreadInput(cur_tid, target_tid, False)
                if attached_fg:
                    user32.AttachThreadInput(fg_tid, target_tid, False)

        return len(matched_hwnds)
    except Exception:
        return 0


async def _focus_and_maximize_window(context: BrowserContext, page: Page) -> None:
    """Force Chrome window to maximized full-screen state and pop it directly in front on Windows."""
    try:
        cdp = await context.new_cdp_session(page)
        win = await cdp.send("Browser.getWindowForTarget")
        win_id = win.get("windowId")
        if win_id is not None:
            await cdp.send(
                "Browser.setWindowBounds",
                {"windowId": win_id, "bounds": {"windowState": "maximized"}},
            )
        await cdp.detach()
    except Exception:
        pass

    try:
        await page.bring_to_front()
    except Exception:
        pass

    # Retry briefly over ~0.6s while Chrome finishes creating its Win32 top-level window
    for step in range(4):
        count = _pop_crawler_browser_to_front_win32(release_topmost=(step == 3))
        await asyncio.sleep(0.15)
        if count > 0 and step >= 1:
            _pop_crawler_browser_to_front_win32(release_topmost=True)
            break

    await ensure_spider(page)
    await spider_say(page, "Đã mở toàn màn hình — Nhện chuẩn bị bắt đầu crawl...", mood="info")
    await asyncio.sleep(0.55)


async def _is_real_captcha_visible(page: Page) -> bool:
    """Read-only DOM check verifying whether an actual CAPTCHA dialog (>=180x150) is visible."""
    try:
        return bool(
            await page.evaluate(
                """() => {
                    const selectors = [
                        '#captcha_container',
                        '.captcha-verify-container',
                        '.secsdk-captcha-wrapper',
                        'iframe[src*="captcha"]',
                        '#tiktok-verify-ele > *'
                    ];
                    for (const sel of selectors) {
                        const nodes = document.querySelectorAll(sel);
                        for (const el of nodes) {
                            const style = window.getComputedStyle(el);
                            if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') < 0.05) {
                                continue;
                            }
                            const r = el.getBoundingClientRect();
                            if (r.width >= 180 && r.height >= 150) {
                                return true;
                            }
                        }
                    }
                    return false;
                }"""
            )
        )
    except Exception:
        return False


async def _get_captcha_image_signature(page: Page) -> str:
    """Read-only signature of visible CAPTCHA image src URLs so refreshes can be detected."""
    srcs_set: set[str] = set()
    try:
        main_srcs = await page.evaluate(
            """() => {
                const selectors = [
                    '#captcha_container img',
                    '.captcha-verify-container img',
                    '.secsdk-captcha-wrapper img',
                    '#tiktok-verify-ele img'
                ];
                const seen = new Set();
                for (const sel of selectors) {
                    const imgs = document.querySelectorAll(sel);
                    for (const img of imgs) {
                        const style = window.getComputedStyle(img);
                        if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') < 0.05) {
                            continue;
                        }
                        const r = img.getBoundingClientRect();
                        if (r.width >= 40 && r.height >= 40) {
                            const src = img.currentSrc || img.src || '';
                            if (src) seen.add(src);
                        }
                    }
                }
                return Array.from(seen);
            }"""
        )
        if isinstance(main_srcs, list):
            for s in main_srcs:
                if s:
                    srcs_set.add(str(s))
    except Exception:
        pass

    for frame in getattr(page, "frames", []) or []:
        try:
            frame_url = (getattr(frame, "url", "") or "").lower()
            if "captcha" not in frame_url and "verify" not in frame_url:
                continue
            frame_srcs = await frame.evaluate(
                """() => {
                    const seen = new Set();
                    const imgs = document.querySelectorAll('img');
                    for (const img of imgs) {
                        const style = window.getComputedStyle(img);
                        if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') < 0.05) {
                            continue;
                        }
                        const r = img.getBoundingClientRect();
                        if (r.width >= 40 && r.height >= 40) {
                            const src = img.currentSrc || img.src || '';
                            if (src) seen.add(src);
                        }
                    }
                    return Array.from(seen);
                }"""
            )
            if isinstance(frame_srcs, list):
                for s in frame_srcs:
                    if s:
                        srcs_set.add(str(s))
        except Exception:
            continue

    return "|".join(sorted(srcs_set)) if srcs_set else ""


async def _refresh_captcha_screen_in_db(
    page: Page,
    captcha_db_path: str | Path | None = None,
) -> bool:
    """Clear the old 'screen' entry and save the latest CAPTCHA webpage screenshot."""
    try:
        clear_captcha_screen("screen", db_path=captcha_db_path)
        png_bytes = await page.screenshot(type="png")
        if not png_bytes:
            return False
        save_captcha_screen(
            png_bytes,
            name="screen",
            page_url=getattr(page, "url", "") or "",
            db_path=captcha_db_path,
        )
        return True
    except Exception:
        return False


async def _check_ui_verification_gate(
    page: Page,
    wait_seconds: int = 90,
    progress_cb: Callable[[str], None] | None = None,
    captcha_db_path: str | Path | None = None,
    max_auto_attempts: int = 5,
) -> None:
    """Park the spider safely at corner if TikTok displays a CAPTCHA; capture 'screen', auto-drag and wait."""
    if not await _is_real_captcha_visible(page):
        return

    try:
        await page.bring_to_front()
    except Exception:
        pass

    await spider_park_for_captcha(
        page,
        f"Tạm nghỉ chờ xử lý xác minh CAPTCHA ({wait_seconds}s)...",
    )
    await asyncio.sleep(0.8)

    last_img_sig = await _get_captcha_image_signature(page)
    # [SỬA] Hứng biến `saved` phòng trường hợp _refresh_captcha_screen_in_db trả về dict chứa db_path
    saved = await _refresh_captcha_screen_in_db(page, captcha_db_path=captcha_db_path)

    # ==================== [THÊM - KHỐI 1: HÀM PHỤ TỰ KÉO] ====================
    def _resolve_db_path(saved_info: Any) -> str:
        if isinstance(saved_info, dict) and saved_info.get("db_path"):
            return str(saved_info["db_path"])
        if captcha_db_path:
            return str(captcha_db_path)
        return DB_PATH

    auto_attempts = 0

    async def _try_auto_drag(saved_info: Any) -> bool:
        nonlocal auto_attempts
        if auto_attempts >= max_auto_attempts:
            return False

        auto_attempts += 1
        target_db = _resolve_db_path(saved_info)
        try:
            res = await solve_and_drag_from_db_async(
                page,
                db_path=target_db,
                record_name="screen",
                delete_after=True,
            )
            if progress_cb:
                progress_cb(
                    f"Tự kéo CAPTCHA lần {auto_attempts}/{max_auto_attempts}: "
                    f"{res['drag_percent']}% ({res['dragged_css_px']} px)"
                )
            # Chờ TikTok chấm kết quả sau khi thả chuột
            await asyncio.sleep(1.5)
            return True
        except Exception as exc:
            if progress_cb:
                progress_cb(
                    f"Tự kéo CAPTCHA lần {auto_attempts} lỗi ({exc}) — tiếp tục chờ..."
                )
            return False
    # =========================================================================

    if progress_cb:
        progress_cb(
            f"TikTok hiện bảng xác minh — đã chụp 'screen' lưu tạm vào data/captcha_screen.db. Đang thử tự kéo ({wait_seconds}s)..."
        )

    # ==================== [THÊM - KHỐI 2: TỰ KÉO LẦN ĐẦU] ====================
    await _try_auto_drag(saved)
    if not await _is_real_captcha_visible(page):
        await spider_say(page, "Đã xác minh xong! Nhện tiếp tục bò săn dữ liệu...", mood="success")
        await asyncio.sleep(0.8)
        return
    # =========================================================================

    for elapsed in range(wait_seconds):
        remaining = wait_seconds - elapsed
        if elapsed > 0 and elapsed % 3 == 0:
            await spider_park_for_captcha(
                page,
                f"Tạm nghỉ chờ sếp kéo xác minh CAPTCHA ({remaining}s)...",
            )
        await asyncio.sleep(1)
        if not await _is_real_captcha_visible(page):
            await spider_say(page, "Đã xác minh xong! Nhện tiếp tục bò săn dữ liệu...", mood="success")
            await asyncio.sleep(0.8)
            return

        current_img_sig = await _get_captcha_image_signature(page)
        if current_img_sig and current_img_sig != last_img_sig:
            last_img_sig = current_img_sig
            await asyncio.sleep(0.8)  # [SỬA] Tăng từ 0.4 -> 0.8 để ảnh CAPTCHA mới render nét hẳn
            saved = await _refresh_captcha_screen_in_db(page, captcha_db_path=captcha_db_path)  # [SỬA] Thêm `saved =`
            if progress_cb:
                progress_cb(
                    f"Phát hiện ảnh CAPTCHA mới — đã xóa ảnh cũ và cập nhật 'screen' trong data/captcha_screen.db ({remaining}s)..."
                )

            # ==================== [THÊM - KHỐI 3: TỰ KÉO LẠI VỚI ẢNH MỚI] ====================
            if auto_attempts < max_auto_attempts:
                await _try_auto_drag(saved)
                if not await _is_real_captcha_visible(page):
                    await spider_say(page, "Đã xác minh xong! Nhện tiếp tục bò săn dữ liệu...", mood="success")
                    await asyncio.sleep(0.8)
                    return
            # =================================================================================

    raise CrawlTaskError(
        "SESSION_AUTH_REQUIRED",
        "TikTok đang hiển thị hộp thoại xác minh trên trình duyệt quá 90 giây chưa được xác thực tay. Vui lòng thử lại hoặc kiểm tra phiên đăng nhập.",
        is_fatal_session=True,
    )

def _normalize_video_item(item: dict[str, Any], username: str) -> dict[str, Any] | None:
    vid = str(item.get("id") or "")
    if not vid:
        return None
    stats = item.get("stats") or item.get("statsV2") or {}
    video_meta = item.get("video") or {}
    return {
        "video_id": vid,
        "desc": str(item.get("desc") or ""),
        "create_time": int(item.get("createTime") or 0),
        "views": int(stats.get("playCount") or 0),
        "likes": int(stats.get("diggCount") or 0),
        "comments": int(stats.get("commentCount") or 0),
        "shares": int(stats.get("shareCount") or 0),
        "collects": int(stats.get("collectCount") or 0),
        "cover_url": str(video_meta.get("cover") or video_meta.get("originCover") or ""),
        "video_url": f"https://www.tiktok.com/@{username}/video/{vid}",
    }


def _extract_candidates_from_payload(
    payload: dict[str, Any],
    min_followers: int,
    existing_usernames: set[str],
    candidates: dict[str, dict[str, Any]],
) -> None:
    """Parse candidate authors from /api/search/* or /api/challenge/item_list JSON payloads."""
    items: list[dict[str, Any]] = []
    if isinstance(payload.get("itemList"), list):
        items.extend(payload["itemList"])
    if isinstance(payload.get("data"), list):
        for entry in payload["data"]:
            if isinstance(entry, dict):
                if isinstance(entry.get("item"), dict):
                    items.append(entry["item"])
                elif entry.get("id") and entry.get("author"):
                    items.append(entry)

    for item in items:
        author = item.get("author") or {}
        stats = item.get("authorStats") or {}
        uname = str(author.get("uniqueId") or "").strip().lower()
        followers = int(stats.get("followerCount") or 0)
        if not uname or uname in existing_usernames or uname in candidates:
            continue
        if followers < min_followers:
            continue
        candidates[uname] = {
            "username": uname,
            "sec_uid": str(author.get("secUid") or ""),
            "nickname": str(author.get("nickname") or uname),
            "bio": str(author.get("signature") or ""),
            "avatar_url": str(author.get("avatarMedium") or author.get("avatarThumb") or ""),
            "follower_count": followers,
            "heart_count": int(stats.get("heartCount") or 0),
            "video_count": int(stats.get("videoCount") or 0),
        }

    for u_entry in payload.get("user_list") or []:
        if not isinstance(u_entry, dict):
            continue
        ui = u_entry.get("user_info") or u_entry
        uname = str(ui.get("unique_id") or ui.get("uniqueId") or "").strip().lower()
        followers = int(ui.get("follower_count") or ui.get("followerCount") or 0)
        if not uname or uname in existing_usernames or uname in candidates:
            continue
        if followers < min_followers:
            continue
        candidates[uname] = {
            "username": uname,
            "sec_uid": str(ui.get("sec_uid") or ""),
            "nickname": str(ui.get("nickname") or uname),
            "bio": str(ui.get("signature") or ""),
            "avatar_url": "",
            "follower_count": followers,
            "heart_count": int(ui.get("total_favorited") or 0),
            "video_count": int(ui.get("aweme_count") or 0),
        }


async def _find_visible_search_input(page: Page):
    input_selectors = (
        'input[data-e2e="search-user-input"]',
        'form[action*="/search"] input',
        'input[type="search"]',
        'input[placeholder*="Tìm kiếm"]',
        'input[placeholder*="Search"]',
    )
    for sel in input_selectors:
        loc = page.locator(sel).first
        try:
            if await loc.count() > 0 and await loc.is_visible(timeout=500):
                return loc
        except Exception:
            continue
    return None


async def _perform_spider_search_keyword(
    page: Page,
    keyword: str,
    progress_cb: Callable[[str], None] | None = None,
) -> None:
    """Have the Spider crawl to TikTok's search bar, click it, type keyword live, and press Enter."""
    if not page.url.startswith("https://www.tiktok.com"):
        resp = await page.goto("https://www.tiktok.com", wait_until="domcontentloaded", timeout=28000)
        if resp and resp.status == 429:
            raise CrawlTaskError("RATE_LIMIT_429", "TikTok giới hạn tốc độ truy cập (HTTP 429).")
        await ensure_spider(page)
        await spider_say(page, "Chờ trang TikTok ổn định trước khi tìm kiếm...", mood="info")
        if progress_cb:
            progress_cb("Chờ trang TikTok ổn định trước khi tìm kiếm...")
        await asyncio.sleep(random.uniform(6.0, 8.5))

    await ensure_spider(page)
    await _check_ui_verification_gate(page, wait_seconds=90, progress_cb=progress_cb)

    search_input = await _find_visible_search_input(page)
    if search_input is None:
        # Try clicking TikTok's left-nav Search icon if search drawer is collapsed
        nav_triggers = (
            '[data-e2e="nav-search"]',
            'button[aria-label*="Tìm kiếm"]',
            'button[aria-label*="Search"]',
        )
        for trig_sel in nav_triggers:
            trig = page.locator(trig_sel).first
            try:
                if await trig.count() > 0 and await trig.is_visible(timeout=500):
                    await spider_crawl_to_locator(page, trig, "Bò tới nút mở khung tìm kiếm...", mood="scan")
                    await trig.click(timeout=2500)
                    await asyncio.sleep(random.uniform(1.2, 1.8))
                    search_input = await _find_visible_search_input(page)
                    if search_input is not None:
                        break
            except Exception:
                continue

    if search_input is not None:
        await spider_crawl_to_locator(page, search_input, "Đang bò tới ô tìm kiếm...", mood="scan", duration_ms=580)
        try:
            await asyncio.sleep(random.uniform(1.0, 1.6))
            await search_input.click(timeout=3000)
            await asyncio.sleep(random.uniform(0.6, 1.0))
            await page.keyboard.press("Control+A")
            await page.keyboard.press("Backspace")
            await spider_say(page, f"Đang nhập từ khóa: {keyword}", mood="info")
            await search_input.press_sequentially(keyword, delay=random.randint(110, 155))
            await asyncio.sleep(random.uniform(0.9, 1.5))
            await spider_say(page, f"Ấn Enter tìm: {keyword}", mood="success")
            await page.keyboard.press("Enter")
            await asyncio.sleep(random.uniform(4.5, 6.0))
            await _check_ui_verification_gate(page, wait_seconds=90, progress_cb=progress_cb)
            return
        except CrawlTaskError:
            raise
        except Exception:
            pass

    # Fallback navigation if search box DOM changed
    await spider_say(page, f"Mở kết quả tìm kiếm: {keyword}", mood="info")
    resp = await page.goto(
        f"https://www.tiktok.com/search?q={quote(keyword)}",
        wait_until="domcontentloaded",
        timeout=25000,
    )
    if resp and resp.status == 429:
        raise CrawlTaskError("RATE_LIMIT_429", "TikTok giới hạn tốc độ tìm kiếm (HTTP 429).")
    await asyncio.sleep(random.uniform(3.0, 4.2))
    await _check_ui_verification_gate(page, wait_seconds=90, progress_cb=progress_cb)


async def _spider_inspect_search_cards(
    page: Page,
    target_new: int,
    existing_usernames: set[str],
    candidates: dict[str, dict[str, Any]],
    progress_cb: Callable[[str], None] | None = None,
) -> None:
    """Visually crawl the Spider across search video cards while scrolling for new KOL candidates."""
    card_selector = (
        '[data-e2e="search_top-item"], '
        '[data-e2e="search-card-container"], '
        '[id^="column-item-video-container"]'
    )
    inspected_hrefs: set[str] = set()

    for scroll_round in range(3):
        await _check_ui_verification_gate(page, wait_seconds=90, progress_cb=progress_cb)
        cards = page.locator(card_selector)
        count = 0
        try:
            count = await cards.count()
        except Exception:
            count = 0

        crawled_in_round = 0
        for idx in range(min(count, 16)):
            if crawled_in_round >= 3:
                break
            card = cards.nth(idx)
            try:
                if not await card.is_visible(timeout=300):
                    continue
                user_link = card.locator('a[href*="/@"]').first
                href = (await user_link.get_attribute("href", timeout=400)) if await user_link.count() > 0 else f"card_{scroll_round}_{idx}"
                href = href or f"card_{scroll_round}_{idx}"
                if href in inspected_hrefs:
                    continue
                inspected_hrefs.add(href)

                m_user = re.search(r"/@([A-Za-z0-9._-]+)", href)
                card_user = m_user.group(1).lower() if m_user else ""

                if card_user and card_user in candidates:
                    fl = candidates[card_user]["follower_count"]
                    await spider_crawl_to_locator(
                        page,
                        card,
                        f"Bắt ứng viên mới @{card_user} ({fl:,} FL)!",
                        mood="success",
                        duration_ms=540,
                    )
                elif card_user and card_user in existing_usernames:
                    await spider_crawl_to_locator(
                        page,
                        card,
                        f"Bỏ qua @{card_user} (đã có trong kho)",
                        mood="skip",
                        duration_ms=420,
                    )
                else:
                    label = f"Đang rà video @{card_user}..." if card_user else "Đang rà thẻ video..."
                    await spider_crawl_to_locator(page, card, label, mood="scan", duration_ms=480)
                crawled_in_round += 1
            except Exception:
                continue

        if len(candidates) >= target_new:
            break

        await spider_clear_highlight(page)
        await spider_say(
            page,
            f"Cuộn trang tìm thêm KOL mới (đã thấy {len(candidates)}/{target_new} ứng viên)...",
            mood="info",
        )
        try:
            await page.mouse.wheel(0, 960)
        except Exception:
            await page.evaluate("window.scrollBy(0, 960)")
        await asyncio.sleep(random.uniform(2.4, 3.6))

    await spider_clear_highlight(page)


async def _fetch_single_kol_with_spider(
    page: Page,
    username: str,
    progress_cb: Callable[[str], None] | None = None,
) -> KolBundle:
    """Crawl onto @username's profile, 10 latest videos, and top video comment modals."""
    clean = username.lstrip("@").strip().lower()
    captured_user: dict[str, Any] = {}
    captured_videos: dict[str, dict[str, Any]] = {}
    captured_comments: dict[str, dict[str, Any]] = {}

    async def on_response(resp: Response) -> None:
        url = resp.url
        if resp.status == 429:
            return
        try:
            if "/api/user/detail" in url:
                data = await resp.json()
                ui = data.get("userInfo") or {}
                if ui.get("user"):
                    captured_user.update(ui)
            elif "/api/post/item_list" in url:
                data = await resp.json()
                for item in data.get("itemList") or []:
                    norm = _normalize_video_item(item, clean)
                    if norm:
                        captured_videos[norm["video_id"]] = norm
            elif "/api/comment/list" in url:
                data = await resp.json()
                for c in data.get("comments") or []:
                    cid = str(c.get("cid") or "")
                    text = str(c.get("text") or "").strip()
                    if not cid or not text:
                        continue
                    user_obj = c.get("user") or {}
                    captured_comments[cid] = {
                        "comment_id": cid,
                        "video_id": str(c.get("aweme_id") or ""),
                        "username": clean,
                        "author_name": str(user_obj.get("nickname") or user_obj.get("unique_id") or "Người xem"),
                        "comment_text": text,
                        "digg_count": int(c.get("digg_count") or 0),
                    }
        except Exception:
            pass

    listener = lambda r: asyncio.create_task(on_response(r))
    page.on("response", listener)

    try:
        await spider_say(page, f"Đang bò vào trang kênh @{clean}...", mood="info")
        resp = await page.goto(f"https://www.tiktok.com/@{clean}", wait_until="domcontentloaded", timeout=26000)
        if resp and resp.status == 429:
            raise CrawlTaskError("RATE_LIMIT_429", f"TikTok giới hạn truy cập (HTTP 429) khi mở @{clean}.")

        await asyncio.sleep(random.uniform(2.5, 3.8))
        await ensure_spider(page)
        await _check_ui_verification_gate(page, wait_seconds=90, progress_cb=progress_cb)

        # Spider visually inspects profile header & follower count
        await spider_crawl_to_locator(
            page,
            page.locator('[data-e2e="user-title"], h1'),
            f"Đang hút hồ sơ kênh @{clean}...",
            mood="scan",
            duration_ms=520,
        )
        await spider_crawl_to_locator(
            page,
            page.locator('[data-e2e="followers-count"], [data-e2e="likes-count"]'),
            f"Đọc chỉ số Follower & Lượt Tim @{clean}...",
            mood="success",
            duration_ms=480,
        )

        html = await page.content()
        m = re.search(
            r'<script[^>]*id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
            html,
            re.S,
        )
        if m:
            try:
                scope = json.loads(m.group(1)).get("__DEFAULT_SCOPE__", {})
                ud = scope.get("webapp.user-detail") or {}
                if ud.get("statusCode") in (10202, 10221, 10222):
                    raise CrawlTaskError(
                        "KOL_NOT_FOUND_OR_PRIVATE",
                        f"Kênh @{clean} không tồn tại, đã đổi ID hoặc đặt chế độ Riêng tư.",
                    )
                if ud.get("userInfo"):
                    captured_user.update(ud["userInfo"])
            except CrawlTaskError:
                raise
            except Exception:
                pass

        # Gently scroll profile to trigger /api/post/item_list and crawl across video grid
        if len(captured_videos) < 10:
            try:
                await page.mouse.wheel(0, 680)
            except Exception:
                await page.evaluate("window.scrollBy(0, 680)")
            await asyncio.sleep(random.uniform(2.2, 3.3))

        post_cards = page.locator('[data-e2e="user-post-item"]')
        try:
            p_cnt = await post_cards.count()
            for v_idx in range(min(p_cnt, 3)):
                await spider_crawl_to_locator(
                    page,
                    post_cards.nth(v_idx),
                    f"Gắp dữ liệu video #{v_idx + 1} của @{clean}...",
                    mood="scan",
                    duration_ms=440,
                )
        except Exception:
            pass

        u_obj = captured_user.get("user") or {}
        stats_obj = captured_user.get("stats") or {}
        if not u_obj and not captured_videos:
            raise CrawlTaskError(
                "DATA_PARSE_ERROR",
                f"Không thu thập được thông tin hồ sơ của @{clean} từ TikTok Web.",
            )

        bio_link_obj = u_obj.get("bioLink") or {}
        profile = {
            "username": str(u_obj.get("uniqueId") or clean).lower(),
            "sec_uid": str(u_obj.get("secUid") or ""),
            "nickname": str(u_obj.get("nickname") or clean),
            "bio": str(u_obj.get("signature") or ""),
            "bio_link": str(bio_link_obj.get("link") or ""),
            "avatar_url": str(u_obj.get("avatarLarger") or u_obj.get("avatarMedium") or ""),
            "profile_url": f"https://www.tiktok.com/@{clean}",
            "follower_count": int(stats_obj.get("followerCount") or 0),
            "heart_count": int(stats_obj.get("heartCount") or 0),
            "video_count": int(stats_obj.get("videoCount") or len(captured_videos)),
        }

        videos = sorted(
            captured_videos.values(),
            key=lambda v: v.get("create_time", 0),
            reverse=True,
        )[:10]

        # Open up to 2 most-commented videos via SPA click (or URL fallback) to collect comments
        top_commented = [v for v in sorted(videos, key=lambda v: v.get("comments", 0), reverse=True) if v.get("comments", 0) > 0][:2]
        for c_idx, v in enumerate(top_commented, 1):
            vid = v["video_id"]
            opened_modal = False
            try:
                grid_link = page.locator(f'a[href*="/video/{vid}"]').first
                if await grid_link.count() > 0 and await grid_link.is_visible(timeout=600):
                    await spider_crawl_to_locator(
                        page,
                        grid_link,
                        f"Click mở video {c_idx}/{len(top_commented)} đọc bình luận...",
                        mood="scan",
                        duration_ms=520,
                    )
                    await grid_link.click(timeout=3000)
                    opened_modal = True
                    await asyncio.sleep(random.uniform(2.4, 3.4))
                    await _check_ui_verification_gate(page, wait_seconds=90, progress_cb=progress_cb)
                else:
                    await spider_say(page, f"Mở video {c_idx}/{len(top_commented)} lấy bình luận...", mood="info")
                    await page.goto(v["video_url"], wait_until="domcontentloaded", timeout=20000)
                    await asyncio.sleep(random.uniform(2.5, 3.6))
                    await ensure_spider(page)
                    await _check_ui_verification_gate(page, wait_seconds=90, progress_cb=progress_cb)

                cmt_items = page.locator('[data-e2e="comment-level-1"], [data-e2e="comment-item"]')
                c_total = await cmt_items.count()
                for ci in range(min(c_total, 2)):
                    await spider_crawl_to_locator(
                        page,
                        cmt_items.nth(ci),
                        f"Hút bình luận kiểm chứng độ tin tưởng ({len(captured_comments)} cmt)...",
                        mood="success",
                        duration_ms=430,
                    )

                if opened_modal:
                    close_btn = page.locator('[data-e2e="browse-close"]').first
                    if await close_btn.count() > 0 and await close_btn.is_visible(timeout=500):
                        await close_btn.click(timeout=2000)
                    else:
                        await page.keyboard.press("Escape")
                    await asyncio.sleep(0.8)
            except CrawlTaskError:
                raise
            except Exception:
                if opened_modal:
                    try:
                        await page.keyboard.press("Escape")
                    except Exception:
                        pass
                continue

        await spider_clear_highlight(page)
        return profile, videos, list(captured_comments.values())
    finally:
        try:
            page.remove_listener("response", listener)
        except Exception:
            pass


async def _open_tiktok_login_session_impl(wait_seconds: int = 180) -> dict[str, Any]:
    async with async_playwright() as p:
        context = await _launch_persistent_context(p, headless=False)
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await _focus_and_maximize_window(context, page)
            await page.goto("https://www.tiktok.com/login", wait_until="domcontentloaded", timeout=30000)
            await ensure_spider(page)
            await spider_say(page, "Sếp đăng nhập TikTok xong cứ tắt cửa sổ này nhé!", mood="info")
            try:
                await page.bring_to_front()
            except Exception:
                pass
            for _ in range(wait_seconds):
                try:
                    pages = context.pages
                    if not pages or all(pg.is_closed() for pg in pages):
                        break
                except Exception:
                    break
                await asyncio.sleep(1)
            return {"ok": True, "message": "Đã lưu phiên đăng nhập TikTok thành công."}
        finally:
            try:
                await context.close()
            except Exception:
                pass


async def open_tiktok_login_session(wait_seconds: int = 180) -> dict[str, Any]:
    """Open visible Chrome window to tiktok.com for manual user login and cookie persistence."""
    async with _browser_lock:
        return await _run_on_proactor_if_needed(_open_tiktok_login_session_impl, wait_seconds)


async def discover_tiktok_kols(
    region: str,
    target_new: int,
    min_followers: int,
    existing_usernames: set[str],
    cursor_offset: int = 0,
    progress_cb: Callable[[int, int, str], None] | None = None,
    on_kol_crawled: Callable[[KolBundle], Awaitable[None] | None] | None = None,
    retry_delays: tuple[float, ...] = (3.0, 7.0, 15.0),
    db_path: str | Path | None = None,
) -> list[KolBundle]:
    """Discover target_new NEW TikTok Food KOLs via interactive Spider Search & Network Interception."""
    reg_cfg = REGIONS.get(region, REGIONS["nationwide"])
    keywords = list(reg_cfg["keywords"])
    hashtags = list(reg_cfg["hashtags"])

    if keywords:
        rot = cursor_offset % len(keywords)
        keywords = keywords[rot:] + keywords[:rot]

    candidates: dict[str, dict[str, Any]] = {}
    results: list[KolBundle] = []
    caught_usernames: list[str] = []

    async def _discover_impl() -> list[KolBundle]:
        async with async_playwright() as p:
            context = await _launch_persistent_context(p, headless=False)
            try:
                page = context.pages[0] if context.pages else await context.new_page()
                await _focus_and_maximize_window(context, page)

                async def on_search_resp(resp: Response) -> None:
                    url = resp.url
                    if any(
                        ep in url
                        for ep in (
                            "/api/search/item/full",
                            "/api/search/general/full",
                            "/api/search/user/full",
                            "/api/challenge/item_list",
                        )
                    ):
                        try:
                            payload = await resp.json()
                            _extract_candidates_from_payload(payload, min_followers, existing_usernames, candidates)
                        except Exception:
                            pass

                search_listener = lambda r: asyncio.create_task(on_search_resp(r))
                page.on("response", search_listener)

                # Phase 1: Spider clicks search box, types keywords, and crawls across video cards
                for idx, kw in enumerate(keywords):
                    if len(candidates) >= target_new:
                        break
                    if idx > 0:
                        await asyncio.sleep(random.uniform(3.5, 5.5))
                    if progress_cb:
                        progress_cb(0, target_new, f"Nhện đang gõ tìm từ khóa '{kw}' ({idx + 1}/{len(keywords)})...")

                    async def _search_attempt(_attempt: int, query: str = kw) -> None:
                        await _perform_spider_search_keyword(
                            page,
                            query,
                            progress_cb=lambda msg: progress_cb(0, target_new, msg) if progress_cb else None,
                        )
                        await spider_update_basket(page, caught_usernames, target_new)
                        await _spider_inspect_search_cards(
                            page,
                            target_new=target_new,
                            existing_usernames=existing_usernames,
                            candidates=candidates,
                            progress_cb=lambda msg: progress_cb(0, target_new, msg) if progress_cb else None,
                        )

                    try:
                        await execute_with_retry(
                            _search_attempt,
                            job_type="DISCOVER_NEW_KOL",
                            target_kol=f"tu_khoa_{kw}",
                            max_retries=3,
                            retry_delays=retry_delays,
                            progress_cb=lambda msg: progress_cb(0, target_new, msg) if progress_cb else None,
                            db_path=db_path,
                        )
                    except CrawlTaskError as err:
                        if err.is_fatal_session:
                            raise
                        continue

                # Fallback to regional hashtags if still short on candidates
                for ht in hashtags:
                    if len(candidates) >= target_new:
                        break
                    if progress_cb:
                        progress_cb(0, target_new, f"Nhện đang quét thêm hashtag #{ht}...")
                    try:
                        await page.goto(
                            f"https://www.tiktok.com/tag/{quote(ht)}",
                            wait_until="domcontentloaded",
                            timeout=25000,
                        )
                        await asyncio.sleep(3.2)
                        await ensure_spider(page)
                        await _spider_inspect_search_cards(
                            page,
                            target_new=target_new,
                            existing_usernames=existing_usernames,
                            candidates=candidates,
                            progress_cb=lambda msg: progress_cb(0, target_new, msg) if progress_cb else None,
                        )
                    except CrawlTaskError as err:
                        if err.is_fatal_session:
                            raise
                        continue
                    except Exception:
                        continue

                try:
                    page.remove_listener("response", search_listener)
                except Exception:
                    pass

                # Phase 2: Spider visits each selected KOL profile, collects 10 videos + comments & saves immediately
                selected_usernames = list(candidates.keys())[:target_new]
                total = len(selected_usernames)
                for idx, uname in enumerate(selected_usernames, 1):
                    if progress_cb:
                        progress_cb(
                            len(caught_usernames),
                            max(total, 1),
                            f"Nhện đang bò thẩm định @{uname} ({idx}/{total})...",
                        )
                    try:
                        bundle = await execute_with_retry(
                            lambda _attempt, u=uname: _fetch_single_kol_with_spider(
                                page,
                                u,
                                progress_cb=lambda msg: progress_cb(len(caught_usernames), max(total, 1), msg)
                                if progress_cb
                                else None,
                            ),
                            job_type="DISCOVER_NEW_KOL",
                            target_kol=uname,
                            max_retries=3,
                            retry_delays=retry_delays,
                            progress_cb=lambda msg: progress_cb(len(caught_usernames), max(total, 1), msg)
                            if progress_cb
                            else None,
                            db_path=db_path,
                        )
                        results.append(bundle)
                        caught_usernames.append(bundle[0]["username"])
                        await spider_update_basket(
                            page,
                            caught_usernames,
                            target_new,
                            f"Đã bỏ giỏ @{bundle[0]['username']} ({len(caught_usernames)}/{target_new})!",
                        )
                        if on_kol_crawled is not None:
                            cb_res = on_kol_crawled(bundle)
                            if asyncio.iscoroutine(cb_res):
                                await cb_res
                    except CrawlTaskError as err:
                        if err.is_fatal_session:
                            raise
                        continue

                    if idx < total:
                        await asyncio.sleep(random.uniform(4.5, 6.5))

                await spider_say(
                    page,
                    f"Hoàn tất! Nhện đã bắt được {len(results)} KOL mới.",
                    mood="success",
                )
                await asyncio.sleep(1.2)
                return results
            finally:
                try:
                    await context.close()
                except Exception:
                    pass

    async with _browser_lock:
        return await _run_on_proactor_if_needed(_discover_impl)


async def refresh_tiktok_kols(
    usernames: list[str],
    *,
    job_type: str = "MANUAL_REFRESH_KOL",
    progress_cb: Callable[[int, int, str], None] | None = None,
    on_kol_crawled: Callable[[KolBundle], Awaitable[None] | None] | None = None,
    retry_delays: tuple[float, ...] = (3.0, 7.0, 15.0),
    db_path: str | Path | None = None,
) -> list[KolBundle]:
    """Refresh profile, 10 videos, and top comments for existing KOLs with Visual Spider choreography."""
    results: list[KolBundle] = []
    total = len(usernames)
    if total == 0:
        return results

    caught_usernames: list[str] = []
    async def _refresh_impl() -> list[KolBundle]:
        async with async_playwright() as p:
            context = await _launch_persistent_context(p, headless=False)
            try:
                page = context.pages[0] if context.pages else await context.new_page()
                await _focus_and_maximize_window(context, page)

                for idx, uname in enumerate(usernames, 1):
                    if progress_cb:
                        progress_cb(idx - 1, total, f"Nhện đang cập nhật @{uname} ({idx}/{total})...")
                    try:
                        bundle = await execute_with_retry(
                            lambda _attempt, u=uname: _fetch_single_kol_with_spider(
                                page,
                                u,
                                progress_cb=lambda msg: progress_cb(idx - 1, total, msg) if progress_cb else None,
                            ),
                            job_type=job_type,
                            target_kol=uname,
                            max_retries=3,
                            retry_delays=retry_delays,
                            progress_cb=lambda msg: progress_cb(idx - 1, total, msg) if progress_cb else None,
                            db_path=db_path,
                        )
                        results.append(bundle)
                        caught_usernames.append(bundle[0]["username"])
                        await spider_update_basket(
                            page,
                            caught_usernames,
                            total,
                            f"Đã làm mới @{bundle[0]['username']} ({len(caught_usernames)}/{total})!",
                        )
                        if on_kol_crawled is not None:
                            cb_res = on_kol_crawled(bundle)
                            if asyncio.iscoroutine(cb_res):
                                await cb_res
                    except CrawlTaskError as err:
                        if err.is_fatal_session:
                            raise
                        continue
                    if idx < total:
                        await asyncio.sleep(random.uniform(3.5, 5.5))
                return results
            finally:
                try:
                    await context.close()
                except Exception:
                    pass

    async with _browser_lock:
        return await _run_on_proactor_if_needed(_refresh_impl)
