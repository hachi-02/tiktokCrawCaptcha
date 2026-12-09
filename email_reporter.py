"""HTML + Plain-Text daily report generator and Gmail SMTP sender with 3x retry."""

from __future__ import annotations

import html
import smtplib
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import asyncio
import db
from job_manager import CrawlTaskError, execute_with_retry
from regions import VN_TZ


def _fmt_signed(val: int) -> str:
    if val > 0:
        return f"+{val:,}"
    if val < 0:
        return f"{val:,}"
    return "0"


def _fmt_signed_pct(val: float) -> str:
    if val > 0:
        return f"+{val:.2f}%"
    if val < 0:
        return f"{val:.2f}%"
    return "0.00%"


def build_daily_report_email(report_data: dict[str, Any]) -> tuple[str, str, str]:
    """Return (subject, plain_text, html_body) for the 08:00 AM daily growth report."""
    report_date = report_data.get("report_date") or datetime.now(VN_TZ).strftime("%Y-%m-%d")
    summary = report_data.get("summary", {})
    rows = report_data.get("rows", [])

    subject = (
        f"[TikTok Food KOL] Báo cáo tăng trưởng 08:00 sáng ngày {report_date} "
        f"({summary.get('total_kols', 0)} kênh theo dõi)"
    )

    plain_lines = [
        f"BÁO CÁO TĂNG TRƯỞNG KOL ĂN UỐNG HÀNG NGÀY - NGÀY {report_date}",
        f"- Tổng KOL theo dõi: {summary.get('total_kols', 0)}",
        f"- Biến động Follower: {_fmt_signed(int(summary.get('total_delta_followers', 0)))}",
        f"- Video đăng hôm qua: {summary.get('total_videos_yesterday', 0)} video "
        f"({int(summary.get('total_views_yesterday', 0)):,} lượt xem)",
        f"- Đang tăng trưởng tốt/bùng nổ: {summary.get('booming_count', 0)} | Sụt giảm: {summary.get('declining_count', 0)}",
        "",
        "CHI TIẾT TỪNG KÊNH:",
    ]

    table_rows_html: list[str] = []
    for row in rows:
        username = html.escape(str(row.get("username", "")))
        nickname = html.escape(str(row.get("nickname", "")))
        region_label = html.escape(str(row.get("region_label", "")))
        sub_niche = html.escape(str(row.get("sub_niche", "")))
        tier = html.escape(str(row.get("tier", "C")))
        followers = int(row.get("follower_count", 0))
        d_fol = int(row.get("delta_followers", 0))
        d_pct = float(row.get("delta_followers_pct", 0.0))
        er = float(row.get("engagement_rate", 0.0))
        d_er = float(row.get("delta_engagement", 0.0))
        v_cnt = int(row.get("videos_yesterday_count", 0))
        v_views = int(row.get("videos_yesterday_views", 0))
        trust = float(row.get("trust_score", 12.5))
        growth_level = html.escape(str(row.get("growth_level", "Ổn định")))
        profile_url = html.escape(str(row.get("profile_url") or f"https://www.tiktok.com/@{username}"))

        plain_lines.append(
            f"  • [{tier}] @{username} ({nickname}, {region_label}): "
            f"FL {followers:,} ({_fmt_signed(d_fol)} / {_fmt_signed_pct(d_pct)}), "
            f"Video hôm qua: {v_cnt} ({v_views:,} views), ER: {er:.2f}% ({_fmt_signed_pct(d_er)}), "
            f"Tin tưởng: {trust}/25 -> {growth_level}"
        )

        fol_color = "#059669" if d_fol > 0 else ("#dc2626" if d_fol < 0 else "#475569")
        er_color = "#059669" if d_er > 0 else ("#dc2626" if d_er < 0 else "#475569")
        tier_bg = {
            "S": "#dcfce7;color:#166534",
            "A": "#dbeafe;color:#1e40af",
            "B": "#fef3c7;color:#92400e",
        }.get(tier, "#f1f5f9;color:#475569")

        yesterday_titles = row.get("videos_yesterday") or []
        vid_detail = ""
        if yesterday_titles:
            first_desc = html.escape(str(yesterday_titles[0].get("desc", ""))[:55])
            vid_detail = f'<div style="font-size:11px;color:#64748b;margin-top:2px;">"{first_desc}..."</div>'

        table_rows_html.append(
            f"""
            <tr style="border-bottom:1px solid #e2e8f0;">
              <td style="padding:10px 8px;text-align:center;">
                <span style="display:inline-block;padding:3px 9px;border-radius:999px;font-weight:700;font-size:12px;background:{tier_bg};">{tier}</span>
              </td>
              <td style="padding:10px 8px;">
                <a href="{profile_url}" style="color:#0f172a;font-weight:700;text-decoration:none;">{nickname}</a>
                <div style="font-size:12px;color:#64748b;">@{username} · {region_label} · {sub_niche}</div>
              </td>
              <td style="padding:10px 8px;text-align:right;font-variant-numeric:tabular-nums;">
                <div style="font-weight:600;color:#0f172a;">{followers:,}</div>
                <div style="font-size:12px;font-weight:600;color:{fol_color};">{_fmt_signed(d_fol)} ({_fmt_signed_pct(d_pct)})</div>
              </td>
              <td style="padding:10px 8px;text-align:center;">
                <div style="font-weight:600;color:#0f172a;">{v_cnt} video</div>
                <div style="font-size:12px;color:#475569;">{v_views:,} views</div>
                {vid_detail}
              </td>
              <td style="padding:10px 8px;text-align:right;font-variant-numeric:tabular-nums;">
                <div style="font-weight:600;color:#0f172a;">{er:.2f}%</div>
                <div style="font-size:12px;font-weight:600;color:{er_color};">{_fmt_signed_pct(d_er)}</div>
              </td>
              <td style="padding:10px 8px;text-align:center;font-weight:600;color:#0f172a;">{trust:.1f}/25</td>
              <td style="padding:10px 8px;text-align:center;">
                <span style="font-size:12px;font-weight:600;color:#0f172a;">{growth_level}</span>
              </td>
            </tr>
            """
        )

    rows_block = "".join(table_rows_html) if table_rows_html else (
        '<tr><td colspan="7" style="padding:20px;text-align:center;color:#64748b;">'
        "Chưa có KOL nào được bật theo dõi trong đợt quét này.</td></tr>"
    )

    total_delta = int(summary.get("total_delta_followers", 0))
    total_delta_color = "#059669" if total_delta >= 0 else "#dc2626"

    html_body = f"""<!DOCTYPE html>
<html lang="vi">
<head><meta charset="utf-8"><title>{html.escape(subject)}</title></head>
<body style="margin:0;padding:24px;background:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;color:#0f172a;">
  <div style="max-width:860px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden;">
    <div style="background:#0f172a;color:#ffffff;padding:20px 24px;">
      <div style="font-size:12px;letter-spacing:0.06em;text-transform:uppercase;color:#94a3b8;">Báo cáo tự động 08:00 sáng · Giờ Việt Nam</div>
      <h1 style="margin:6px 0 0;font-size:20px;font-weight:700;">Theo Dõi Tăng Trưởng KOL Ăn Uống TikTok ({html.escape(report_date)})</h1>
    </div>
    <div style="padding:20px 24px;">
      <table role="presentation" style="width:100%;border-collapse:separate;border-spacing:10px 0;margin:0 -10px 20px;">
        <tr>
          <td style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:12px 14px;width:25%;">
            <div style="font-size:12px;color:#64748b;">KOL theo dõi</div>
            <div style="font-size:22px;font-weight:700;margin-top:4px;">{summary.get('total_kols', 0)}</div>
          </td>
          <td style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:12px 14px;width:25%;">
            <div style="font-size:12px;color:#64748b;">Biến động Follower</div>
            <div style="font-size:22px;font-weight:700;margin-top:4px;color:{total_delta_color};">{_fmt_signed(total_delta)}</div>
          </td>
          <td style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:12px 14px;width:25%;">
            <div style="font-size:12px;color:#64748b;">Video đăng hôm qua</div>
            <div style="font-size:22px;font-weight:700;margin-top:4px;">{summary.get('total_videos_yesterday', 0)}</div>
            <div style="font-size:11px;color:#64748b;">{int(summary.get('total_views_yesterday', 0)):,} lượt xem</div>
          </td>
          <td style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:12px 14px;width:25%;">
            <div style="font-size:12px;color:#64748b;">Xu hướng nổi bật</div>
            <div style="font-size:14px;font-weight:700;margin-top:6px;color:#059669;">{summary.get('booming_count', 0)} kênh tăng tốt</div>
            <div style="font-size:12px;color:#dc2626;">{summary.get('declining_count', 0)} kênh sụt giảm</div>
          </td>
        </tr>
      </table>

      <table style="width:100%;border-collapse:collapse;font-size:13px;">
        <thead>
          <tr style="background:#f1f5f9;border-bottom:2px solid #cbd5e1;text-align:left;">
            <th style="padding:10px 8px;text-align:center;">Hạng</th>
            <th style="padding:10px 8px;">KOL & Khu vực</th>
            <th style="padding:10px 8px;text-align:right;">Follower &amp; Biến động</th>
            <th style="padding:10px 8px;text-align:center;">Video hôm qua</th>
            <th style="padding:10px 8px;text-align:right;">Engagement</th>
            <th style="padding:10px 8px;text-align:center;">Tin tưởng</th>
            <th style="padding:10px 8px;text-align:center;">Đánh giá</th>
          </tr>
        </thead>
        <tbody>
          {rows_block}
        </tbody>
      </table>
    </div>
    <div style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:14px 24px;font-size:12px;color:#64748b;">
      Email này được gửi tự động từ Hệ thống Săn tìm &amp; Quản lý KOL Ăn Uống TikTok.
    </div>
  </div>
</body>
</html>"""

    return subject, "\n".join(plain_lines), html_body


