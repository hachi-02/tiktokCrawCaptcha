"""Crawl Lock Manager (409 Conflict guard), 3x Exponential Backoff Retry, and error classification."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, TypeVar

import db
from regions import VN_TZ

T = TypeVar("T")

ERROR_CODES: set[str] = {
    "NETWORK_TIMEOUT",
    "RATE_LIMIT_429",
    "SESSION_AUTH_REQUIRED",
    "KOL_NOT_FOUND_OR_PRIVATE",
    "DATA_PARSE_ERROR",
    "BROWSER_ERROR",
    "EMAIL_SEND_FAILED",
}


class CrawlTaskError(Exception):
    """Structured crawl/SMTP failure with actionable Vietnamese explanation."""

    def __init__(
        self,
        error_code: str,
        reason: str,
        *,
        is_fatal_session: bool = False,
        retry_count: int = 0,
    ) -> None:
        super().__init__(reason)
        self.error_code = error_code if error_code in ERROR_CODES else "DATA_PARSE_ERROR"
        self.reason = reason
        self.is_fatal_session = is_fatal_session
        self.retry_count = retry_count


class CrawlConflictError(Exception):
    """Raised when a crawl request collides with an active lock (HTTP 409)."""

    def __init__(
        self,
        active_job_type: str,
        progress_done: int,
        progress_total: int,
        detail: str,
    ) -> None:
        super().__init__(detail)
        self.active_job_type = active_job_type
        self.progress_done = progress_done
        self.progress_total = progress_total
        self.detail = detail


def classify_crawl_exception(exc: Exception, target: str = "") -> CrawlTaskError:
    """Convert raw Playwright/network/SMTP exceptions into structured Vietnamese error reasons."""
    if isinstance(exc, CrawlTaskError):
        return exc

    msg = str(exc).lower()
    label = f"@{target.lstrip('@')}" if target else "tác vụ"

    if "429" in msg or "too many requests" in msg or "rate limit" in msg:
        return CrawlTaskError(
            "RATE_LIMIT_429",
            f"TikTok tạm giới hạn tần suất truy cập (HTTP 429) khi xử lý {label}. Khuyến nghị tạm nghỉ 10–15 phút.",
        )

    if "captcha" in msg or "verify" in msg or "login" in msg or "auth" in msg:
        return CrawlTaskError(
            "SESSION_AUTH_REQUIRED",
            "Phiên đăng nhập TikTok hết hạn hoặc cần xác thực trên trình duyệt. Vui lòng bấm 'Đăng nhập TikTok' để làm mới.",
            is_fatal_session=True,
        )

    if "timeout" in msg or "timed out" in msg or "err_connection" in msg or "net::" in msg:
        return CrawlTaskError(
            "NETWORK_TIMEOUT",
            f"Quá thời gian phản hồi từ TikTok cho {label} (mạng chập chờn hoặc máy chủ không phản hồi).",
        )

    if "private" in msg or "not found" in msg or "404" in msg or "doesn't exist" in msg:
        return CrawlTaskError(
            "KOL_NOT_FOUND_OR_PRIVATE",
            f"Không thể lấy dữ liệu {label}: Kênh không tồn tại, đã đổi ID hoặc đang bật chế độ Riêng tư.",
        )

    if "target closed" in msg or "browser" in msg or "executable" in msg:
        return CrawlTaskError(
            "BROWSER_ERROR",
            "Trình duyệt điều khiển bị đóng đột ngột hoặc không khởi tạo được hồ sơ Chrome/Edge.",
            is_fatal_session=True,
        )

    if "smtp" in msg or "authentication failed" in msg or "535" in msg:
        return CrawlTaskError(
            "EMAIL_SEND_FAILED",
            "Không thể gửi báo cáo qua Gmail SMTP (kiểm tra lại Email gửi, App Password 16 ký tự hoặc mạng).",
        )

    return CrawlTaskError(
        "DATA_PARSE_ERROR",
        f"Dữ liệu trả về từ TikTok cho {label} bị rỗng hoặc thiếu trường bắt buộc ({exc}).",
    )


async def execute_with_retry(
    coro_factory: Callable[[int], Awaitable[T]],
    *,
    job_type: str,
    target_kol: str,
    max_retries: int = 3,
    retry_delays: tuple[float, ...] = (3.0, 7.0, 15.0),
    progress_cb: Callable[[str], None] | None = None,
    db_path: str | Path | None = None,
) -> T:
    """Run async crawl/email task with up to max_retries retries and log persistent failure."""
    last_err: CrawlTaskError | None = None

    actual_retries = 0
    for attempt in range(max_retries + 1):
        if attempt > 0:
            actual_retries = attempt
            delay = retry_delays[min(attempt - 1, len(retry_delays) - 1)]
            if progress_cb:
                progress_cb(
                    f"Đang thử lại lần {attempt}/{max_retries} cho {target_kol} (nghỉ {delay:.0f}s)..."
                )
            if delay > 0:
                await asyncio.sleep(delay)

        try:
            return await coro_factory(attempt)
        except Exception as exc:
            last_err = classify_crawl_exception(exc, target=target_kol)
            # If user hit a session/verification gate or browser closed, stop immediately without hammering retries
            if last_err.is_fatal_session:
                break

    assert last_err is not None
    if actual_retries > 0:
        final_reason = (
            f"{last_err.reason} (Đã tự động thử lại {actual_retries}/{max_retries} lần nhưng vẫn thất bại)."
        )
    else:
        final_reason = last_err.reason
    final_err = CrawlTaskError(
        last_err.error_code,
        final_reason,
        is_fatal_session=last_err.is_fatal_session,
        retry_count=actual_retries,
    )
    db.add_error_notification(
        job_type=job_type,
        target_kol=target_kol,
        error_code=final_err.error_code,
        reason=final_err.reason,
        retry_count=actual_retries,
        db_path=db_path,
    )
    raise final_err


class CrawlLockManager:
    """Centralized job lock preventing manual re-crawl collision with 08:00 AM daily reports."""

    def __init__(self) -> None:
        self.state: str = "IDLE"
        self.mode: str = ""
        self.region: str = ""
        self.progress_done: int = 0
        self.progress_total: int = 0
        self.message: str = "Hệ thống sẵn sàng."
        self.started_at: str = ""
        self.last_finished_at: str = ""

    def acquire(
        self,
        requested_job_type: str,
        *,
        mode: str = "demo",
        region: str = "",
        total: int = 0,
        message: str = "",
    ) -> None:
        if self.state != "IDLE":
            if self.state == "AUTO_DAILY_REPORT":
                detail = (
                    "Không thể crawl cập nhật KOL lúc này! Hệ thống đang chạy tiến trình Auto-Crawl "
                    "nhóm KOL theo dõi để tổng hợp và gửi báo cáo hằng ngày "
                    f"(Tiến độ: {self.progress_done}/{self.progress_total} KOL). "
                    "Vui lòng đợi tiến trình báo cáo hoàn tất rồi thử lại."
                )
            else:
                detail = (
                    f"Hệ thống đang bận thực hiện tác vụ {self.state} "
                    f"({self.progress_done}/{self.progress_total}). Vui lòng đợi hoàn tất rồi thử lại."
                )
            raise CrawlConflictError(
                active_job_type=self.state,
                progress_done=self.progress_done,
                progress_total=self.progress_total,
                detail=detail,
            )

        self.state = requested_job_type
        self.mode = mode
        self.region = region
        self.progress_done = 0
        self.progress_total = total
        self.message = message or f"Đang khởi chạy {requested_job_type}..."
        self.started_at = datetime.now(VN_TZ).isoformat()

    def update(
        self,
        *,
        done: int | None = None,
        total: int | None = None,
        message: str | None = None,
    ) -> None:
        if done is not None:
            self.progress_done = done
        if total is not None:
            self.progress_total = total
        if message is not None:
            self.message = message

    def release(self, final_message: str = "") -> None:
        self.state = "IDLE"
        self.last_finished_at = datetime.now(VN_TZ).isoformat()
        if final_message:
            self.message = final_message

    def snapshot(self) -> dict[str, Any]:
        return {
            "is_running": self.state != "IDLE",
            "state": self.state,
            "mode": self.mode,
            "region": self.region,
            "progress_done": self.progress_done,
            "progress_total": self.progress_total,
            "message": self.message,
            "started_at": self.started_at,
            "last_finished_at": self.last_finished_at,
        }
