const state = {
  activeTab: "manage",
  tierFilter: "all",
  selectedUsernames: new Set(),
  currentDetailUsername: null,
  latestEmailHtml: "",
  latestEmailSubject: "",
  pollTimer: null,
  wasRunning: false,
};

const el = (id) => document.getElementById(id);

function escapeHtml(val) {
  return String(val ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function fmtNum(n) {
  return Number(n || 0).toLocaleString("vi-VN");
}

function fmtSigned(n) {
  const num = Number(n || 0);
  if (num > 0) return `+${num.toLocaleString("vi-VN")}`;
  if (num < 0) return `${num.toLocaleString("vi-VN")}`;
  return "0";
}

function fmtSignedPct(n) {
  const num = Number(n || 0);
  if (num > 0) return `+${num.toFixed(2)}%`;
  if (num < 0) return `${num.toFixed(2)}%`;
  return "0.00%";
}

function showAlert(title, message, kind = "error") {
  const box = el("globalAlert");
  box.className = "alert-banner";
  if (kind === "info") box.classList.add("is-info");
  if (kind === "success") box.classList.add("is-success");
  el("globalAlertTitle").textContent = title;
  el("globalAlertBody").textContent = message;
  box.classList.remove("hidden");
}

function hideAlert() {
  el("globalAlert").classList.add("hidden");
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const detail = (data && data.detail) || `Lỗi HTTP ${res.status}`;
    const err = new Error(detail);
    err.status = res.status;
    throw err;
  }
  return data;
}

function populateRegionSelects(regions) {
  const discoverSel = el("discoverRegion");
  const filterSel = el("filterRegion");
  const reportSel = el("reportRegionSelect");
  const currentDiscover = discoverSel.value;
  const currentFilter = filterSel.value;
  const currentReport = reportSel.value;

  discoverSel.innerHTML = regions
    .map((r) => `<option value="${escapeHtml(r.code)}">${escapeHtml(r.label)}</option>`)
    .join("");
  filterSel.innerHTML =
    `<option value="all">Tất cả khu vực</option>` +
    regions.map((r) => `<option value="${escapeHtml(r.code)}">${escapeHtml(r.label)}</option>`).join("");
  reportSel.innerHTML =
    `<option value="all">Tất cả khu vực</option>` +
    regions.map((r) => `<option value="${escapeHtml(r.code)}">${escapeHtml(r.label)}</option>`).join("");

  if (currentDiscover) discoverSel.value = currentDiscover;
  if (currentFilter) filterSel.value = currentFilter;
  if (currentReport) reportSel.value = currentReport;
}

function renderDashboard(dash) {
  if (!el("discoverRegion").options.length) {
    populateRegionSelects(dash.regions || []);
  }

  const s = dash.summary || {};
  el("kpiTotalKols").textContent = fmtNum(s.total_kols);
  el("kpiTracked").textContent = fmtNum(s.tracked_kols);
  el("metaTrackedCount").textContent = `${fmtNum(s.tracked_kols)} kênh`;

  const tiers = s.tiers || {};
  el("kpiTierPills").innerHTML = ["S", "A", "B", "C"]
    .map((t) => `<span class="tag">Hạng ${t}: ${tiers[t] || 0}</span>`)
    .join("");

  const dFol = Number(s.latest_delta_followers || 0);
  const kpiDelta = el("kpiDeltaFollowers");
  kpiDelta.textContent = fmtSigned(dFol);
  kpiDelta.className = `kpi-value ${dFol > 0 ? "text-pos" : dFol < 0 ? "text-neg" : ""}`;
  el("kpiReportDateSub").textContent = s.latest_report_date
    ? `Đợt chốt ngày ${s.latest_report_date}`
    : "Chưa có đợt báo cáo";

  el("kpiYesterdayVideos").textContent = `${fmtNum(s.latest_yesterday_videos)} video`;
  el("kpiYesterdayViews").textContent = `${fmtNum(s.latest_yesterday_views)} lượt xem`;

  const cfg = dash.settings || {};
  const autoEnabled = cfg.auto_crawl_enabled === "true";
  el("toggleAuto8am").checked = autoEnabled;
  el("metaAutoStatus").textContent = autoEnabled
    ? `Đang BẬT (${cfg.auto_crawl_time || "08:00"} · ${(cfg.auto_crawl_mode || "demo").toUpperCase()})`
    : `Tắt (${cfg.auto_crawl_time || "08:00"} giờ VN)`;
  el("metaRecipientEmail").textContent = cfg.report_recipient_email || "Chưa cấu hình";
  el("metaRecipientEmail").title = cfg.report_recipient_email || "";

  // Sync settings modal inputs if not actively open
  if (!el("settingsModal").open) {
    el("setAutoEnabled").value = autoEnabled ? "true" : "false";
    el("setAutoTime").value = cfg.auto_crawl_time || "08:00";
    el("setAutoMode").value = cfg.auto_crawl_mode || "demo";
    el("setMinFollowers").value = cfg.min_followers || "10000";
    el("setSmtpHost").value = cfg.smtp_host || "smtp.gmail.com";
    el("setSmtpPort").value = cfg.smtp_port || "587";
    el("setSenderEmail").value = cfg.smtp_sender_email || "";
    el("setAppPassword").value = cfg.has_smtp_password ? "********" : "";
    el("setRecipientEmail").value = cfg.report_recipient_email || "";
  }

  // Error bell count
  const unread = Number(dash.unread_errors_count || 0);
  const badge = el("errorBadge");
  if (unread > 0) {
    badge.textContent = unread;
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }

  // Job state
  const job = dash.job_state || {};
  const pill = el("jobPill");
  const progressCard = el("progressCard");
  if (job.is_running) {
    state.wasRunning = true;
    pill.className = "job-pill is-busy";
    el("jobPillText").textContent = `${job.state}: ${job.progress_done}/${job.progress_total}`;
    progressCard.classList.remove("hidden");
    el("progressMessage").textContent = job.message || "Đang xử lý...";
    el("progressCounter").textContent = `${job.progress_done} / ${job.progress_total}`;
    const pct = job.progress_total > 0 ? Math.min(Math.round((job.progress_done / job.progress_total) * 100), 100) : 25;
    el("progressBar").style.width = `${pct}%`;
    startPolling();
  } else {
    pill.className = "job-pill is-idle";
    el("jobPillText").textContent = "Hệ thống sẵn sàng";
    progressCard.classList.add("hidden");
    if (state.wasRunning) {
      state.wasRunning = false;
      stopPolling();
      showAlert("Hoàn tất tác vụ", job.message || "Đã hoàn thành.", "success");
      loadKols();
      loadDailyReport();
    }
  }
}

function startPolling() {
  if (state.pollTimer) return;
  state.pollTimer = setInterval(loadDashboard, 1500);
}

function stopPolling() {
  if (!state.pollTimer) return;
  clearInterval(state.pollTimer);
  state.pollTimer = null;
}

async function loadDashboard() {
  try {
    const dash = await apiFetch("/api/dashboard");
    renderDashboard(dash);
  } catch (err) {
    showAlert("Lỗi tải trạng thái", err.message);
  }
}

async function loadKols() {
  const params = new URLSearchParams();
  params.set("tier", state.tierFilter);
  params.set("region", el("filterRegion").value || "all");
  params.set("follower_tier", el("filterFollowerTier").value || "all");
  const q = el("filterSearch").value.trim();
  if (q) params.set("search", q);
  if (el("filterTrackedOnly").checked) params.set("tracked_only", "true");

  const data = await apiFetch(`/api/kols?${params.toString()}`);
  const items = data.items || [];
  el("kolListCount").textContent = `${items.length} KOL`;

  const tbody = el("kolTableBody");
  if (!items.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="center muted" style="padding:28px;">Không tìm thấy KOL phù hợp bộ lọc.</td></tr>`;
    updateBatchBar();
    return;
  }

  tbody.innerHTML = items
    .map((k) => {
      const checked = state.selectedUsernames.has(k.username) ? "checked" : "";
      const posPct = Number(k.positive_pct || 0);
      const neuPct = Number(k.neutral_pct || 0);
      const negPct = Number(k.negative_pct || 0);
      return `
      <tr>
        <td class="col-check">
          <input type="checkbox" class="kol-select" data-user="${escapeHtml(k.username)}" ${checked} aria-label="Chọn @${escapeHtml(k.username)}" />
        </td>
        <td>
          <div style="display:flex;align-items:center;gap:8px;">
            <span class="tier-badge tier-${escapeHtml(k.tier)}">${escapeHtml(k.tier)}</span>
            <div>
              <strong class="mono">${Number(k.total_score || 0).toFixed(1)}đ</strong>
              <div class="muted" style="font-size:11px;">${k.is_food_kol ? "Chuẩn F&B" : "Lệch ngách"}</div>
            </div>
          </div>
        </td>
        <td>
          <div style="font-weight:700;">${escapeHtml(k.nickname)}</div>
          <div class="muted" style="font-size:12px;">
            <a href="${escapeHtml(k.profile_url)}" target="_blank" rel="noreferrer">@${escapeHtml(k.username)}</a>
            · ${escapeHtml(k.region_label)}
          </div>
          <span class="tag">${escapeHtml(k.sub_niche)}</span>
        </td>
        <td class="num">
          <div><strong>${fmtNum(k.follower_count)}</strong> <span class="tag">${escapeHtml(k.follower_tier)}</span></div>
          <div class="muted" style="font-size:12px;">${fmtNum(k.heart_count)} tim</div>
        </td>
        <td class="num">
          <div><strong>${Number(k.engagement_rate || 0).toFixed(2)}%</strong> ER</div>
          <div class="muted" style="font-size:12px;">${Number(k.posts_per_week || 0).toFixed(1)} vid/tuần · ${fmtNum(k.avg_views)} view</div>
        </td>
        <td class="trust-cell">
          <div style="display:flex;justify-content:space-between;font-size:12px;">
            <strong>${Number(k.trust_score || 0).toFixed(1)}/25đ</strong>
            <span class="muted">${k.analyzed_comments_count || 0} cmt</span>
          </div>
          <div class="sentiment-bar" title="Tích cực ${posPct}% | Trung lập ${neuPct}% | Tiêu cực ${negPct}%">
            <div class="sb-pos" style="width:${posPct}%"></div>
            <div class="sb-neu" style="width:${neuPct}%"></div>
            <div class="sb-neg" style="width:${negPct}%"></div>
          </div>
          <div class="muted" style="font-size:11px;">+${posPct}% khen / -${negPct}% chê</div>
        </td>
        <td class="center">
          <label class="switch" title="Bật theo dõi báo cáo 8h sáng">
            <input type="checkbox" class="track-switch" data-user="${escapeHtml(k.username)}" ${k.is_auto_tracked ? "checked" : ""} aria-label="Theo dõi @${escapeHtml(k.username)}" />
            <span class="slider"></span>
          </label>
        </td>
        <td class="right">
          <div class="row-actions">
            <button type="button" class="btn btn-outline btn-sm btn-detail" data-user="${escapeHtml(k.username)}">Chi tiết</button>
            <button type="button" class="btn btn-outline btn-sm btn-refresh-one" data-user="${escapeHtml(k.username)}">Crawl lại</button>
            <button type="button" class="btn btn-danger-ghost btn-sm btn-delete-one" data-user="${escapeHtml(k.username)}">Xóa</button>
          </div>
        </td>
      </tr>`;
    })
    .join("");

  updateBatchBar();
}

function updateBatchBar() {
  const count = state.selectedUsernames.size;
  el("selectedCountLabel").textContent = `Đã chọn ${count} KOL`;
  el("btnBatchRefresh").disabled = count === 0;
  el("btnBatchTrackOn").disabled = count === 0;
  el("btnBatchTrackOff").disabled = count === 0;
}

async function loadDailyReport() {
  const params = new URLSearchParams();
  const dateVal = el("reportDateSelect").value;
  if (dateVal) params.set("date", dateVal);
  const regVal = el("reportRegionSelect").value || "all";
  params.set("region", regVal);

  const data = await apiFetch(`/api/reports/daily?${params.toString()}`);
  const dates = data.available_dates || [];
  const dateSel = el("reportDateSelect");
  dateSel.innerHTML = dates.length
    ? dates.map((d) => `<option value="${escapeHtml(d)}">${escapeHtml(d)}</option>`).join("")
    : `<option value="${escapeHtml(data.report_date)}">${escapeHtml(data.report_date)}</option>`;
  dateSel.value = data.report_date;

  const emailRec = data.email_record;
  const statusEl = el("emailStatusBadge");
  if (!emailRec) {
    statusEl.textContent = "Chưa gửi Gmail";
    statusEl.className = "status-tag";
    state.latestEmailHtml = "";
  } else {
    state.latestEmailHtml = emailRec.html_body || "";
    state.latestEmailSubject = emailRec.subject || "Báo cáo KOL";
    if (emailRec.email_status === "sent") {
      statusEl.textContent = `Đã gửi Gmail (${emailRec.recipient_email})`;
      statusEl.className = "status-tag tag-pos";
    } else if (emailRec.email_status === "failed") {
      statusEl.textContent = "Gửi Gmail thất bại";
      statusEl.className = "status-tag tag-neg";
    } else {
      statusEl.textContent = "Chưa cấu hình Gmail";
      statusEl.className = "status-tag tag-warn";
    }
  }

  const sm = data.summary || {};
  el("reportSummaryStrip").innerHTML = `
    <div class="summary-box"><span>KOL trong báo cáo</span><strong>${fmtNum(sm.total_kols)} kênh</strong></div>
    <div class="summary-box"><span>Tổng biến động Follower</span><strong class="${sm.total_delta_followers >= 0 ? "text-pos" : "text-neg"}">${fmtSigned(sm.total_delta_followers)}</strong></div>
    <div class="summary-box"><span>Video đăng hôm qua</span><strong>${fmtNum(sm.total_videos_yesterday)} clip (${fmtNum(sm.total_views_yesterday)} view)</strong></div>
    <div class="summary-box"><span>Tăng tốt / Sụt giảm</span><strong><span class="text-pos">${sm.booming_count || 0}</span> / <span class="text-neg">${sm.declining_count || 0}</span></strong></div>
  `;

  const rows = data.rows || [];
  const tbody = el("reportTableBody");
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="center muted" style="padding:28px;">Chưa có dữ liệu đối chiếu cho ngày ${escapeHtml(data.report_date)}. Hãy bật Theo dõi 8h và bấm Quét Báo cáo.</td></tr>`;
    return;
  }

  tbody.innerHTML = rows
    .map((r) => {
      const dFol = Number(r.delta_followers || 0);
      const dEr = Number(r.delta_engagement || 0);
      const folCls = dFol > 0 ? "text-pos" : dFol < 0 ? "text-neg" : "";
      const erCls = dEr > 0 ? "text-pos" : dEr < 0 ? "text-neg" : "";
      const growthTagCls =
        r.growth_level === "Bùng nổ" || r.growth_level === "Tăng trưởng tốt"
          ? "tag-pos"
          : r.growth_level === "Sụt giảm"
          ? "tag-neg"
          : "tag-info";
      const yVideos = r.videos_yesterday || [];
      const firstTitle = yVideos.length ? `<div class="muted" style="font-size:11px;">"${escapeHtml(yVideos[0].desc.slice(0, 48))}..."</div>` : "";
      return `
      <tr>
        <td><span class="tier-badge tier-${escapeHtml(r.tier)}">${escapeHtml(r.tier)}</span></td>
        <td>
          <strong>${escapeHtml(r.nickname)}</strong>
          <div class="muted" style="font-size:12px;">@${escapeHtml(r.username)} · ${escapeHtml(r.region_label)}</div>
        </td>
        <td class="num"><strong>${fmtNum(r.follower_count)}</strong></td>
        <td class="num">
          <div class="${folCls}">${fmtSigned(dFol)}</div>
          <div class="muted ${folCls}" style="font-size:11px;">${fmtSignedPct(r.delta_followers_pct)}</div>
        </td>
        <td>
          <div><strong>${r.videos_yesterday_count || 0} video</strong> · ${fmtNum(r.videos_yesterday_views)} views</div>
          ${firstTitle}
        </td>
        <td class="num">
          <div><strong>${Number(r.engagement_rate || 0).toFixed(2)}%</strong></div>
          <div class="muted ${erCls}" style="font-size:11px;">${fmtSignedPct(dEr)}</div>
        </td>
        <td class="center"><strong>${Number(r.trust_score || 0).toFixed(1)}/25</strong></td>
        <td><span class="tag ${growthTagCls}">${escapeHtml(r.growth_level)}</span></td>
      </tr>`;
    })
    .join("");
}

async function openKolDetail(username) {
  state.currentDetailUsername = username;
  const data = await apiFetch(`/api/kols/${encodeURIComponent(username)}`);
  const k = data.kol;
  const videos = data.videos || [];
  const comments = data.comments || [];
  const snapshots = data.snapshots || [];

  el("detailTitle").textContent = `${k.nickname} (@${k.username}) — Hạng ${k.tier} (${k.total_score}/100đ)`;
  el("detailSub").textContent = `${k.region_label} · ${k.sub_niche} · ${fmtNum(k.follower_count)} followers · ${k.contact_info || "Chưa thấy liên hệ trong bio"}`;

  const pillars = [
    ["1. Độ Tin Tưởng (Bình luận)", k.trust_score, 25],
    ["2. Tương tác (ER & Lượng)", k.engagement_score, 25],
    ["3. Mức độ Nổi tiếng (View & Tim)", k.popularity_score, 20],
    ["4. Quy mô Follower", k.follower_score, 15],
    ["5. Tần suất ra video", k.frequency_score, 15],
  ];

  const yesterdayStr = (() => {
    const d = new Date(Date.now() - 86400000);
    return d.toLocaleDateString("en-CA", { timeZone: "Asia/Ho_Chi_Minh" });
  })();

  const commentsHtml = comments.length
    ? comments
        .map((c) => {
          const badgeCls = c.sentiment === "positive" ? "tag-pos" : c.sentiment === "negative" ? "tag-neg" : "";
          const label = c.sentiment === "positive" ? "Tích cực / Khen thật" : c.sentiment === "negative" ? "Tiêu cực / Nghi PR" : "Trung lập";
          return `
          <div class="comment-card">
            <div class="comment-head">
              <span class="tag ${badgeCls}">${label}</span>
              <span class="muted">${fmtNum(c.digg_count)} tim đồng tình</span>
            </div>
            <div>${escapeHtml(c.comment_text)}</div>
          </div>`;
        })
        .join("")
    : `<p class="muted">Chưa có bình luận được thu thập.</p>`;

  const videosHtml = videos
    .map((v) => {
      const dt = v.create_time ? new Date(v.create_time * 1000) : null;
      const dateStr = dt ? dt.toLocaleDateString("en-CA", { timeZone: "Asia/Ho_Chi_Minh" }) : "";
      const isYest = dateStr === yesterdayStr;
      return `
      <tr>
        <td>
          <a href="${escapeHtml(v.video_url)}" target="_blank" rel="noreferrer">${escapeHtml((v.desc || "Video").slice(0, 75))}</a>
          ${isYest ? '<span class="tag tag-info" style="margin-left:6px;">Đăng hôm qua</span>' : ""}
        </td>
        <td class="mono">${escapeHtml(dateStr)}</td>
        <td class="num">${fmtNum(v.views)}</td>
        <td class="num">${fmtNum(v.likes)}</td>
        <td class="num">${fmtNum(v.comments)}</td>
      </tr>`;
    })
    .join("");

  const snapsHtml = snapshots.length
    ? snapshots
        .map(
          (s) => `
        <tr>
          <td class="mono">${escapeHtml(s.snapshot_date)}</td>
          <td class="num">${fmtNum(s.follower_count)}</td>
          <td class="num ${s.delta_followers >= 0 ? "text-pos" : "text-neg"}">${fmtSigned(s.delta_followers)} (${fmtSignedPct(s.delta_followers_pct)})</td>
          <td class="num">${Number(s.engagement_rate || 0).toFixed(2)}%</td>
          <td class="center">${s.videos_yesterday_count || 0}</td>
          <td>${escapeHtml(s.growth_level)}</td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="6" class="center muted">Chưa có lịch sử đối chiếu ngày.</td></tr>`;

  el("detailBody").innerHTML = `
    <p style="margin-top:0;"><strong>Tiểu sử:</strong> ${escapeHtml(k.bio || "Không có mô tả")}</p>
    <p class="help-text"><strong>Đánh giá tổng hợp:</strong> ${escapeHtml(k.ai_reason)}</p>

    <div class="detail-grid">
      <div class="detail-card">
        <h4>Phân tách 5 Trụ Cột (${k.total_score}/100đ)</h4>
        ${pillars
          .map(
            ([lbl, val, maxVal]) => `
          <div class="pillar-row">
            <div class="pillar-row-head"><span>${escapeHtml(lbl)}</span><span>${Number(val || 0).toFixed(1)} / ${maxVal}</span></div>
            <div class="pillar-track"><div class="pillar-fill" style="width:${Math.min(Math.round((Number(val || 0) / maxVal) * 100), 100)}%"></div></div>
          </div>`
          )
          .join("")}
      </div>

      <div class="detail-card">
        <h4>Kiểm chứng Bình luận (${k.analyzed_comments_count || 0} bình luận)</h4>
        <div style="display:flex;gap:8px;margin-bottom:8px;flex-wrap:wrap;">
          <span class="tag tag-pos">Tích cực: ${k.positive_pct}%</span>
          <span class="tag">Trung lập: ${k.neutral_pct}%</span>
          <span class="tag tag-neg">Tiêu cực / Nghi PR: ${k.negative_pct}%</span>
        </div>
        ${commentsHtml}
      </div>
    </div>

    <h4>10 Video gần nhất</h4>
    <div class="table-wrap" style="margin-bottom:16px;">
      <table class="data-table">
        <thead><tr><th>Caption</th><th>Ngày đăng</th><th class="num">Views</th><th class="num">Likes</th><th class="num">Comments</th></tr></thead>
        <tbody>${videosHtml}</tbody>
      </table>
    </div>

    <h4>Lịch sử tăng trưởng qua các đợt quét 08:00</h4>
    <div class="table-wrap">
      <table class="data-table">
        <thead><tr><th>Ngày</th><th class="num">Follower</th><th class="num">Biến động</th><th class="num">ER (%)</th><th class="center">Video hôm qua</th><th>Mức độ</th></tr></thead>
        <tbody>${snapsHtml}</tbody>
      </table>
    </div>
  `;

  el("kolDetailModal").showModal();
}

async function openErrorsModal() {
  const data = await apiFetch("/api/notifications/errors");
  const list = data.notifications || [];
  el("errorsBody").innerHTML = list.length
    ? list
        .map(
          (n) => `
      <div class="error-item ${n.is_read ? "is-read" : ""}">
        <div class="error-item-head">
          <div>
            <span class="tag tag-neg">${escapeHtml(n.error_code)}</span>
            <strong>${escapeHtml(n.job_type)}</strong>
            ${n.target_kol ? `· <code>@${escapeHtml(n.target_kol)}</code>` : ""}
          </div>
          <span class="muted">Đã retry ${n.retry_count}/3 · ${escapeHtml((n.created_at || "").slice(0, 19).replace("T", " "))}</span>
        </div>
        <div>${escapeHtml(n.reason)}</div>
      </div>`
        )
        .join("")
    : `<p class="muted center" style="padding:24px;">Chưa có thông báo lỗi nào.</p>`;
  el("errorsModal").showModal();
}

async function triggerRefreshUsers(usernames, mode) {
  try {
    await apiFetch("/api/crawl/refresh", {
      method: "POST",
      body: JSON.stringify({ usernames, mode }),
    });
    showAlert("Đang cập nhật KOL", `Đã bắt đầu crawl làm mới ${usernames.length} KOL cũ.`, "info");
    await loadDashboard();
  } catch (err) {
    showAlert(err.status === 409 ? "Xung đột tiến trình (409 Conflict)" : "Không thể cập nhật KOL", err.message, "error");
  }
}

// Event bindings
document.addEventListener("DOMContentLoaded", () => {
  loadDashboard();
  loadKols();
  loadDailyReport();

  el("btnDismissAlert").addEventListener("click", hideAlert);

  // Close modal buttons
  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => el(btn.dataset.closeModal).close());
  });

  // Tabs
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => {
        b.classList.remove("is-active");
        b.setAttribute("aria-selected", "false");
      });
      btn.classList.add("is-active");
      btn.setAttribute("aria-selected", "true");
      const tab = btn.dataset.tab;
      state.activeTab = tab;
      el("tabManage").classList.toggle("hidden", tab !== "manage");
      el("tabReport").classList.toggle("hidden", tab !== "report");
      if (tab === "report") loadDailyReport();
    });
  });

  // Discover form
  el("discoverForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/crawl/discover", {
        method: "POST",
        body: JSON.stringify({
          region: el("discoverRegion").value,
          target_new: Number(el("discoverCount").value || 5),
          min_followers: Number(el("discoverMinFollowers").value || 10000),
          mode: el("discoverMode").value,
        }),
      });
      showAlert("Đang săn KOL mới", "Hệ thống đang quét và chấm điểm 5 trụ cột cho các KOL mới.", "info");
      await loadDashboard();
    } catch (err) {
      showAlert(err.status === 409 ? "Xung đột tiến trình" : "Lỗi bắt đầu crawl", err.message, "error");
    }
  });

  el("btnTikTokLogin").addEventListener("click", async () => {
    try {
      await apiFetch("/api/tiktok/login-session", { method: "POST" });
      showAlert("Đã mở cửa sổ Chrome", "Sếp vui lòng đăng nhập TikTok trên cửa sổ Chrome vừa bật rồi đóng cửa sổ.", "info");
      await loadDashboard();
    } catch (err) {
      showAlert("Không thể mở phiên đăng nhập", err.message, "error");
    }
  });

  // Auto-crawl quick switch
  el("toggleAuto8am").addEventListener("change", async (e) => {
    try {
      await apiFetch("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ auto_crawl_enabled: e.target.checked }),
      });
      await loadDashboard();
    } catch (err) {
      showAlert("Lỗi lưu lịch tự động", err.message, "error");
    }
  });

  // Run daily watchlist report now
  el("btnRunDailyNow").addEventListener("click", async () => {
    try {
      await apiFetch("/api/crawl/daily-report", {
        method: "POST",
        body: JSON.stringify({ mode: el("dailyModeSelect").value }),
      });
      showAlert("Đang chạy Báo cáo Hằng ngày", "Đang quét nhóm KOL theo dõi, đối chiếu hôm qua & gửi Gmail...", "info");
      await loadDashboard();
    } catch (err) {
      showAlert(err.status === 409 ? "Hệ thống đang bận" : "Lỗi chạy báo cáo", err.message, "error");
    }
  });

  // Filters
  document.querySelectorAll(".pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".pill-btn").forEach((b) => b.classList.remove("is-active"));
      btn.classList.add("is-active");
      state.tierFilter = btn.dataset.tier;
      loadKols();
    });
  });

  el("filterRegion").addEventListener("change", loadKols);
  el("filterFollowerTier").addEventListener("change", loadKols);
  el("filterTrackedOnly").addEventListener("change", loadKols);
  let searchTimer = null;
  el("filterSearch").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadKols, 250);
  });

  // Table delegated events
  el("selectAllKols").addEventListener("change", (e) => {
    document.querySelectorAll(".kol-select").forEach((cb) => {
      cb.checked = e.target.checked;
      if (e.target.checked) state.selectedUsernames.add(cb.dataset.user);
      else state.selectedUsernames.delete(cb.dataset.user);
    });
    updateBatchBar();
  });

  el("kolTableBody").addEventListener("change", async (e) => {
    if (e.target.classList.contains("kol-select")) {
      const u = e.target.dataset.user;
      if (e.target.checked) state.selectedUsernames.add(u);
      else state.selectedUsernames.delete(u);
      updateBatchBar();
    } else if (e.target.classList.contains("track-switch")) {
      const u = e.target.dataset.user;
      await apiFetch(`/api/kols/${encodeURIComponent(u)}/track`, {
        method: "PATCH",
        body: JSON.stringify({ is_auto_tracked: e.target.checked }),
      });
      loadDashboard();
    }
  });

  el("kolTableBody").addEventListener("click", async (e) => {
    const detailBtn = e.target.closest(".btn-detail");
    const refreshBtn = e.target.closest(".btn-refresh-one");
    const delBtn = e.target.closest(".btn-delete-one");
    if (detailBtn) {
      await openKolDetail(detailBtn.dataset.user);
    } else if (refreshBtn) {
      await triggerRefreshUsers([refreshBtn.dataset.user], el("discoverMode").value);
    } else if (delBtn) {
      const u = delBtn.dataset.user;
      if (confirm(`Xóa KOL @${u} khỏi hệ thống?`)) {
        await apiFetch(`/api/kols/${encodeURIComponent(u)}`, { method: "DELETE" });
        state.selectedUsernames.delete(u);
        loadKols();
        loadDashboard();
      }
    }
  });

  el("btnBatchRefresh").addEventListener("click", async () => {
    await triggerRefreshUsers([...state.selectedUsernames], el("discoverMode").value);
  });

  el("btnBatchTrackOn").addEventListener("click", async () => {
    await apiFetch("/api/kols/track-batch", {
      method: "POST",
      body: JSON.stringify({ usernames: [...state.selectedUsernames], is_auto_tracked: true }),
    });
    loadKols();
    loadDashboard();
  });

  el("btnBatchTrackOff").addEventListener("click", async () => {
    await apiFetch("/api/kols/track-batch", {
      method: "POST",
      body: JSON.stringify({ usernames: [...state.selectedUsernames], is_auto_tracked: false }),
    });
    loadKols();
    loadDashboard();
  });

  el("btnRefreshSingleModal").addEventListener("click", async () => {
    if (!state.currentDetailUsername) return;
    el("kolDetailModal").close();
    await triggerRefreshUsers([state.currentDetailUsername], el("discoverMode").value);
  });

  // Settings Modal
  el("btnOpenSettings").addEventListener("click", () => el("settingsModal").showModal());
  el("settingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/settings", {
        method: "PUT",
        body: JSON.stringify({
          auto_crawl_enabled: el("setAutoEnabled").value === "true",
          auto_crawl_time: el("setAutoTime").value || "08:00",
          auto_crawl_mode: el("setAutoMode").value,
          min_followers: Number(el("setMinFollowers").value || 10000),
          smtp_host: el("setSmtpHost").value.trim(),
          smtp_port: Number(el("setSmtpPort").value || 587),
          smtp_sender_email: el("setSenderEmail").value.trim(),
          smtp_app_password: el("setAppPassword").value,
          report_recipient_email: el("setRecipientEmail").value.trim(),
        }),
      });
      el("settingsModal").close();
      showAlert("Đã lưu cấu hình", "Cài đặt Auto-Crawl 08:00 sáng và Gmail SMTP đã được cập nhật.", "success");
      loadDashboard();
    } catch (err) {
      showAlert("Lỗi lưu cài đặt", err.message, "error");
    }
  });

  // Errors Modal
  el("btnErrorsBell").addEventListener("click", openErrorsModal);
  el("btnMarkAllErrorsRead").addEventListener("click", async () => {
    await apiFetch("/api/notifications/errors/read", { method: "POST", body: JSON.stringify({}) });
    await openErrorsModal();
    loadDashboard();
  });

  // Reports Tab
  el("reportDateSelect").addEventListener("change", loadDailyReport);
  el("reportRegionSelect").addEventListener("change", loadDailyReport);
  el("btnPreviewEmail").addEventListener("click", () => {
    el("emailPreviewSubject").textContent = state.latestEmailSubject || "Xem trước Email Báo cáo";
    el("emailPreviewFrame").srcdoc = state.latestEmailHtml || "<p style='padding:20px;font-family:sans-serif;'>Chưa có nội dung báo cáo.</p>";
    el("emailPreviewModal").showModal();
  });
  el("btnSendReportEmail").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/reports/send-email", {
        method: "POST",
        body: JSON.stringify({ date: el("reportDateSelect").value || null }),
      });
      showAlert(
        res.sent ? "Đã gửi Email báo cáo" : "Thông báo gửi Email",
        res.message,
        res.sent ? "success" : res.email_status === "not_configured" ? "info" : "error"
      );
      loadDailyReport();
      loadDashboard();
    } catch (err) {
      showAlert("Lỗi gửi Email", err.message, "error");
    }
  });
});