def _send_smtp_sync(
    *,
    host: str,
    port: int,
    sender: str,
    app_password: str,
    recipient: str,
    subject: str,
    plain_text: str,
    html_body: str,
) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(plain_text)
    msg.add_alternative(html_body, subtype="html")

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=20) as server:
            server.login(sender, app_password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=20) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(sender, app_password)
            server.send_message(msg)


async def send_daily_report_email(
    report_data: dict[str, Any],
    settings: dict[str, str],
    db_path: str | Path | None = None,
    retry_delays: tuple[float, ...] = (2.0, 5.0, 10.0),
) -> dict[str, Any]:
    """Generate, store, and send daily growth report email via Gmail SMTP with 3x retry."""
    report_date = report_data.get("report_date") or datetime.now(VN_TZ).strftime("%Y-%m-%d")
    summary = report_data.get("summary", {})
    subject, plain_text, html_body = build_daily_report_email(report_data)

    host = (settings.get("smtp_host") or "smtp.gmail.com").strip()
    port = int(settings.get("smtp_port") or 587)
    sender = (settings.get("smtp_sender_email") or "").strip()
    app_password = (settings.get("smtp_app_password") or "").strip()
    recipient = (settings.get("report_recipient_email") or "").strip()

    if not sender or not app_password or not recipient:
        msg = "Đã tổng hợp báo cáo hằng ngày trên Dashboard. Chưa gửi Gmail vì chưa cấu hình Email gửi, App Password hoặc Email nhận trong phần Cài đặt."
        db.save_daily_report_record(
            report_date=report_date,
            subject=subject,
            recipient_email=recipient,
            email_status="not_configured",
            email_error="",
            summary_dict=summary,
            html_body=html_body,
            db_path=db_path,
        )
        return {"sent": False, "email_status": "not_configured", "message": msg}

    async def _send_attempt(_attempt: int) -> None:
        await asyncio.to_thread(
            _send_smtp_sync,
            host=host,
            port=port,
            sender=sender,
            app_password=app_password,
            recipient=recipient,
            subject=subject,
            plain_text=plain_text,
            html_body=html_body,
        )

    try:
        await execute_with_retry(
            _send_attempt,
            job_type="SEND_EMAIL_REPORT",
            target_kol=recipient,
            max_retries=3,
            retry_delays=retry_delays,
            db_path=db_path,
        )
        db.save_daily_report_record(
            report_date=report_date,
            subject=subject,
            recipient_email=recipient,
            email_status="sent",
            email_error="",
            summary_dict=summary,
            html_body=html_body,
            db_path=db_path,
        )
        return {
            "sent": True,
            "email_status": "sent",
            "message": f"Đã gửi báo cáo ngày {report_date} thành công tới {recipient}!",
        }
    except CrawlTaskError as err:
        db.save_daily_report_record(
            report_date=report_date,
            subject=subject,
            recipient_email=recipient,
            email_status="failed",
            email_error=err.reason,
            summary_dict=summary,
            html_body=html_body,
            db_path=db_path,
        )
        return {"sent": False, "email_status": "failed", "message": err.reason}
