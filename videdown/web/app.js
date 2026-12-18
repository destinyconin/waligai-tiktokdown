/* VideDown Frontend Controller */
(() => {
  "use strict";

  const URL_RE = /https?:\/\/[^\s<>"'）】》\]]+/gi;

  const state = {
    env: { ytdlp_version: "", ffmpeg_ok: true, ffmpeg_path: "", js_runtime_ok: true, version: "1.3.0" },
    tools: null,
    toolsInstall: { active: false, jobId: "", pendingContinue: null },
    installedBrowsers: [],
    settings: {},
    hardware: null,
    runtimeSummary: null,
    whisperModels: [],
    voiceModels: [],
    digitalHumanModels: [],
    lastReadyWhisper: "base",
    aiFilter: "all",
    deploy: { active: false, jobId: "", targetType: "", targetId: "", onSuccess: null, onCancel: null, doneOk: false },
    translateTargets: [],
    subtitleFonts: [],
    updateInfo: null,
    updateReady: false,
    defaultFormats: { video: [], audio: [] },
    videoFormats: [],
    formats: { video: [], audio: [] },
    rawFormats: [],
    selectedFormat: null,
    parsed: null,
    parsing: false,
    tasks: [],
    history: [],
    favorites: [],
    logs: [],
    edgeCookies: null,
    lastFailedUrl: "",
    lastFailedLoginUrl: "",
    parsedCookieSource: "",
    activeTab: "download",
    activeQueueTab: "queue",
    errorModalText: "",
    phash: { src: null, outputPath: "", running: false, cmpA: null, cmpB: null },
  };

  const $ = (id) => document.getElementById(id);
  const api = () => window.pywebview && window.pywebview.api;

  // ------------------------------------------------------------------ utils
  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function extractUrls(text) {
    if (!text || !text.trim()) return [];
    const matches = text.match(URL_RE);
    const list = matches
      ? matches.map((u) => u.replace(/[.,;:!?)）】》'"]+$/, ""))
      : text
          .split(/\r?\n/)
          .map((s) => s.trim())
          .filter((s) => s && !s.startsWith("#"));
    return [...new Set(list)];
  }

  function fmtDate(ts) {
    if (!ts) return "";
    const d = new Date(ts * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function fmtShortDate(ts) {
    if (!ts) return "";
    const d = new Date(ts * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function toast(msg) {
    const stack = $("toast-stack");
    const el = document.createElement("div");
    el.className = "toast";
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transform = "translateY(-6px)";
      el.style.transition = "all 0.2s ease";
      setTimeout(() => el.remove(), 220);
    }, 2400);
  }

  function isFavorited(url) {
    return state.favorites.some((f) => f.url === url);
  }

  // ------------------------------------------------------------------ footer
  function setFooterStatus({ text, percent = null, busy = false, warn = false }) {
    $("footer-status-text").textContent = text;
    const dot = $("footer-dot");
    dot.className = "status-dot" + (busy ? " busy" : warn ? " warn" : "");
    const pctEl = $("footer-pct");
    const track = $("footer-track");
    const fill = $("footer-fill");
    if (percent !== null && percent >= 0) {
      pctEl.hidden = false;
      pctEl.textContent = `${Math.round(percent)}%`;
      track.hidden = false;
      fill.style.width = `${Math.min(100, Math.max(0, percent))}%`;
    } else {
      pctEl.hidden = true;
      track.hidden = true;
    }
  }

  function setIdleFooter() {
    const active = state.tasks.filter((t) => ["queued", "running", "postprocessing"].includes(t.state)).length;
    if (active > 0) {
      setFooterStatus({ text: `正在处理队列任务（${active} 项进行中）`, busy: true });
      return;
    }
    const ffTxt = state.env.ffmpeg_ok ? "FFmpeg 就绪" : "未检测到 FFmpeg";
    const statusEl = $("footer-status-text");
    statusEl.title = `TikTok Down v${state.env.version} · yt-dlp ${state.env.ytdlp_version} · ${ffTxt}`;
    setFooterStatus({
      text: "link",
      warn: !state.env.ffmpeg_ok,
    });
  }

  function updateFooterUpdatePill() {
    const btn = $("btn-footer-update");
    if (!btn) return;
    if (state.updateReady) {
      btn.textContent = "yt-dlp 已更新 · 重启生效";
      btn.hidden = false;
    } else if (state.updateInfo && state.updateInfo.has_update) {
      btn.textContent = `更新 yt-dlp ${state.updateInfo.latest_version}`;
      btn.hidden = false;
    } else {
      btn.hidden = true;
    }
  }

  function renderUpdaterSettings() {
    const desc = $("set-updater-status");
    const restartBtn = $("btn-restart-app");
    if (!desc) return;
    if (state.updateReady) {
      desc.textContent = `已安装最新 yt-dlp ${state.updateInfo ? state.updateInfo.latest_version : ""}，重启程序后立即生效`;
      if (restartBtn) restartBtn.hidden = false;
    } else if (state.updateInfo && state.updateInfo.ok) {
      if (state.updateInfo.has_update) {
        desc.textContent = `当前版本 ${state.updateInfo.current_version} → 发现最新版 ${state.updateInfo.latest_version}`;
      } else {
        desc.textContent = `当前内核 yt-dlp ${state.updateInfo.current_version} 已是最新版本`;
      }
      if (restartBtn) restartBtn.hidden = true;
    } else {
      desc.textContent = `当前内核版本：yt-dlp ${state.env.ytdlp_version || "--"}`;
      if (restartBtn) restartBtn.hidden = true;
    }
  }

  function getVideoFormatPreset(id) {
    const key = String(id || "mp4").toLowerCase();
    return (
      (state.videoFormats || []).find((p) => p.id === key) ||
      (state.videoFormats && state.videoFormats[0]) ||
      { id: "mp4", label: "MP4 · H.264（安卓 / iPhone 通用兼容）", short: "MP4 · H.264", badge: "MP4", ext: "mp4" }
    );
  }

  function populateGroupedVideoFormatSelect(sel, useShort) {
    if (!sel) return;
    const list = state.videoFormats && state.videoFormats.length ? state.videoFormats : [getVideoFormatPreset("mp4")];
    const groups = new Map();
    list.forEach((p) => {
      const g = p.group || "视频格式";
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(p);
    });
    sel.innerHTML = [...groups.entries()]
      .map(([g, items]) => {
        const opts = items
          .map((p) => `<option value="${esc(p.id)}" title="${esc(p.label)}">${esc(useShort ? p.short : p.label)}</option>`)
          .join("");
        return `<optgroup label="${esc(g)}">${opts}</optgroup>`;
      })
      .join("");
  }

  function syncVideoContainerSelects(containerId) {
    const val = containerId || state.settings.container || "mp4";
    const qSel = $("quick-video-container");
    const sSel = $("set-container");
    if (qSel && !qSel.options.length) populateGroupedVideoFormatSelect(qSel, true);
    if (sSel && !sSel.options.length) populateGroupedVideoFormatSelect(sSel, false);
    if (qSel && [...qSel.options].some((o) => o.value === val)) qSel.value = val;
    if (sSel && [...sSel.options].some((o) => o.value === val)) sSel.value = val;
  }

  function refreshVideoCardsContainerBadge(containerId) {
    const preset = getVideoFormatPreset(containerId);
    const badge = preset.badge || "AUTO";
    (state.formats.video || []).forEach((item) => {
      if (item && typeof item.meta === "string" && item.meta.includes(" / ")) {
        const parts = item.meta.split(" / ");
        parts[0] = badge;
        item.meta = parts.join(" / ");
      } else if (item && typeof item.meta === "string" && item.meta.includes(" · ")) {
        const parts = item.meta.split(" · ");
        parts[0] = badge;
        item.meta = parts.join(" · ");
      }
    });
    renderFormats();
  }

  function syncQuickSubBar() {
    const s = state.settings;
    const wCb = $("quick-write-subs");
    const tCb = $("quick-translate-subs");
    const langSel = $("quick-translate-lang");
    const modeSel = $("quick-translate-mode");
    const embSel = $("quick-embed-mode");
    const subsOn = !!(s.write_subs || s.translate_subs);
    if (wCb) wCb.checked = subsOn;
    if (tCb) tCb.checked = !!s.translate_subs;
    if (langSel) {
      langSel.value = s.translate_target_lang || "zh-CN";
      langSel.disabled = !s.translate_subs;
    }
    if (modeSel) {
      modeSel.value = s.translate_mode || "bilingual";
      modeSel.disabled = !s.translate_subs;
    }
    if (embSel) {
      embSel.value = s.sub_embed_mode || "hard";
      embSel.disabled = !subsOn;
    }

    const mCb = $("quick-mirror");
    const pCb = $("quick-phash");
    const pStr = $("quick-phash-strength");
    const pHint = $("quick-phash-hint");
    if (mCb) mCb.checked = !!s.video_mirror;
    if (pCb) pCb.checked = !!s.phash_shift;
    if (pStr) {
      pStr.value = s.phash_strength || "standard";
      pStr.disabled = !s.phash_shift;
    }
    if (pHint) {
      const vth = s.phash_video_threshold || 20;
      const ath = s.phash_audio_threshold || 35;
      pHint.textContent = s.phash_shift
        ? `阈值 DCT≥${vth}/64 · BER≥${ath}%`
        : s.video_mirror
          ? "下载时自动左右镜像"
          : "DCT + Bark 闭环校验";
    }
    syncVideoContainerSelects(s.container || "mp4");
  }

  function updateDiskUi(disk) {
    if (!disk) return;
    $("disk-free-text").textContent = `存储空间: ${disk.free_text} 可用`;
    $("footer-outdir").textContent = disk.path || state.settings.output_dir || "";
    $("btn-open-outdir").title = `打开目录：${disk.path || ""}`;
  }

  // ------------------------------------------------------------------ formats
  function renderFormats() {
    const vBox = $("video-formats");
    const aBox = $("audio-formats");
    const selId = state.selectedFormat ? state.selectedFormat.id : "";

    const renderList = (box, items) => {
      box.innerHTML = items
        .map((item) => {
          const selected = item.id === selId ? " selected" : "";
          return `
            <button type="button" class="fmt-option${selected}" data-fmt-id="${esc(item.id)}" data-fmt-kind="${esc(item.kind)}">
              <span class="fmt-left">
                <span class="fmt-radio"></span>
                <span class="fmt-label">${esc(item.label)}</span>
              </span>
              <span class="fmt-meta">${esc(item.meta)}</span>
            </button>
          `;
        })
        .join("");
    };

    renderList(vBox, state.formats.video || []);
    renderList(aBox, state.formats.audio || []);

    document.querySelectorAll(".fmt-option").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.dataset.fmtId;
        const all = [...(state.formats.video || []), ...(state.formats.audio || [])];
        const found = all.find((x) => x.id === id);
        if (found) {
          state.selectedFormat = found;
          renderFormats();
        }
      });
    });
  }

  function resetToDefaultFormats() {
    state.formats = {
      video: [...(state.defaultFormats.video || [])],
      audio: [...(state.defaultFormats.audio || [])],
    };
    state.rawFormats = [];
    if (!state.selectedFormat || !state.formats.video.concat(state.formats.audio).some((x) => x.id === state.selectedFormat.id)) {
      state.selectedFormat = state.formats.video[0] || null;
    }
    $("btn-raw-formats").hidden = true;
    renderFormats();
  }

  // ------------------------------------------------------------------ preview
  function updateCtaLabel() {
    const label = $("btn-download-label");
    if (state.parsed && state.parsed.is_playlist) {
      const checked = document.querySelectorAll("#playlist-list input[type='checkbox']:checked").length;
      label.textContent = checked > 0 ? `立即下载已选资源 (${checked} 项)` : "请至少勾选 1 个视频";
      return;
    }
    const urls = extractUrls($("url-input").value);
    if (urls.length > 1) {
      label.textContent = `批量加入下载队列 (${urls.length} 个链接)`;
    } else {
      label.textContent = "立即下载所选资源";
    }
  }

  function showPreviewSection(which) {
    $("preview-idle").hidden = which !== "idle";
    $("preview-error").hidden = which !== "error";
    $("preview-video").hidden = which !== "video";
    $("preview-playlist").hidden = which !== "playlist";
  }

  function renderParsedResult(data) {
    state.parsed = data;
    if (data.is_playlist) {
      showPreviewSection("playlist");
      $("btn-raw-formats").hidden = true;
      $("playlist-title").textContent = data.title || "播放列表";
      $("playlist-sub").textContent = `${data.extractor || ""} · 共 ${data.entry_count || 0} 个视频（使用下方所选清晰度批量下载）`;
      const list = $("playlist-list");
      list.innerHTML = (data.entries || [])
        .map(
          (e, i) => `
          <label class="pl-row">
            <input type="checkbox" data-pl-index="${i}" checked />
            <span class="pl-idx">#${esc(e.index)}</span>
            <span class="pl-name" title="${esc(e.title)}">${esc(e.title)}</span>
            <span class="pl-dur">${esc(e.duration_str || "")}</span>
          </label>
        `
        )
        .join("");
      list.querySelectorAll("input[type='checkbox']").forEach((cb) => {
        cb.addEventListener("change", updateCtaLabel);
      });
      resetToDefaultFormats();
      updateCtaLabel();
      return;
    }

    showPreviewSection("video");
    const img = $("preview-thumb");
    const fb = $("preview-thumb-fallback");
    if (data.thumb_data) {
      img.src = data.thumb_data;
      img.hidden = false;
      fb.hidden = true;
    } else {
      img.hidden = true;
      fb.hidden = false;
    }
    const durBadge = $("preview-duration");
    if (data.duration_str) {
      durBadge.textContent = data.duration_str;
      durBadge.hidden = false;
    } else {
      durBadge.hidden = true;
    }

    $("preview-title").textContent = data.title || data.url;
    $("preview-uploader").textContent = data.uploader || "未知创作者";
    const extTag = $("preview-extractor");
    if (data.extractor) {
      extTag.textContent = data.extractor;
      extTag.hidden = false;
    } else {
      extTag.hidden = true;
    }

    $("preview-stat-dur").textContent = data.duration_str ? `时长 ${data.duration_str}` : "";
    $("preview-stat-size").textContent = data.size_text ? `约 ${data.size_text}` : "";
    $("preview-stat-date").textContent = data.upload_date ? `发布 ${data.upload_date}` : "";
    $("preview-stat-subs").textContent = data.subtitles_summary ? `字幕：${data.subtitles_summary}` : "";

    updatePreviewFavButton();

    if (data.formats) {
      state.formats = data.formats;
      state.rawFormats = data.raw_formats || [];
      state.selectedFormat = (data.formats.video && data.formats.video[0]) || (data.formats.audio && data.formats.audio[0]) || null;
      $("btn-raw-formats").hidden = state.rawFormats.length === 0;
      renderFormats();
    }
    updateCtaLabel();
  }

  function updatePreviewFavButton() {
    const btn = $("btn-preview-fav");
    if (!state.parsed) return;
    const fav = isFavorited(state.parsed.url);
    btn.classList.toggle("active", fav);
    btn.title = fav ? "取消收藏" : "添加到收藏夹";
  }

  // ------------------------------------------------------------------ queue
  function switchQueueTab(qtab) {
    state.activeQueueTab = qtab;
    document.querySelectorAll(".queue-tab-btn").forEach((b) => {
      const on = b.dataset.qtab === qtab;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    document.querySelectorAll(".qtab-pane").forEach((p) => {
      p.classList.toggle("active", p.id === `qpane-${qtab}`);
    });
    if (qtab === "history") renderHistory();
    if (qtab === "favorites") renderFavorites();
  }

  function renderQueue() {
    const list = $("queue-list");
    const empty = $("queue-empty");
    const pill = $("queue-active-pill");
    const badge = $("qtab-queue-count");

    const activeCount = state.tasks.filter((t) => ["queued", "running", "postprocessing"].includes(t.state)).length;
    if (activeCount > 0) {
      pill.textContent = `${activeCount} 进行中`;
      pill.classList.add("active");
    } else {
      pill.textContent = state.tasks.length ? `共 ${state.tasks.length} 项` : "空闲";
      pill.classList.remove("active");
    }
    if (badge) {
      const n = activeCount > 0 ? activeCount : state.tasks.length;
      badge.textContent = n;
      badge.hidden = n === 0;
      badge.classList.toggle("busy", activeCount > 0);
    }

    if (!state.tasks.length) {
      list.innerHTML = "";
      list.hidden = true;
      empty.hidden = false;
      setIdleFooter();
      return;
    }
    list.hidden = false;
    empty.hidden = true;

    list.innerHTML = state.tasks.map(renderTaskCard).join("");

    list.querySelectorAll("[data-action]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const action = btn.dataset.action;
        const tid = Number(btn.dataset.tid);
        const task = state.tasks.find((x) => x.id === tid);
        if (!task) return;
        handleTaskAction(action, task);
      });
    });

    if (!state.parsing) setIdleFooter();
  }

  function renderTaskCard(t) {
    const thumbHtml = t.thumb_data
      ? `<img src="${t.thumb_data}" alt="" />`
      : `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="5" width="18" height="14" rx="3"/><polygon points="10 9 15 12 10 15" fill="currentColor" stroke="none"/></svg>`;

    const durHtml = t.duration_str ? `<span class="task-thumb-dur">${esc(t.duration_str)}</span>` : "";

    let actionsHtml = "";
    let bodyBottom = "";

    if (t.state === "running" || t.state === "postprocessing") {
      const isIndet = t.state === "postprocessing" || (t.state === "running" && !t.percent && !t.downloaded_bytes);
      const leftInfo =
        t.state === "postprocessing"
          ? esc(t.status_text)
          : [t.size_text, t.speed_text, t.eta_text ? `剩余 ${t.eta_text}` : ""].filter(Boolean).join(" · ") || esc(t.status_text);
      const pctText = t.state === "postprocessing" ? "处理中" : `${Math.round(t.percent || 0)}%`;
      actionsHtml = `
        <button class="task-micro-btn" data-action="cancel" data-tid="${t.id}" title="取消下载">
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M18 6L6 18M6 6l12 12"/></svg>
        </button>`;
      bodyBottom = `
        <div class="task-meta-row">
          <span class="task-meta-left">${leftInfo}</span>
          <span class="task-pct">${pctText}</span>
        </div>
        <div class="progress-track">
          <div class="progress-fill${isIndet ? " indeterminate" : ""}" style="width:${Math.min(100, t.percent || 0)}%"></div>
        </div>`;
    } else if (t.state === "queued") {
      actionsHtml = `
        <button class="task-micro-btn" data-action="cancel" data-tid="${t.id}" title="取消任务">
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M18 6L6 18M6 6l12 12"/></svg>
        </button>`;
      bodyBottom = `
        <div class="task-meta-row">
          <span class="task-waiting"><span class="pulse-dot"></span>等待下载...</span>
          <span class="task-badge">${esc(t.quality_tag)}</span>
        </div>`;
    } else if (t.state === "finished") {
      actionsHtml = `
        ${
          t.filepath
            ? `<button class="task-micro-btn" data-action="edit-sub" data-tid="${t.id}" title="在字幕编辑工作台打开">
                <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 13h5M7 16h10"/></svg>
              </button>
              <button class="task-micro-btn" data-action="play" data-tid="${t.id}" title="播放文件">
                <svg viewBox="0 0 24 24" width="12" height="12" fill="currentColor"><polygon points="7 5 19 12 7 19 7 5"/></svg>
              </button>`
            : ""
        }
        <button class="task-micro-btn" data-action="reveal" data-tid="${t.id}" title="打开所在文件夹">
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
        </button>`;
      const rawParts = String(t.status_text || "已完成")
        .split(" · ")
        .map((s) => s.trim())
        .filter(Boolean);
      const primaryStatus = rawParts[0] || "已完成";
      const extraTags = rawParts.slice(1);
      const tagsHtml = extraTags.length
        ? `<div class="task-tags-row">${extraTags.map((tg) => `<span class="task-tag-pill">${esc(tg)}</span>`).join("")}</div>`
        : "";
      bodyBottom = `
        <div class="task-meta-row">
          <span class="task-meta-left">
            <span class="task-badge">${esc(t.quality_tag)}</span>
            <span>${esc(t.size_text || "")}</span>
          </span>
          <span class="task-ok">
            <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>
            ${esc(primaryStatus)}
          </span>
        </div>${tagsHtml}`;
    } else if (t.state === "error") {
      actionsHtml = `
        <button class="task-micro-btn" data-action="retry" data-tid="${t.id}" title="重新下载">
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M23 4v6h-6"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>
        </button>
        <button class="task-micro-btn" data-action="remove" data-tid="${t.id}" title="移除">
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M18 6L6 18M6 6l12 12"/></svg>
        </button>`;
      bodyBottom = `
        <div class="task-meta-row">
          <span class="task-err-text" data-action="show-error" data-tid="${t.id}" title="点击查看详细错误">
            ✕ ${esc(t.hint || t.error || "下载失败（点击查看详情）")}
          </span>
        </div>`;
    } else {
      // cancelled
      actionsHtml = `
        <button class="task-micro-btn" data-action="retry" data-tid="${t.id}" title="继续下载">
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M23 4v6h-6"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>
        </button>
        <button class="task-micro-btn" data-action="remove" data-tid="${t.id}" title="移除">
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M18 6L6 18M6 6l12 12"/></svg>
        </button>`;
      bodyBottom = `
        <div class="task-meta-row">
          <span class="task-meta-left">已取消 · 可随时重试续传</span>
        </div>`;
    }

    return `
      <article class="task-card ${esc(t.state)}">
        <div class="task-thumb">${thumbHtml}${durHtml}</div>
        <div class="task-body">
          <div class="task-top">
            <div class="task-title" title="${esc(t.title)}">${esc(t.title)}</div>
            <div class="task-actions">${actionsHtml}</div>
          </div>
          ${bodyBottom}
        </div>
      </article>
    `;
  }

  async function handleTaskAction(action, task) {
    if (!api()) return;
    if (action === "cancel") {
      await api().cancel_task(task.id);
    } else if (action === "retry") {
      await api().retry_task(task.id);
      toast("已重新加入队列");
    } else if (action === "remove") {
      await api().remove_task(task.id);
    } else if (action === "play") {
      const r = await api().open_file(task.filepath);
      if (!r.ok) toast(r.error || "无法打开文件");
    } else if (action === "edit-sub") {
      if (window.TikTokDownStudio && task.filepath) {
        window.TikTokDownStudio.openVideo(task.filepath);
      }
    } else if (action === "reveal") {
      const r = await api().reveal_file(task.filepath, task.output_dir);
      if (!r.ok) toast(r.error || "无法打开目录");
    } else if (action === "show-error") {
      openErrorModal(task);
    }
  }

  // ------------------------------------------------------------------ history & favorites
  function updateNavCounts() {
    const hc = $("nav-history-count");
    hc.textContent = state.history.length;
    hc.hidden = state.history.length === 0;
    const fc = $("nav-fav-count");
    fc.textContent = state.favorites.length;
    fc.hidden = state.favorites.length === 0;
  }

  function renderHistory() {
    updateNavCounts();
    const q = ($("history-search").value || "").trim().toLowerCase();
    const items = state.history.filter(
      (x) =>
        !q ||
        (x.title || "").toLowerCase().includes(q) ||
        (x.uploader || "").toLowerCase().includes(q) ||
        (x.quality_tag || "").toLowerCase().includes(q)
    );
    $("history-count-tag").textContent = `${state.history.length} 条`;
    const list = $("history-list");
    list.hidden = items.length === 0;
    $("history-empty").hidden = items.length > 0;
    list.innerHTML = items
      .map(
        (h) => `
      <article class="task-card q-record-card">
        <div class="task-thumb">
          ${h.thumb_data ? `<img src="${h.thumb_data}" alt="" />` : `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.7"><rect x="3" y="5" width="18" height="14" rx="3"/><polygon points="10 9 15 12 10 15" fill="currentColor" stroke="none"/></svg>`}
          ${h.duration_str ? `<span class="task-thumb-dur">${esc(h.duration_str)}</span>` : ""}
        </div>
        <div class="task-body">
          <div class="task-title" title="${esc(h.title)}">${esc(h.title)}</div>
          <div class="q-rec-bottom">
            <div class="q-rec-meta">
              <span class="task-badge">${esc(h.quality_tag || "MP4")}</span>
              ${h.size_text ? `<span>${esc(h.size_text)}</span>` : ""}
              <span class="q-rec-ellipsis" title="${esc(fmtDate(h.created_at))}">${esc(fmtShortDate(h.created_at))}</span>
            </div>
            <div class="task-actions">
              ${
                h.filepath
                  ? `<button class="task-micro-btn" data-h-act="edit-sub" data-id="${esc(h.id)}" title="在字幕编辑工作台打开">
                      <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.1"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 13h5M7 16h10"/></svg>
                    </button>
                    <button class="task-micro-btn" data-h-act="play" data-id="${esc(h.id)}" title="打开文件">
                      <svg viewBox="0 0 24 24" width="11" height="11" fill="currentColor"><polygon points="7 5 19 12 7 19 7 5"/></svg>
                    </button>`
                  : ""
              }
              <button class="task-micro-btn" data-h-act="reveal" data-id="${esc(h.id)}" title="打开所在文件夹">
                <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
              </button>
              <button class="task-micro-btn" data-h-act="redownload" data-id="${esc(h.id)}" title="重新解析/下载">
                <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M23 4v6h-6"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>
              </button>
              <button class="task-micro-btn" data-h-act="del" data-id="${esc(h.id)}" title="删除记录">
                <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round"><path d="M18 6L6 18M6 6l12 12"/></svg>
              </button>
            </div>
          </div>
        </div>
      </article>`
      )
      .join("");

    list.querySelectorAll("[data-h-act]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const act = btn.dataset.hAct;
        const item = state.history.find((x) => x.id === btn.dataset.id);
        if (!item || !api()) return;
        if (act === "play") {
          const r = await api().open_file(item.filepath);
          if (!r.ok) toast(r.error || "文件不存在");
        } else if (act === "edit-sub") {
          if (window.TikTokDownStudio && item.filepath) {
            window.TikTokDownStudio.openVideo(item.filepath);
          }
        } else if (act === "reveal") {
          await api().reveal_file(item.filepath, item.output_dir);
        } else if (act === "redownload") {
          loadUrlAndParse(item.url);
        } else if (act === "del") {
          const r = await api().remove_history(item.id);
          state.history = r.history || [];
          renderHistory();
        }
      });
    });
  }

  function renderFavorites() {
    updateNavCounts();
    const q = ($("fav-search").value || "").trim().toLowerCase();
    const items = state.favorites.filter(
      (x) =>
        !q ||
        (x.title || "").toLowerCase().includes(q) ||
        (x.uploader || "").toLowerCase().includes(q) ||
        (x.url || "").toLowerCase().includes(q)
    );
    $("fav-count-tag").textContent = `${state.favorites.length} 个`;
    const list = $("favorites-list");
    list.hidden = items.length === 0;
    $("favorites-empty").hidden = items.length > 0;
    list.innerHTML = items
      .map(
        (f) => `
      <article class="task-card q-record-card">
        <div class="task-thumb">
          ${f.thumb_data ? `<img src="${f.thumb_data}" alt="" />` : `<svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>`}
          ${f.duration_str ? `<span class="task-thumb-dur">${esc(f.duration_str)}</span>` : ""}
        </div>
        <div class="task-body">
          <div class="task-title" title="${esc(f.title)}">${esc(f.title)}</div>
          <div class="q-rec-bottom">
            <div class="q-rec-meta">
              ${f.extractor ? `<span class="task-badge">${esc(f.extractor)}</span>` : ""}
              <span class="q-rec-ellipsis" title="${esc(f.uploader || fmtDate(f.created_at))}">${esc(f.uploader || fmtShortDate(f.created_at))}</span>
            </div>
            <div class="task-actions">
              <button class="text-pill-btn q-parse-pill" data-f-act="parse" data-url="${esc(f.url)}">解析</button>
              <button class="task-micro-btn" data-f-act="copy" data-url="${esc(f.url)}" title="复制链接">
                <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
              </button>
              <button class="task-micro-btn" data-f-act="del" data-url="${esc(f.url)}" title="取消收藏">
                <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round"><path d="M18 6L6 18M6 6l12 12"/></svg>
              </button>
            </div>
          </div>
        </div>
      </article>`
      )
      .join("");

    list.querySelectorAll("[data-f-act]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const act = btn.dataset.fAct;
        const url = btn.dataset.url;
        if (!api()) return;
        if (act === "parse") {
          loadUrlAndParse(url);
        } else if (act === "copy") {
          await api().copy_text(url);
          toast("已复制链接");
        } else if (act === "del") {
          const r = await api().remove_favorite(url);
          state.favorites = r.favorites || [];
          renderFavorites();
          updatePreviewFavButton();
        }
      });
    });
  }

  // ------------------------------------------------------------------ logs
  function renderLogs() {
    const box = $("log-console");
    box.innerHTML = state.logs
      .map((l) => `<div class="log-line ${esc(l.level)}">${esc(l.ts)} ${esc(l.text)}</div>`)
      .join("");
    box.scrollTop = box.scrollHeight;
  }

  function appendLog(entry) {
    state.logs.push(entry);
    if (state.logs.length > 600) state.logs.shift();
    if (!$("settings-modal").hidden) {
      const box = $("log-console");
      const div = document.createElement("div");
      div.className = `log-line ${entry.level}`;
      div.textContent = `${entry.ts} ${entry.text}`;
      box.appendChild(div);
      box.scrollTop = box.scrollHeight;
    }
  }

  // ------------------------------------------------------------------ actions
  function switchTab(tab) {
    if (tab === "history" || tab === "favorites") {
      switchTab("download");
      switchQueueTab(tab);
      return;
    }
    state.activeTab = tab;
    document.querySelectorAll(".nav-pill").forEach((b) => {
      const on = b.dataset.tab === tab;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    document.querySelectorAll(".view-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `view-${tab}`);
    });
    if (tab === "download") {
      if (state.activeQueueTab === "history") renderHistory();
      if (state.activeQueueTab === "favorites") renderFavorites();
    }
    if (tab === "avatar" && window.TikTokDownAvatar) window.TikTokDownAvatar.onTabActivated();
    if (tab === "editor" && window.TikTokDownStudio) window.TikTokDownStudio.onTabActivated();
  }

  window.__appToast = toast;
  window.__appSetFooter = setFooterStatus;
  window.__appSetIdleFooter = setIdleFooter;
  window.__appSwitchTab = switchTab;
  window.__openToolsModal = (opts) => openToolsModal(opts || {});
  window.__ensureFfmpegReady = (reason, onContinue) => {
    if (state.env.ffmpeg_ok) {
      if (typeof onContinue === "function") onContinue();
      return true;
    }
    openToolsModal({ reason: reason || "当前功能需要 FFmpeg 音视频引擎，建议点击下方一键下载安装（免配置，约 88 MB）。", onContinue: onContinue || null });
    return false;
  };

  function loadUrlAndParse(url) {
    switchTab("download");
    $("url-input").value = url;
    onUrlInputChange();
    doParse();
  }

  function onUrlInputChange() {
    const val = $("url-input").value;
    $("btn-clear-input").hidden = !val.trim();
    const urls = extractUrls(val);
    const batch = $("batch-indicator");
    if (urls.length > 1) {
      batch.textContent = `批量模式 · ${urls.length} 个链接`;
      batch.hidden = false;
    } else {
      batch.hidden = true;
    }
    updateCtaLabel();
  }

  async function doPaste() {
    if (!api()) return;
    const res = await api().paste_clipboard();
    const text = (res && res.text) || "";
    if (!text) {
      toast("剪贴板为空");
      return;
    }
    $("url-input").value = text;
    onUrlInputChange();
    const urls = res.urls || extractUrls(text);
    if (urls.length === 1 && state.settings.auto_parse_on_paste) {
      doParse();
    } else if (urls.length > 1) {
      toast(`已识别 ${urls.length} 个链接，可直接批量下载`);
    } else {
      toast("已粘贴内容");
    }
  }

  async function doParse(preferredCookieSource = "") {
    if (!api()) return;
    const raw = $("url-input").value.trim();
    const urls = extractUrls(raw);
    if (!urls.length) {
      toast("请先粘贴视频链接");
      $("url-input").focus();
      return;
    }
    state.parsing = true;
    state.parsedCookieSource = "";
    $("btn-parse").disabled = true;
    $("btn-parse-text").textContent = "解析中...";
    setFooterStatus({ text: "正在提取视频元数据...", percent: 12, busy: true });

    const r = await api().parse_url(raw, preferredCookieSource || "");
    if (!r.ok) {
      state.parsing = false;
      $("btn-parse").disabled = false;
      $("btn-parse-text").textContent = "解析视频信息";
      setIdleFooter();
      toast(r.error || "请输入有效链接");
    }
  }

  async function doDownload(skipFfmpegCheck = false) {
    if (!api()) return;
    const fmt = state.selectedFormat || (state.formats.video && state.formats.video[0]) || null;
    if (!skipFfmpegCheck && !state.env.ffmpeg_ok) {
      const s = state.settings;
      const isAudio = fmt && fmt.kind === "audio";
      const needsMergeOrConv = !isAudio && ((s.container || "mp4") !== "auto" || (fmt && String(fmt.spec || "").includes("+")));
      const needsPost = !!(s.video_mirror || s.phash_shift || s.write_subs || s.translate_subs);
      if (isAudio || needsMergeOrConv || needsPost) {
        const reasons = [];
        if (isAudio) reasons.push("提取纯音频");
        if (needsMergeOrConv) reasons.push("合并高清音视频 / 转换手机视频格式");
        if (s.video_mirror) reasons.push("镜像");
        if (s.phash_shift) reasons.push("改哈希");
        if (s.write_subs || s.translate_subs) reasons.push("字幕生成与烧录");
        openToolsModal({
          reason: `当前电脑尚未安装 FFmpeg，无法执行「${reasons.join("、")}」（YouTube 1080P/4K 也可能只能降级为低清）。建议先一键安装（约 88 MB，免配置）。`,
          onContinue: () => doDownload(true),
        });
        return;
      }
    }

    // Case 1: Parsed playlist with checkboxes
    if (state.parsed && state.parsed.is_playlist) {
      const checked = [...document.querySelectorAll("#playlist-list input[type='checkbox']:checked")].map((c) =>
        Number(c.dataset.plIndex)
      );
      if (!checked.length) {
        toast("请至少勾选一个播放列表项目");
        return;
      }
      const items = checked
        .map((i) => state.parsed.entries[i])
        .filter((e) => e && e.url)
        .map((e) => ({
          url: e.url,
          id: e.id || "",
          extractor: e.extractor || "",
          title: e.title,
          uploader: e.uploader || state.parsed.uploader || "",
          duration_str: e.duration_str || "",
          thumb_data: state.parsed.thumb_data || "",
          thumb_path: state.parsed.thumb_path || "",
        }));
      const container = state.settings.container || "mp4";
      const r = await api().start_download({ items, format: fmt, single_item: true, container, cookie_source: state.parsedCookieSource || "" });
      if (r.ok) {
        switchQueueTab("queue");
        toast(`已将 ${r.count} 个视频加入下载队列`);
        updateDiskUi(r.disk);
      }
      return;
    }

    const raw = $("url-input").value.trim();
    const urls = extractUrls(raw);

    // Case 2: Parsed single video matches current input (or input is empty while preview exists)
    if (state.parsed && !state.parsed.is_playlist && (urls.length <= 1)) {
      const inputMatches = !urls.length || urls[0] === state.parsed.url || raw.includes(state.parsed.id || "\0");
      if (inputMatches) {
        const item = {
          url: state.parsed.url,
          id: state.parsed.id || "",
          extractor: state.parsed.extractor || "",
          title: state.parsed.title,
          uploader: state.parsed.uploader || "",
          duration_str: state.parsed.duration_str || "",
          thumb_data: state.parsed.thumb_data || "",
          thumb_path: state.parsed.thumb_path || "",
          size_text: (fmt && fmt.meta) || state.parsed.size_text || "",
        };
        const r = await api().start_download({ items: [item], format: fmt, single_item: false, container: state.settings.container || "mp4", cookie_source: state.parsedCookieSource || "" });
        if (r.ok) {
          switchQueueTab("queue");
          toast("已加入下载队列");
          updateDiskUi(r.disk);
        }
        return;
      }
    }

    // Case 3: Direct download (1 or multiple URLs without parsing)
    if (!urls.length) {
      toast("请先输入或粘贴视频链接");
      $("url-input").focus();
      return;
    }
    const items = urls.map((u) => ({ url: u, title: u }));
    const r = await api().start_download({ items, format: fmt, single_item: false, container: state.settings.container || "mp4", cookie_source: "" });
    if (r.ok) {
      switchQueueTab("queue");
      toast(r.count > 1 ? `已批量加入 ${r.count} 个任务` : "已加入下载队列");
      $("url-input").value = "";
      onUrlInputChange();
      updateDiskUi(r.disk);
    } else {
      toast(r.error || "添加任务失败");
    }
  }

  // ------------------------------------------------------------------ modals
  function updateSubStylePreview() {
    const stage = $("sub-preview-stage");
    const cap = $("sub-preview-caption");
    const mainEl = $("sub-pv-main");
    const subEl = $("sub-pv-sub");
    if (!stage || !cap) return;

    const fontId = $("set-sub-font").value || "DouyinSans";
    const fontMeta = (state.subtitleFonts || []).find((f) => f.id === fontId);
    const fontCss = (fontMeta && fontMeta.css) || `'${fontId}', 'Microsoft YaHei UI', sans-serif`;
    const sizeRef = Number($("set-sub-size").value) || 50;
    const pos = $("set-sub-position").value || "bottom";
    const marginPct = Number($("set-sub-margin").value) || 12;
    const color = $("set-sub-color").value || "#FFFFFF";
    const secColor = $("set-sub-sec-color").value || "#FFE64D";
    const outlineColor = $("set-sub-outline-color").value || "#12141A";
    const outlineW = Number($("set-sub-outline-width").value ?? 3);
    const bgBox = $("set-sub-bg-box").checked;

    $("lbl-sub-size").textContent = sizeRef;
    $("lbl-sub-margin").textContent = marginPct;
    $("lbl-sub-outline").textContent = outlineW;

    // Position alignment inside preview stage
    stage.style.justifyContent = pos === "top" ? "flex-start" : pos === "center" ? "center" : "flex-end";
    const effPct = pos === "lower_mid" ? Math.max(marginPct, 22) : marginPct;
    const padPx = pos === "center" ? 10 : Math.round((effPct / 100) * 110);
    stage.style.paddingTop = pos === "top" ? `${padPx}px` : "10px";
    stage.style.paddingBottom = pos === "bottom" || pos === "lower_mid" ? `${padPx}px` : "10px";

    const pvPx = Math.max(12, Math.round(sizeRef * 0.34));
    cap.style.fontFamily = fontCss;
    cap.style.background = bgBox ? "rgba(12, 14, 18, 0.56)" : "transparent";
    cap.style.padding = bgBox ? "5px 12px" : "0";

    const ow = bgBox ? 0 : Math.max(0, Math.round(outlineW * 0.45 * 10) / 10);
    const strokeShadow = ow > 0
      ? `${ow}px ${ow}px 0 ${outlineColor}, -${ow}px -${ow}px 0 ${outlineColor}, ${ow}px -${ow}px 0 ${outlineColor}, -${ow}px ${ow}px 0 ${outlineColor}, 0 2px 6px rgba(0,0,0,0.55)`
      : "0 2px 5px rgba(0,0,0,0.45)";

    mainEl.style.fontSize = `${pvPx}px`;
    mainEl.style.color = color;
    mainEl.style.textShadow = strokeShadow;

    subEl.style.fontSize = `${Math.max(10, Math.round(pvPx * 0.78))}px`;
    subEl.style.color = secColor;
    subEl.style.textShadow = strokeShadow;
  }

  function openSettings(tab = "general") {
    const s = state.settings;
    $("set-output-dir").value = s.output_dir || "";
    const tplSel = $("set-template");
    if (!tplSel.options.length && state.templates) {
      tplSel.innerHTML = state.templates.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`).join("");
    }
    if (![...tplSel.options].some((o) => o.value === s.filename_template)) {
      const opt = document.createElement("option");
      opt.value = s.filename_template;
      opt.textContent = s.filename_template;
      tplSel.appendChild(opt);
    }
    tplSel.value = s.filename_template || "%(title)s [%(id)s].%(ext)s";
    $("set-container").value = s.container || "mp4";
    $("set-max-concurrent").value = s.max_concurrent || 2;
    $("set-prefer-compat").checked = !!s.prefer_compat;
    $("set-auto-parse").checked = !!s.auto_parse_on_paste;
    $("set-yes-playlist").checked = !!s.yes_playlist;
    $("set-use-archive").checked = !!s.use_archive;
    $("set-auto-update-ytdlp").checked = s.auto_check_ytdlp_update !== false && s.auto_install_ytdlp_update !== false;

    $("set-write-subs").checked = !!s.write_subs;
    $("set-ai-subs").checked = s.ai_generate_subs !== false;
    $("set-write-auto-subs").checked = s.write_auto_subs !== false;
    $("set-sub-embed-mode").value = s.sub_embed_mode || "hard";
    renderWhisperSelect(s.whisper_model || "base");
    $("set-ai-device").value = s.ai_compute_device || "auto";
    $("set-ai-mirror").value = s.ai_mirror || "auto";
    renderAiManagerTab();
    $("set-sub-langs").value = s.sub_langs || "zh.*,en.*,ja.*,ko.*";
    $("set-translate-subs").checked = !!s.translate_subs;
    $("set-translate-lang").value = s.translate_target_lang || "zh-CN";
    $("set-translate-mode").value = s.translate_mode || "bilingual";
    $("set-sub-font").value = s.sub_font_name || "DouyinSans";
    $("set-sub-size").value = s.sub_font_size || 50;
    $("set-sub-position").value = s.sub_position || "bottom";
    $("set-sub-margin").value = s.sub_margin_v ?? 12;
    $("set-sub-color").value = s.sub_color || "#FFFFFF";
    $("set-sub-sec-color").value = s.sub_secondary_color || "#FFE64D";
    $("set-sub-outline-color").value = s.sub_outline_color || "#12141A";
    $("set-sub-outline-width").value = s.sub_outline_width ?? 3;
    $("set-sub-bg-box").checked = !!s.sub_bg_box;
    updateSubStylePreview();
    $("set-video-mirror").checked = !!s.video_mirror;
    $("set-phash-shift").checked = !!s.phash_shift;
    $("set-phash-strength").value = s.phash_strength || "standard";
    $("set-phash-vth").value = s.phash_video_threshold ?? 20;
    $("set-phash-ath").value = s.phash_audio_threshold ?? 35;
    $("set-embed-thumb").checked = !!s.embed_thumbnail;
    $("set-embed-meta").checked = !!s.embed_metadata;
    $("set-sponsorblock").checked = !!s.sponsorblock;

    $("set-proxy").value = s.proxy || "";
    $("set-rate-limit").value = s.rate_limit || "";
    $("set-fragments").value = s.concurrent_fragments || 4;
    $("set-retries").value = s.retries ?? 10;
    $("set-ffmpeg").value = s.ffmpeg_location || "";
    $("set-extra-args").value = s.extra_args || "";
    renderToolsUi();
    renderEdgeCookies();

    $("settings-env-sub").textContent = `TikTok Down v${state.env.version} · yt-dlp ${state.env.ytdlp_version} · ${
      state.env.ffmpeg_ok ? "FFmpeg 已就绪" : "未检测到 FFmpeg"
    }`;
    renderUpdaterSettings();

    switchSettingsTab(tab);
    renderLogs();
    $("settings-modal").hidden = false;
  }

  function switchSettingsTab(tab) {
    document.querySelectorAll("#settings-modal .modal-tab").forEach((b) => b.classList.toggle("active", b.dataset.stab === tab));
    document.querySelectorAll("#settings-modal .stab-pane").forEach((p) => p.classList.toggle("active", p.id === `stab-${tab}`));
    if (tab === "logs") renderLogs();
    if (tab === "ai") renderAiManagerTab();
  }

  async function saveSettings() {
    if (!api()) return;
    const patch = {
      output_dir: $("set-output-dir").value.trim(),
      filename_template: $("set-template").value,
      container: $("set-container").value,
      max_concurrent: Number($("set-max-concurrent").value) || 2,
      prefer_compat: $("set-prefer-compat").checked,
      auto_parse_on_paste: $("set-auto-parse").checked,
      yes_playlist: $("set-yes-playlist").checked,
      use_archive: $("set-use-archive").checked,
      auto_check_ytdlp_update: $("set-auto-update-ytdlp").checked,
      auto_install_ytdlp_update: $("set-auto-update-ytdlp").checked,
      write_subs: $("set-write-subs").checked || $("set-translate-subs").checked,
      ai_generate_subs: $("set-ai-subs").checked,
      write_auto_subs: $("set-write-auto-subs").checked,
      sub_embed_mode: $("set-sub-embed-mode").value,
      embed_subs: $("set-sub-embed-mode").value !== "none",
      whisper_model: $("set-whisper-model").value,
      ai_compute_device: $("set-ai-device").value || "auto",
      ai_mirror: $("set-ai-mirror").value || "auto",
      sub_langs: $("set-sub-langs").value.trim(),
      translate_subs: $("set-translate-subs").checked,
      translate_target_lang: $("set-translate-lang").value,
      translate_mode: $("set-translate-mode").value,
      sub_font_name: $("set-sub-font").value || "DouyinSans",
      sub_font_size: Number($("set-sub-size").value) || 50,
      sub_position: $("set-sub-position").value || "bottom",
      sub_margin_v: Number($("set-sub-margin").value) || 12,
      sub_color: $("set-sub-color").value || "#FFFFFF",
      sub_secondary_color: $("set-sub-sec-color").value || "#FFE64D",
      sub_outline_color: $("set-sub-outline-color").value || "#12141A",
      sub_outline_width: Number($("set-sub-outline-width").value ?? 3),
      sub_bg_box: $("set-sub-bg-box").checked,
      video_mirror: $("set-video-mirror").checked,
      phash_shift: $("set-phash-shift").checked,
      phash_strength: $("set-phash-strength").value || "standard",
      phash_video_threshold: Number($("set-phash-vth").value) || 20,
      phash_audio_threshold: Number($("set-phash-ath").value) || 35,
      embed_thumbnail: $("set-embed-thumb").checked,
      embed_metadata: $("set-embed-meta").checked,
      embed_chapters: $("set-embed-meta").checked,
      sponsorblock: $("set-sponsorblock").checked,
      proxy: $("set-proxy").value.trim(),
      rate_limit: $("set-rate-limit").value.trim(),
      concurrent_fragments: Number($("set-fragments").value) || 4,
      retries: Number($("set-retries").value) || 0,
      ffmpeg_location: $("set-ffmpeg").value.trim(),
      extra_args: $("set-extra-args").value.trim(),
    };
    const r = await api().save_settings(patch);
    if (r.ok) {
      state.settings = r.settings;
      state.defaultFormats = r.default_formats;
      state.env.ffmpeg_ok = r.ffmpeg_ok;
      state.env.ffmpeg_path = r.ffmpeg_path;
      if (r.tools) applyToolsPayload(r.tools);
      applyAiPayload(r);
      updateDiskUi(r.disk);
      syncQuickSubBar();
      renderEdgeCookies();
      if (!state.parsed) resetToDefaultFormats();
      else refreshVideoCardsContainerBadge(state.settings.container);
      setIdleFooter();
      $("settings-modal").hidden = true;
      toast("设置已保存");
    }
  }

  // ------------------------------------------------------------------ AI Hardware, Whisper & One-Click Model Deploy
  function fmtSizeMb(mb) {
    const n = Number(mb) || 0;
    if (n <= 0) return "";
    return n >= 1000 ? `${(n / 1024).toFixed(1)}GB` : `${Math.round(n)}MB`;
  }

  function applyAiPayload(payload) {
    if (!payload) return;
    if (payload.hardware) state.hardware = payload.hardware;
    if (payload.runtime_summary) state.runtimeSummary = payload.runtime_summary;
    if (payload.whisper_models) state.whisperModels = payload.whisper_models;
    if (payload.voice_models) state.voiceModels = payload.voice_models;
    if (payload.digital_human_models) state.digitalHumanModels = payload.digital_human_models;
    renderWhisperSelect(state.settings.whisper_model || $("set-whisper-model").value || "base");
    renderAiManagerTab();
    if (window.TikTokDownStudio && window.TikTokDownStudio.syncCatalogs) {
      window.TikTokDownStudio.syncCatalogs({
        hardware: state.hardware,
        voice_models: state.voiceModels,
        whisper_models: state.whisperModels,
      });
    }
    if (window.TikTokDownAvatar && window.TikTokDownAvatar.syncCatalogs) {
      window.TikTokDownAvatar.syncCatalogs({
        hardware: state.hardware,
        voice_models: state.voiceModels,
        digital_human_models: state.digitalHumanModels,
      });
    }
  }

  function renderWhisperSelect(selectedId) {
    const sel = $("set-whisper-model");
    if (!sel || !state.whisperModels.length) return;
    const target = selectedId || sel.value || state.settings.whisper_model || "base";
    sel.innerHTML = state.whisperModels
      .map((m) => {
        const tag = m.ready ? " [已就绪]" : ` [未部署 · ${fmtSizeMb(m.size_mb)}]`;
        return `<option value="${esc(m.id)}">${esc(m.label)}${tag}</option>`;
      })
      .join("");
    if (state.whisperModels.some((m) => m.id === target)) sel.value = target;
    const cur = state.whisperModels.find((m) => m.id === sel.value);
    if (cur && cur.ready) state.lastReadyWhisper = cur.id;
    updateWhisperInlineHint();
  }

  function updateWhisperInlineHint() {
    const sel = $("set-whisper-model");
    const btn = $("btn-deploy-whisper-inline");
    const hint = $("set-whisper-hw-hint");
    if (!sel || !btn || !hint) return;
    const m = state.whisperModels.find((x) => x.id === sel.value);
    if (!m) {
      btn.hidden = true;
      hint.textContent = "";
      return;
    }
    btn.hidden = !!m.ready;
    btn.textContent = `一键部署 (${fmtSizeMb(m.size_mb)})`;
    const adv = m.advice ? `${m.advice.badge} · ${m.advice.note}` : m.desc || "";
    hint.textContent = m.ready ? `已就绪 · ${adv}` : `尚未下载部署 · ${adv}`;
  }

  function renderAiManagerTab() {
    const hw = state.hardware;
    const titleEl = $("ai-hw-title");
    const descEl = $("ai-hw-desc");
    const warnEl = $("ai-hw-warn");
    if (hw && titleEl && descEl) {
      titleEl.textContent = hw.use_cuda ? `GPU 加速已启用 · ${hw.gpu_arch_label}` : `${hw.gpu_arch_label}`;
      descEl.textContent = hw.summary || hw.reason || "";
      if (warnEl) {
        if (hw.driver_warning) {
          warnEl.textContent = hw.driver_warning;
          warnEl.hidden = false;
        } else {
          warnEl.hidden = true;
        }
      }
    }
    const storEl = $("ai-storage-summary");
    if (storEl && state.runtimeSummary) {
      const tot = state.runtimeSummary.total_size_mb || 0;
      storEl.textContent = `AI 运行时与权重占用：${fmtSizeMb(tot) || "0 MB"}`;
    }

    const box = $("ai-models-manager-list");
    if (!box) return;
    const f = state.aiFilter || "all";
    const rows = [];

    const pushRow = (type, m, catLabel) => {
      const ready = !!m.ready;
      const adv = m.advice || { level: "ok", badge: "", note: "" };
      const sizeStr = fmtSizeMb(m.size_mb);
      rows.push(`
        <div class="ai-model-row">
          <div class="ai-model-row-info">
            <div class="ai-model-row-title">
              <span>${esc(m.label.split("（")[0])}</span>
              <span class="ai-hw-chip ${ready ? "ok" : ""}">${ready ? "已就绪" : `未部署 · ${sizeStr}`}</span>
              ${adv.badge ? `<span class="ai-hw-chip ${adv.level === "warn" ? "warn" : "ok"}">${esc(adv.badge)}</span>` : ""}
              <span class="ed-prop-tags">${esc(catLabel)}</span>
            </div>
            <div class="ai-model-row-desc">${esc(m.desc || "")}</div>
          </div>
          <div class="ai-model-row-acts">
            ${
              ready
                ? `<button type="button" class="text-pill-btn" data-ai-uninst="${esc(type)}:${esc(m.id)}">卸载</button>`
                : `<button type="button" class="neu-btn xs-btn" data-ai-dep="${esc(type)}:${esc(m.id)}">一键部署</button>`
            }
          </div>
        </div>`);
    };

    if (f === "all" || f === "whisper") {
      state.whisperModels.forEach((m) => pushRow("whisper", m, "Whisper 字幕识别"));
    }
    state.voiceModels
      .filter((m) => !m.kind.startsWith("api_"))
      .forEach((m) => {
        if (f === "all" || m.engine === f) {
          pushRow("voice", m, m.group ? m.group.split("（")[0] : m.engine);
        }
      });
    if (f === "all" || f === "digital_human") {
      state.digitalHumanModels
        .filter((m) => m.kind === "managed_dh")
        .forEach((m) => {
          pushRow("digital_human", m, m.group ? m.group.split("（")[0] : "数字人模型");
        });
    }

    box.innerHTML = rows.join("") || `<div style="font-size:12px;color:var(--ink-3);padding:12px;text-align:center;">暂无模型记录</div>`;

    box.querySelectorAll("[data-ai-dep]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const [ttype, tid] = btn.dataset.aiDep.split(":");
        openDeployModal(ttype, tid);
      });
    });
    box.querySelectorAll("[data-ai-uninst]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!api()) return;
        const [ttype, tid] = btn.dataset.aiUninst.split(":");
        btn.disabled = true;
        const r = await api().uninstall_ai_model(ttype, tid);
        if (r && r.ok) {
          applyAiPayload(r);
          toast("已卸载该模型权重并释放空间");
        } else {
          btn.disabled = false;
          toast((r && r.error) || "卸载失败");
        }
      });
    });
  }

  function renderDeploySteps(stages, activeIdx, allDone) {
    const el = $("dep-steps-list");
    if (!el) return;
    el.innerHTML = (stages || [])
      .map((st, idx) => {
        const cls = allDone || idx < activeIdx ? "done" : idx === activeIdx ? "active" : "";
        const icon = allDone || idx < activeIdx ? "✓" : idx + 1;
        return `<div class="dep-step-item ${cls}"><span class="dep-step-dot">${icon}</span><span>${esc(st)}</span></div>`;
      })
      .join("");
  }

  function openDeployModal(targetType, targetId, opts = {}) {
    if (state.deploy.active) {
      toast("当前已有模型正在部署中，请等待完成或先取消");
      $("ai-deploy-modal").hidden = false;
      return;
    }
    const list =
      targetType === "whisper"
        ? state.whisperModels
        : targetType === "digital_human"
          ? state.digitalHumanModels
          : state.voiceModels;
    const m = list.find((x) => x.id === targetId);
    if (!m) return;

    state.deploy = {
      active: false,
      jobId: "",
      targetType,
      targetId,
      onSuccess: opts.onSuccess || null,
      onCancel: opts.onCancel || null,
      doneOk: false,
    };

    const shortName = m.label.split("（")[0];
    const hw = state.hardware || { summary: "自动适配本机算力", use_cuda: false };
    $("dep-title").textContent = `下载并自动部署 ${shortName}`;
    $("dep-sub").textContent = "检测到该模型尚未部署，点击一键部署后将全自动配置环境与权重，完成即可直接使用";
    $("dep-model-name").textContent = m.label;
    $("dep-size-chip").textContent = `约 ${fmtSizeMb(m.size_mb)}`;
    $("dep-size-chip").className = "ai-hw-chip";
    $("dep-model-desc").textContent = m.desc || "";
    $("dep-hw-banner").textContent = `当前硬件适配方案：${hw.summary || hw.gpu_arch_label || "CPU / GPU 自动适配"}`;
    const adv = m.advice || {};
    $("dep-advice-note").textContent = adv.note ? `${adv.badge}：${adv.note}` : "";

    $("dep-mirror-sel").value = state.settings.ai_mirror || "auto";
    $("dep-mirror-row").hidden = false;
    $("dep-progress-card").hidden = true;
    $("dep-done-banner").hidden = true;
    $("dep-err-banner").hidden = true;
    $("dep-prog-fill").style.width = "0%";
    $("dep-prog-pct").textContent = "0%";
    $("dep-prog-msg").textContent = "等待开始...";
    $("dep-prog-stats").textContent = "";
    $("dep-log-box").textContent = "";

    $("btn-dep-cancel").hidden = false;
    $("btn-dep-start").hidden = false;
    $("btn-dep-start").disabled = false;
    $("btn-dep-abort").hidden = true;
    $("btn-dep-done").hidden = true;
    $("dep-foot-hint").textContent = "部署完成后自动切换并立即可用，无需任何额外操作";

    $("ai-deploy-modal").hidden = false;
  }

  function closeDeployModal(viaCancel) {
    if (state.deploy.active) {
      toast("部署正在进行中，如需关闭请先点击「取消部署」");
      return;
    }
    $("ai-deploy-modal").hidden = true;
    if (viaCancel && !state.deploy.doneOk && typeof state.deploy.onCancel === "function") {
      state.deploy.onCancel();
    }
  }

  async function startActiveDeploy() {
    if (!api() || state.deploy.active) return;
    const mirror = $("dep-mirror-sel").value || "auto";
    state.deploy.active = true;
    state.deploy.doneOk = false;

    $("dep-mirror-row").hidden = true;
    $("dep-progress-card").hidden = false;
    $("dep-done-banner").hidden = true;
    $("dep-err-banner").hidden = true;
    $("btn-dep-cancel").hidden = true;
    $("btn-dep-start").hidden = true;
    $("btn-dep-abort").hidden = false;
    $("btn-dep-abort").disabled = false;
    $("btn-dep-done").hidden = true;
    $("dep-prog-fill").style.width = "2%";
    $("dep-prog-pct").textContent = "2%";
    $("dep-prog-msg").textContent = "正在启动全自动部署流程...";
    $("dep-log-box").textContent = "正在初始化部署任务...\n";

    const r = await api().start_model_deploy(state.deploy.targetType, state.deploy.targetId, mirror);
    if (!r || !r.ok) {
      state.deploy.active = false;
      $("btn-dep-abort").hidden = true;
      $("btn-dep-cancel").hidden = false;
      $("btn-dep-start").hidden = false;
      $("dep-err-banner").textContent = (r && r.error) || "启动部署失败";
      $("dep-err-banner").hidden = false;
      return;
    }
    state.deploy.jobId = r.job_id || "";
  }

  window.TikTokDownAI = {
    openDeployModal,
    openAiSettings: () => openSettings("ai"),
    getHardware: () => state.hardware,
  };

  function openRawFormatsModal() {
    const body = $("raw-table-body");
    const kindMap = { video: "仅视频", audio: "仅音频", both: "音视频" };
    body.innerHTML = state.rawFormats
      .map(
        (f) => `
      <tr>
        <td><code>${esc(f.format_id)}</code></td>
        <td>${esc(kindMap[f.kind] || f.kind)}</td>
        <td>${esc(f.resolution)}${f.fps ? ` ${f.fps}fps` : ""}</td>
        <td>${esc((f.ext || "").toUpperCase())}</td>
        <td>${esc([f.vcodec, f.acodec].filter(Boolean).join(" / ") || "—")}</td>
        <td>${f.tbr ? `${f.tbr}k` : "—"}</td>
        <td>${esc(f.size_text || "—")}</td>
        <td><button class="neu-btn xs-btn" data-pick-raw="${esc(f.format_id)}">选用</button></td>
      </tr>`
      )
      .join("");
    body.querySelectorAll("[data-pick-raw]").forEach((b) => {
      b.addEventListener("click", () => {
        const fid = b.dataset.pickRaw;
        const f = state.rawFormats.find((x) => x.format_id === fid);
        if (!f) return;
        const spec = f.kind === "video" ? `${f.format_id}+ba/${f.format_id}` : f.format_id;
        const customCard = {
          id: `raw:${f.format_id}`,
          kind: f.kind === "audio" ? "audio" : "video",
          label: `自定义流 #${f.format_id} (${f.resolution})`,
          badge: (f.ext || "").toUpperCase(),
          meta: `${(f.ext || "").toUpperCase()}${f.size_text ? ` / ${f.size_text}` : ""}`,
          spec,
          sort: "",
          extra: [],
          quality_tag: f.height ? `${f.height}P` : (f.ext || "RAW").toUpperCase(),
        };
        const targetArr = customCard.kind === "audio" ? state.formats.audio : state.formats.video;
        const filtered = targetArr.filter((x) => !x.id.startsWith("raw:"));
        filtered.unshift(customCard);
        if (customCard.kind === "audio") state.formats.audio = filtered;
        else state.formats.video = filtered;
        state.selectedFormat = customCard;
        renderFormats();
        $("raw-modal").hidden = true;
        toast(`已选用格式 #${f.format_id}`);
      });
    });
    $("raw-modal").hidden = false;
  }

  function openErrorModal(task) {
    $("err-modal-title").textContent = task.title || task.url;
    const hintEl = $("err-modal-hint");
    if (task.hint) {
      hintEl.textContent = task.hint;
      hintEl.hidden = false;
    } else {
      hintEl.hidden = true;
    }
    state.errorModalText = task.error || "未知错误";
    $("err-modal-body").textContent = state.errorModalText;
    $("error-modal").hidden = false;
  }

  // ------------------------------------------------------------------ cookies status & sync
  const COOKIE_BROWSER_LABELS = {
    chrome: { short: "Chrome", full: "Google Chrome" },
    edge: { short: "Edge", full: "系统 Edge" },
    firefox: { short: "Firefox", full: "Firefox" },
    brave: { short: "Brave", full: "Brave" },
    vivaldi: { short: "Vivaldi", full: "Vivaldi" },
    opera: { short: "Opera", full: "Opera" },
    chromium: { short: "Chromium", full: "Chromium" },
  };

  function renderEdgeCookies() {
    const ec = state.edgeCookies || { exists: false, total: 0, platforms: [] };
    const enabled = state.settings.auto_sync_edge_cookies !== false;
    const browserKey = (state.settings.cookies_browser || "").trim().toLowerCase();
    const cookiesFile = (state.settings.cookies_file || "").trim();
    const browserInfo = browserKey ? (COOKIE_BROWSER_LABELS[browserKey] || { short: browserKey, full: browserKey }) : null;

    const synced = !!browserKey || !!cookiesFile || (ec.total > 0 && enabled);

    const hBtn = $("btn-open-edge-sync");
    const hDot = $("header-edge-dot");
    if (hDot) hDot.classList.toggle("synced", synced);
    const hLbl = $("header-cookies-label");
    if (hLbl) hLbl.textContent = "Cookies";
    const hCnt = $("header-edge-count");
    if (hCnt) {
      if (browserInfo) {
        hCnt.textContent = browserInfo.short;
        hCnt.hidden = false;
      } else if (cookiesFile) {
        hCnt.textContent = "TXT";
        hCnt.hidden = false;
      } else {
        hCnt.textContent = ec.total || 0;
        hCnt.hidden = !ec.total;
      }
    }
    if (hBtn) {
      if (browserInfo) {
        hBtn.title = `当前生效来源：${browserInfo.full} 浏览器 Cookies（解析/下载时由 yt-dlp 直接读取；点击管理内置同步）`;
      } else if (cookiesFile) {
        hBtn.title = `当前生效来源：自定义文件 ${cookiesFile}（点击管理同步）`;
      } else if (ec.total && enabled) {
        hBtn.title = `当前生效来源：内置自动同步 Cookies（共 ${ec.total} 条，来源：${ec.last_source || "内置 Edge"}）；点击管理`;
      } else {
        hBtn.title = "管理 Cookies 来源与内置自动同步";
      }
    }

    const ovBanner = $("edge-override-banner");
    const ovText = $("edge-override-text");
    if (ovBanner && ovText) {
      if (browserInfo) {
        ovText.textContent = `当前偏好设置已优先使用「${browserInfo.full}」浏览器 Cookies（下方已存的 ${ec.total || 0} 条内置同步 Cookies 暂未生效）。`;
        ovBanner.hidden = false;
      } else if (cookiesFile) {
        ovText.textContent = `当前偏好设置已优先使用自定义 cookies.txt 文件（下方内置同步 Cookies 暂未生效）。`;
        ovBanner.hidden = false;
      } else {
        ovBanner.hidden = true;
      }
    }

    const setDesc = $("set-edge-status-desc");
    if (setDesc) {
      if (browserInfo) {
        setDesc.textContent = `当前已选择直接读取「${browserInfo.full}」（内置已存 ${ec.total || 0} 条暂作备用）`;
      } else if (cookiesFile) {
        setDesc.textContent = `当前已选择自定义 cookies.txt 文件（内置已存 ${ec.total || 0} 条暂作备用）`;
      } else {
        setDesc.textContent = ec.total
          ? `当前已同步保存 ${ec.total} 条内置 Cookies（来源：${ec.last_source || "内置 Edge"}），解析下载自动生效`
          : "解析与下载前自动同步保存内置 Edge 会话 Cookies，解决抖音、B站、YouTube 验证";
      }
    }

    const mDot = $("edge-modal-dot");
    if (mDot) mDot.classList.toggle("synced", ec.total > 0 && enabled && !browserKey && !cookiesFile);
    const headline = $("edge-sum-headline");
    if (headline) {
      headline.textContent = ec.total
        ? `内置已自动保存 ${ec.total} 条 Cookies`
        : "尚未同步内置 Cookies";
    }
    const meta = $("edge-sum-meta");
    if (meta) {
      if (ec.total) {
        const ts = ec.last_sync ? `上次同步 ${fmtDate(ec.last_sync)}` : "";
        const src = ec.last_source ? ` · 来源：${ec.last_source}` : "";
        meta.textContent = `${ts}${src} · 持久化保存于 edge_cookies.txt，启动与解析前自动刷新`;
      } else {
        meta.textContent = "点击下方任意站点打开内置 Edge 页面（加载或登录后关闭窗口，即自动同步保存）";
      }
    }
    const toggle = $("edge-modal-auto-toggle");
    if (toggle) toggle.checked = enabled;

    const grid = $("edge-platform-grid");
    const priSel = $("ck-primary-source");
    if (priSel) priSel.value = browserKey || "";
    const fbCb = $("ck-auto-fallback");
    if (fbCb) fbCb.checked = state.settings.cookies_auto_fallback !== false;
    const cfInp = $("ck-custom-file");
    if (cfInp) cfInp.value = cookiesFile || "";
    const cfClr = $("btn-ck-clear-file");
    if (cfClr) cfClr.hidden = !cookiesFile;

    if (setDesc) {
      const fbTxt = state.settings.cookies_auto_fallback !== false ? " · 已开启失败自动切换其他浏览器" : " · 仅用单一来源";
      if (browserInfo) {
        setDesc.textContent = `首选：${browserInfo.full}（内置已存 ${ec.total || 0} 条）${fbTxt}`;
      } else if (cookiesFile) {
        setDesc.textContent = `首选：自定义 cookies.txt 文件（内置已存 ${ec.total || 0} 条）${fbTxt}`;
      } else {
        setDesc.textContent = `首选：内置统一同步库（已存 ${ec.total || 0} 条）${fbTxt}`;
      }
    }

    if (grid && ec.platforms) {
      grid.innerHTML = ec.platforms
        .map((p) => {
          const statText = p.status_label || (p.count > 0 ? `已同步 ${p.count} 条` : "未同步");
          const isOk = !!p.ready;
          const isWarn = !isOk && p.count > 0;
          const dotCls = isOk ? " synced" : isWarn ? " warn" : "";
          const statCls = isOk ? " ok" : isWarn ? " warn" : "";
          const btnTxt = isOk ? "刷新/切换" : "打开登录";
          return `
            <div class="edge-site-card">
              <div class="edge-site-info">
                <div class="edge-site-name">
                  <span class="edge-dot${dotCls}"></span>
                  <span>${esc(p.label)}</span>
                </div>
                <div class="edge-site-stat${statCls}">${esc(statText)}</div>
              </div>
              <button class="neu-btn xs-btn" data-edge-url="${esc(p.url)}">${btnTxt}</button>
            </div>
          `;
        })
        .join("");
      grid.querySelectorAll("[data-edge-url]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!api()) return;
          const url = btn.dataset.edgeUrl;
          $("edge-alert-box").hidden = true;
          const r = await api().open_edge_sync_window(url, state.lastFailedUrl || "");
          if (r && r.ok) {
            toast("已打开内置窗口：登录或刷新看到视频后，直接关闭窗口即可自动保存！");
          }
        });
      });
    }
  }

  // ------------------------------------------------------------------ environment & tools one-click installer
  function applyToolsPayload(tools) {
    if (!tools) return;
    state.tools = tools;
    state.env.ffmpeg_ok = !!tools.ffmpeg_ok;
    state.env.ffmpeg_path = tools.ffmpeg_path || "";
    state.env.js_runtime_ok = !!tools.js_runtime_ok;
    renderToolsUi();
    setIdleFooter();
  }

  function renderToolsUi() {
    const t = state.tools;
    const fBtn = $("btn-footer-tools");
    const sDesc = $("set-tools-status-desc");
    if (t) {
      if (fBtn) {
        if (!t.ffmpeg_ok) {
          fBtn.textContent = "缺少 FFmpeg · 一键安装";
          fBtn.hidden = false;
        } else if (!t.js_runtime_ok) {
          fBtn.textContent = "缺少 Deno · 一键安装";
          fBtn.hidden = false;
        } else {
          fBtn.hidden = true;
        }
      }
      if (sDesc) {
        const ffTxt = t.ffmpeg_ok ? "FFmpeg 已就绪" : "⚠ 缺少 FFmpeg";
        const jsTxt = t.js_runtime_ok ? `JS 运行时 (${t.js_runtime_label || "已就绪"})` : "⚠ 缺少 Deno/Node.js（影响 YouTube 高清）";
        const uvTxt = t.uv_ok ? "uv 已就绪" : "uv 按需安装";
        sDesc.textContent = `${ffTxt} · ${jsTxt} · ${uvTxt}`;
      }
    }

    const list = $("tools-list");
    if (!list || !t || !t.items) return;
    list.innerHTML = t.items
      .map((it) => {
        const ready = !!it.ready;
        const isReqMissing = !ready && it.level === "required";
        const badgeCls = ready ? "ok" : it.level === "optional" ? "" : "warn";
        const verStr = it.version ? ` v${it.version}` : "";
        const statusTxt = ready ? `${it.source_label}${verStr}` : `未安装 · 约 ${it.size_mb} MB`;
        const levelCls = it.level === "required" ? "warn" : "";
        const acts = [];
        if (ready) {
          acts.push(`<span class="ai-hw-chip ok">✓ 已就绪</span>`);
          if (it.managed) {
            acts.push(`<button type="button" class="text-pill-btn" data-tool-uninst="${esc(it.id)}" ${state.toolsInstall.active ? "disabled" : ""}>卸载便携版</button>`);
          }
        } else {
          const btnCls = it.level === "required" ? "cta-primary-btn xs-cta" : "neu-btn xs-btn";
          acts.push(`<button type="button" class="${btnCls}" data-tool-inst="${esc(it.id)}" ${state.toolsInstall.active ? "disabled" : ""}>一键安装 (~${it.size_mb}MB)</button>`);
          if (it.id === "ffmpeg") {
            acts.push(`<button type="button" class="text-pill-btn" id="btn-tools-pick-ff" ${state.toolsInstall.active ? "disabled" : ""}>手动指定路径</button>`);
          }
        }
        return `
          <div class="tool-card${isReqMissing ? " missing-req" : ""}">
            <div class="tool-info">
              <div class="tool-title-row">
                <span>${esc(it.name)}</span>
                <span class="ai-hw-chip ${levelCls}">${esc(it.level_label)}</span>
                <span class="ai-hw-chip ${badgeCls}">${esc(statusTxt)}</span>
              </div>
              <div class="tool-desc">${esc(it.desc)}</div>
              <div class="tool-feats"><strong>关联功能：</strong>${esc(it.features)}</div>
            </div>
            <div class="tool-acts">${acts.join("")}</div>
          </div>`;
      })
      .join("");

    list.querySelectorAll("[data-tool-inst]").forEach((b) => {
      b.addEventListener("click", () => startToolInstall(b.dataset.toolInst));
    });
    list.querySelectorAll("[data-tool-uninst]").forEach((b) => {
      b.addEventListener("click", async () => {
        if (!api()) return;
        const r = await api().uninstall_tool(b.dataset.toolUninst);
        if (r && r.ok) {
          applyToolsPayload(r.tools);
          toast("已卸载便携版组件");
        }
      });
    });
    const pickFf = $("btn-tools-pick-ff");
    if (pickFf) {
      pickFf.addEventListener("click", async () => {
        if (!api()) return;
        const r = await api().choose_file("ffmpeg");
        if (r && r.ok && r.path) {
          const sr = await api().save_settings({ ffmpeg_location: r.path });
          if (sr && sr.ok) {
            state.settings = sr.settings;
            applyToolsPayload(sr.tools);
            toast("已指定 FFmpeg 路径并生效");
          }
        }
      });
    }

    const instAll = $("btn-tools-install-all");
    const doneBtn = $("btn-tools-done");
    if (instAll && doneBtn && !state.toolsInstall.active) {
      const missingCount = (t.missing_core || []).length;
      instAll.hidden = missingCount === 0;
      doneBtn.hidden = missingCount > 0;
      instAll.textContent = missingCount > 1 ? `一键安装全部缺失组件 (${missingCount})` : "立即一键安装缺失组件";
    }
  }

  function renderToolSteps(stages, activeIdx, allDone) {
    const el = $("tools-steps-list");
    if (!el) return;
    el.innerHTML = (stages || [])
      .map((st, idx) => {
        const cls = allDone || idx < activeIdx ? "done" : idx === activeIdx ? "active" : "";
        const icon = allDone || idx < activeIdx ? "✓" : idx + 1;
        return `<div class="dep-step-item ${cls}"><span class="dep-step-dot">${icon}</span><span>${esc(st)}</span></div>`;
      })
      .join("");
  }

  function openToolsModal({ reason = "", onContinue = null } = {}) {
    state.toolsInstall.pendingContinue = typeof onContinue === "function" ? onContinue : null;
    const rb = $("tools-reason-banner");
    if (rb) {
      rb.textContent = reason || "";
      rb.hidden = !reason;
    }
    const cb = $("tools-dismiss-cb");
    if (cb) cb.checked = !!state.settings.dismissed_tools_prompt;
    const ms = $("tools-mirror-sel");
    if (ms) ms.value = state.settings.ai_mirror || "auto";
    $("btn-tools-continue").hidden = !state.toolsInstall.pendingContinue || state.toolsInstall.active;
    if (!state.toolsInstall.active) {
      $("tools-progress-card").hidden = true;
      $("tools-done-banner").hidden = true;
      $("tools-err-banner").hidden = true;
      $("btn-tools-abort").hidden = true;
    }
    renderToolsUi();
    $("tools-modal").hidden = false;
  }

  function closeToolsModal() {
    if (state.toolsInstall.active) {
      toast("正在安装组件，如需关闭请先点击「取消安装」");
      return;
    }
    $("tools-modal").hidden = true;
  }

  async function startToolInstall(toolId) {
    if (!api() || state.toolsInstall.active) return;
    const mirror = $("tools-mirror-sel") ? $("tools-mirror-sel").value : "auto";
    state.toolsInstall.active = true;
    $("tools-progress-card").hidden = false;
    $("tools-done-banner").hidden = true;
    $("tools-err-banner").hidden = true;
    $("tools-prog-fill").style.width = "3%";
    $("tools-prog-pct").textContent = "3%";
    $("tools-prog-msg").textContent = "正在启动一键下载安装...";
    $("tools-prog-stats").textContent = "";
    $("btn-tools-install-all").hidden = true;
    $("btn-tools-done").hidden = true;
    $("btn-tools-continue").hidden = true;
    $("btn-tools-refresh").disabled = true;
    $("btn-tools-abort").hidden = false;
    $("btn-tools-abort").disabled = false;
    renderToolsUi();

    const r = await api().start_tool_install(toolId, mirror);
    if (!r || !r.ok) {
      state.toolsInstall.active = false;
      $("btn-tools-abort").hidden = true;
      $("btn-tools-refresh").disabled = false;
      $("tools-err-banner").textContent = (r && r.error) || "启动安装失败";
      $("tools-err-banner").hidden = false;
      renderToolsUi();
      return;
    }
    state.toolsInstall.jobId = r.job_id || "";
  }

  function openEdgeSyncModal(alertMsg = "") {
    const box = $("edge-alert-box");
    if (alertMsg) {
      box.textContent = alertMsg;
      box.hidden = false;
    } else {
      box.hidden = true;
    }
    renderEdgeCookies();
    $("edge-modal").hidden = false;
  }

  // ------------------------------------------------------------------ pHash & Mirror tool modal
  function switchPhashTab(tab) {
    document.querySelectorAll(".phash-tab").forEach((b) => b.classList.toggle("active", b.dataset.ptab === tab));
    document.querySelectorAll(".ptab-pane").forEach((p) => p.classList.toggle("active", p.id === `ptab-${tab}`));
  }

  function openPhashModal(tab = "transform") {
    const s = state.settings;
    $("ph-opt-mirror").checked = !!s.video_mirror;
    $("ph-opt-shift").checked = true;
    $("ph-opt-strength").value = s.phash_strength || "standard";
    $("ph-opt-vth").value = s.phash_video_threshold ?? 20;
    $("ph-opt-ath").value = s.phash_audio_threshold ?? 35;
    switchPhashTab(tab);
    $("phash-modal").hidden = false;
  }

  function shortHex(h, maxLen = 18) {
    if (!h) return "—";
    return h.length > maxLen ? `${h.slice(0, maxLen)}…` : h;
  }

  function renderPhashComparison(cmp, metricsEl, diffEl, verdictEl, meta = {}) {
    if (!cmp) {
      metricsEl.innerHTML = "";
      diffEl.innerHTML = "";
      verdictEl.innerHTML = `<span class="phash-badge ok">处理完成</span><span>${esc(meta.fallbackText || "文件已生成")}</span>`;
      return;
    }
    const passed = !!cmp.passed;
    const lvlMap = { 1: "轻度 1 级", 2: "标准 2 级", 3: "强力 3 级" };
    const lvlNote = meta.usedLevel ? `（${lvlMap[meta.usedLevel] || `第 ${meta.usedLevel} 级`}）` : "";
    if (meta.isCompare) {
      verdictEl.innerHTML = passed
        ? `<span class="phash-badge ok">已脱离相似阈值</span><span>两文件感知哈希差异显著，判定为不同指纹</span>`
        : `<span class="phash-badge warn">处于相似阈值内</span><span>两文件感知哈希较接近，可能被判定为相似内容</span>`;
    } else {
      verdictEl.innerHTML = passed
        ? `<span class="phash-badge ok">已脱离相似阈值</span><span>校验通过${esc(lvlNote)} · 已生成新文件</span>`
        : `<span class="phash-badge warn">未达设定阈值</span><span>已生成文件${esc(lvlNote)}，可调高强度或勾选镜像重试</span>`;
    }

    const boxes = [];
    if (cmp.video_hamming !== null && cmp.video_hamming !== undefined) {
      const dist = Number(cmp.video_hamming);
      const th = Number(cmp.video_threshold || 20);
      const pct = Math.min(100, Math.round((dist / 64) * 100));
      const thPct = Math.min(98, Math.round((th / 64) * 100));
      const cls = cmp.video_passed ? "ok" : "warn";
      boxes.push(`
        <div class="phash-metric-box">
          <div class="phash-metric-top">
            <span class="phash-metric-label">图像 / 视频 DCT 汉明距离</span>
            <span class="phash-metric-val ${cls}">${dist} / 64</span>
          </div>
          <div class="phash-bar-track">
            <div class="phash-bar-fill ${cls}" style="width:${pct}%"></div>
            <div class="phash-bar-mark" style="left:${thPct}%" title="阈值 ${th}/64"></div>
          </div>
          <div class="phash-metric-sub">目标阈值 ≥ ${th}/64 · ${cmp.video_passed ? "已超出相似阈值" : "仍在相似区间内"}</div>
        </div>
      `);
    }
    if (cmp.audio_ber !== null && cmp.audio_ber !== undefined) {
      const ber = Number(cmp.audio_ber);
      const berPct = Math.round(ber * 1000) / 10;
      const thPct = Math.round(Number(cmp.audio_threshold || 0.35) * 100);
      const barPct = Math.min(100, Math.round((ber / 0.6) * 100));
      const markPct = Math.min(98, Math.round((Number(cmp.audio_threshold || 0.35) / 0.6) * 100));
      const cls = cmp.audio_passed ? "ok" : "warn";
      boxes.push(`
        <div class="phash-metric-box">
          <div class="phash-metric-top">
            <span class="phash-metric-label">音频 Bark 频带误码率 (BER)</span>
            <span class="phash-metric-val ${cls}">${berPct}% (${ber.toFixed(3)})</span>
          </div>
          <div class="phash-bar-track">
            <div class="phash-bar-fill ${cls}" style="width:${barPct}%"></div>
            <div class="phash-bar-mark" style="left:${markPct}%" title="阈值 ${thPct}%"></div>
          </div>
          <div class="phash-metric-sub">目标阈值 ≥ ${thPct}% · ${cmp.audio_passed ? "已超出相似阈值" : "仍在相似区间内"}</div>
        </div>
      `);
    }
    metricsEl.style.gridTemplateColumns = boxes.length === 1 ? "1fr" : "1fr 1fr";
    metricsEl.innerHTML = boxes.join("");

    const rows = [];
    if (cmp.orig_video_hex || cmp.new_video_hex) {
      rows.push(`<div class="phash-diff-row"><span class="phash-diff-key">DCT 视觉 pHash</span><span class="phash-diff-val">${esc(cmp.orig_video_hex || "—")}  →  ${esc(cmp.new_video_hex || "—")}</span></div>`);
    }
    if (cmp.orig_audio_hex || cmp.new_audio_hex) {
      rows.push(`<div class="phash-diff-row"><span class="phash-diff-key">Bark 音频 pHash</span><span class="phash-diff-val">${esc(cmp.orig_audio_hex || "—")}  →  ${esc(cmp.new_audio_hex || "—")}</span></div>`);
    }
    if (cmp.orig_sha256 || cmp.new_sha256) {
      rows.push(`<div class="phash-diff-row"><span class="phash-diff-key">文件 SHA-256</span><span class="phash-diff-val">${esc(shortHex(cmp.orig_sha256, 16))}  →  ${esc(shortHex(cmp.new_sha256, 16))}</span></div>`);
    }
    diffEl.innerHTML = rows.join("");
  }

  // ------------------------------------------------------------------ backend events
  window.__onAppEvent = (name, payload) => {
    if (name === "model_deploy_progress" && payload) {
      const pct = Math.max(0, Math.min(100, Number(payload.percent || 0)));
      $("dep-prog-fill").style.width = `${pct}%`;
      $("dep-prog-pct").textContent = `${pct}%`;
      $("dep-prog-msg").textContent = payload.message || "部署中...";
      if (payload.stages) renderDeploySteps(payload.stages, Number(payload.stage_index || 0), pct >= 100);
      if (payload.total_mb > 0) {
        const spd = payload.speed_mbps > 0 ? ` · ${payload.speed_mbps} MB/s` : "";
        $("dep-prog-stats").textContent = `${payload.downloaded_mb} / ${payload.total_mb} MB${spd}`;
      }
      if (payload.detail_log) {
        const lb = $("dep-log-box");
        const lines = (lb.textContent + payload.detail_log + "\n").split("\n").slice(-60);
        lb.textContent = lines.join("\n");
        lb.scrollTop = lb.scrollHeight;
      }
      return;
    }
    if (name === "model_deploy_done" && payload) {
      state.deploy.active = false;
      if (payload.settings) state.settings = payload.settings;
      applyAiPayload(payload);
      $("btn-dep-abort").hidden = true;
      if (payload.ok) {
        state.deploy.doneOk = true;
        $("dep-prog-fill").style.width = "100%";
        $("dep-prog-pct").textContent = "100%";
        $("dep-prog-msg").textContent = "部署完成，现已可直接使用！";
        $("dep-prog-stats").textContent = "校验通过";
        const steps = document.querySelectorAll("#dep-steps-list .dep-step-item");
        steps.forEach((s) => { s.classList.remove("active"); s.classList.add("done"); const d = s.querySelector(".dep-step-dot"); if (d) d.textContent = "✓"; });
        $("dep-done-banner").textContent = "部署完成！已自动选中该模型，无需任何其他操作即可直接使用。";
        $("dep-done-banner").hidden = false;
        $("btn-dep-done").hidden = false;
        $("btn-dep-cancel").hidden = true;
        if (typeof state.deploy.onSuccess === "function") state.deploy.onSuccess(payload);
        toast("模型一键部署完成，已可直接使用！");
      } else {
        $("dep-err-banner").textContent = payload.cancelled ? "已取消部署（已下载的部分文件已保留支持下次断点续传）" : (payload.error || "部署失败");
        $("dep-err-banner").hidden = false;
        $("btn-dep-cancel").hidden = false;
        $("btn-dep-start").hidden = false;
        $("btn-dep-start").textContent = "重试部署";
        $("dep-mirror-row").hidden = false;
      }
      return;
    }
    if (window.TikTokDownAvatar && window.TikTokDownAvatar.handleEvent(name, payload)) {
      return;
    }
    if (window.TikTokDownStudio && window.TikTokDownStudio.handleEvent(name, payload)) {
      return;
    }
    if (name === "tool_install_progress" && payload) {
      const pct = Math.max(0, Math.min(100, Number(payload.percent || 0)));
      $("tools-prog-fill").style.width = `${pct}%`;
      $("tools-prog-pct").textContent = `${pct}%`;
      $("tools-prog-msg").textContent = payload.message || "安装中...";
      if (payload.stages) renderToolSteps(payload.stages, Number(payload.stage_index || 0), pct >= 100);
      if (payload.total_mb > 0) {
        const spd = payload.speed_mbps > 0 ? ` · ${payload.speed_mbps} MB/s` : "";
        $("tools-prog-stats").textContent = `${payload.downloaded_mb} / ${payload.total_mb} MB${spd}`;
      }
      setFooterStatus({ text: payload.message || "正在安装运行组件...", percent: pct, busy: true });
      return;
    }
    if (name === "tool_install_done" && payload) {
      state.toolsInstall.active = false;
      $("btn-tools-abort").hidden = true;
      $("btn-tools-refresh").disabled = false;
      if (payload.settings) state.settings = payload.settings;
      if (payload.tools) applyToolsPayload(payload.tools);
      if (payload.ok) {
        $("tools-prog-fill").style.width = "100%";
        $("tools-prog-pct").textContent = "100%";
        $("tools-prog-msg").textContent = "安装完成，无需重启立即生效！";
        $("tools-done-banner").textContent = "运行组件已安装并校验通过，现在可以正常使用全部功能！";
        $("tools-done-banner").hidden = false;
        $("tools-reason-banner").hidden = true;
        toast("运行组件一键安装完成，已立即生效！");
        if (state.env.ffmpeg_ok && typeof state.toolsInstall.pendingContinue === "function") {
          const cont = state.toolsInstall.pendingContinue;
          state.toolsInstall.pendingContinue = null;
          $("btn-tools-continue").hidden = true;
          setTimeout(() => {
            $("tools-modal").hidden = true;
            cont();
          }, 600);
        }
      } else {
        $("tools-err-banner").textContent = payload.cancelled ? "已取消安装" : (payload.error || "安装失败");
        $("tools-err-banner").hidden = false;
        $("btn-tools-continue").hidden = !state.toolsInstall.pendingContinue;
      }
      renderToolsUi();
      return;
    }
    if (name === "parse_progress") {
      if (!state.parsing) return;
      setFooterStatus({ text: payload.message || "正在解析...", percent: payload.percent, busy: true });
    } else if (name === "parse_done") {
      state.parsing = false;
      state.lastFailedUrl = "";
      state.lastFailedLoginUrl = "";
      state.parsedCookieSource = payload.cookies_source_used || "";
      $("btn-parse").disabled = false;
      $("btn-parse-text").textContent = "解析视频信息";
      if (payload.cookies_fallback_used && payload.cookies_source_label) {
        toast(`已自动切换为 ${payload.cookies_source_label} 解析成功！`);
      }
      setFooterStatus({ text: "解析完成，请选择格式下载", percent: 100 });
      setTimeout(() => {
        if (!state.parsing) setIdleFooter();
      }, 1500);
      renderParsedResult(payload);
    } else if (name === "parse_error") {
      state.parsing = false;
      state.lastFailedUrl = payload.url || "";
      state.lastFailedLoginUrl = payload.site_login_url || payload.url || "";
      $("btn-parse").disabled = false;
      $("btn-parse-text").textContent = "解析视频信息";
      state.parsed = null;
      showPreviewSection("error");
      const syncBtn = $("btn-err-sync-edge");
      const openCkBtn = $("btn-err-open-cookies");
      const toolBtn = $("btn-err-install-tools");
      const showCk = !!payload.needs_cookies;
      if (syncBtn) {
        syncBtn.hidden = !showCk;
        const lbl = payload.site_label || "目标网站";
        syncBtn.textContent = `去登录 / 同步 ${lbl}`;
      }
      if (openCkBtn) openCkBtn.hidden = !showCk;
      if (toolBtn) {
        toolBtn.hidden = !(payload.needs_ffmpeg || payload.needs_js_runtime);
        toolBtn.textContent = payload.needs_ffmpeg ? "一键安装 FFmpeg" : "一键安装 Deno";
      }
      $("preview-err-hint").textContent = payload.hint || "请检查链接是否可访问，或点击上方「Cookies」登录同步 / 检查代理设置。";
      $("preview-err-raw").textContent = payload.error || "";
      setIdleFooter();
    } else if (name === "edge_cookies_updated") {
      state.edgeCookies = payload;
      renderEdgeCookies();
    } else if (name === "edge_sync_closed") {
      if (payload && payload.summary) {
        state.edgeCookies = payload.summary;
        renderEdgeCookies();
      }
      if (payload && payload.auto_retry_url) {
        toast("Cookies 已自动保存，正在优先使用新登录态重新解析...");
        $("edge-modal").hidden = true;
        if (!$("url-input").value.trim()) {
          $("url-input").value = payload.auto_retry_url;
          onUrlInputChange();
        }
        doParse("builtin");
      } else if (payload && payload.summary && payload.summary.total > 0) {
        toast(`已自动同步保存 ${payload.summary.total} 条 Cookies`);
      }
    } else if (name === "ytdlp_update_status") {
      state.updateInfo = payload;
      updateFooterUpdatePill();
      renderUpdaterSettings();
    } else if (name === "ytdlp_update_progress") {
      setFooterStatus({ text: payload.message || "正在更新 yt-dlp...", percent: payload.percent, busy: true });
    } else if (name === "ytdlp_update_done") {
      if (payload && payload.ok && payload.updated) {
        state.updateReady = true;
        state.updateInfo = Object.assign({}, state.updateInfo || {}, payload);
        updateFooterUpdatePill();
        renderUpdaterSettings();
        toast(payload.message || "yt-dlp 已更新至最新版，重启后生效");
      } else if (payload && payload.ok) {
        toast(payload.message || "yt-dlp 已是最新版本");
      } else if (payload && payload.error) {
        toast(payload.error);
      }
      setIdleFooter();
    } else if (name === "sub_translate_progress") {
      setFooterStatus({ text: payload.message || "正在翻译字幕...", percent: payload.percent, busy: true });
    } else if (name === "sub_translate_done") {
      setIdleFooter();
      if (payload && payload.ok) {
        toast(
          payload.is_video
            ? `视频字幕已生成并嵌入画面（共 ${payload.cue_count} 条）`
            : `字幕翻译完成（共 ${payload.cue_count} 条），已保存 .srt`
        );
        if (api() && payload.output_path) {
          api().reveal_file(payload.output_path, "");
        }
      } else if (payload && payload.error) {
        toast(payload.error);
      }
    } else if (name === "phash_progress") {
      const msg = (payload && payload.message) || "FFmpeg 正在处理中...";
      const el = $("ph-progress-msg");
      if (el) el.textContent = msg;
      setFooterStatus({ text: msg, busy: true });
    } else if (name === "phash_done") {
      state.phash.running = false;
      const runBtn = $("btn-phash-run");
      if (runBtn) {
        runBtn.disabled = !state.phash.src;
        runBtn.textContent = "开始处理并校验";
      }
      setIdleFooter();
      if (payload && payload.ok) {
        state.phash.outputPath = payload.output_path || "";
        const msgEl = $("ph-progress-msg");
        if (msgEl) msgEl.textContent = `处理完成：${payload.output_path}`;
        $("ph-result-card").hidden = false;
        renderPhashComparison(
          payload.comparison,
          $("ph-res-metrics"),
          $("ph-res-diff"),
          $("ph-res-verdict"),
          { usedLevel: payload.used_level, fallbackText: "FFmpeg 镜像处理已完成" }
        );
        toast(payload.comparison && payload.comparison.passed ? "pHash 校验通过：已脱离相似阈值" : "FFmpeg 媒体处理完成");
      } else {
        const err = (payload && payload.error) || "处理失败";
        const msgEl = $("ph-progress-msg");
        if (msgEl) msgEl.textContent = `处理失败：${err}`;
        toast(err);
      }
    } else if (name === "queue_update") {
      state.tasks = payload.tasks || [];
      renderQueue();
    } else if (name === "task_update") {
      const idx = state.tasks.findIndex((x) => x.id === payload.id);
      if (idx >= 0) state.tasks[idx] = payload;
      else state.tasks.unshift(payload);
      renderQueue();
      if (payload.state === "finished" && api()) {
        api().get_disk_info().then(updateDiskUi);
      }
    } else if (name === "history_added") {
      state.history.unshift(payload);
      updateNavCounts();
      if (state.activeQueueTab === "history") renderHistory();
    } else if (name === "log") {
      appendLog(payload);
    }
  };

  // ------------------------------------------------------------------ bootstrap
  function wireDom() {
    document.querySelectorAll(".nav-pill").forEach((b) => {
      b.addEventListener("click", () => switchTab(b.dataset.tab));
    });
    document.querySelectorAll(".queue-tab-btn").forEach((b) => {
      b.addEventListener("click", () => switchQueueTab(b.dataset.qtab));
    });

    const urlInput = $("url-input");
    urlInput.addEventListener("input", onUrlInputChange);
    urlInput.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        if (state.parsed && !state.parsing) doDownload();
        else doParse();
      }
    });

    $("btn-clear-input").addEventListener("click", () => {
      urlInput.value = "";
      state.parsed = null;
      showPreviewSection("idle");
      resetToDefaultFormats();
      onUrlInputChange();
    });

    $("btn-paste").addEventListener("click", doPaste);
    $("btn-parse").addEventListener("click", () => doParse());
    $("btn-download").addEventListener("click", () => doDownload());
    $("btn-raw-formats").addEventListener("click", openRawFormatsModal);
    $("btn-err-settings").addEventListener("click", () => openSettings("network"));
    $("btn-err-open-cookies").addEventListener("click", () => openEdgeSyncModal());
    $("btn-err-install-tools").addEventListener("click", () => openToolsModal({ reason: "检测到缺少运行组件，一键安装后无需重启即可重新解析。" }));
    $("btn-err-sync-edge").addEventListener("click", async () => {
      if (!api()) return;
      const loginUrl = state.lastFailedLoginUrl || state.lastFailedUrl || extractUrls($("url-input").value)[0] || "https://www.douyin.com/";
      const retryUrl = state.lastFailedUrl || extractUrls($("url-input").value)[0] || loginUrl;
      const r = await api().open_edge_sync_window(loginUrl, retryUrl);
      if (r && r.ok) {
        toast("请在弹出的窗口登录或刷新看到视频，直接关闭窗口即自动保存并重试！");
      }
    });

    // Tools One-Click Installer Modal
    $("btn-footer-tools").addEventListener("click", () => openToolsModal());
    $("btn-settings-open-tools").addEventListener("click", () => {
      $("settings-modal").hidden = true;
      openToolsModal();
    });
    $("btn-ai-open-tools").addEventListener("click", () => {
      $("settings-modal").hidden = true;
      openToolsModal();
    });
    $("btn-close-tools").addEventListener("click", closeToolsModal);
    $("btn-tools-done").addEventListener("click", closeToolsModal);
    $("btn-tools-continue").addEventListener("click", () => {
      const fn = state.toolsInstall.pendingContinue;
      state.toolsInstall.pendingContinue = null;
      $("tools-modal").hidden = true;
      if (typeof fn === "function") fn();
    });
    $("btn-tools-install-all").addEventListener("click", () => startToolInstall("all_missing"));
    $("btn-tools-abort").addEventListener("click", async () => {
      if (!api() || !state.toolsInstall.jobId) return;
      $("btn-tools-abort").disabled = true;
      await api().cancel_tool_install(state.toolsInstall.jobId);
    });
    $("btn-tools-refresh").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().get_tools_status();
      if (r && r.ok) {
        applyToolsPayload(r.tools);
        toast("已重新检测本机运行环境");
      }
    });
    $("tools-dismiss-cb").addEventListener("change", async (e) => {
      if (!api()) return;
      const r = await api().save_settings({ dismissed_tools_prompt: e.target.checked });
      if (r && r.ok) state.settings = r.settings;
    });

    // Unified Cookies Center
    $("btn-open-edge-sync").addEventListener("click", () => openEdgeSyncModal());
    $("btn-settings-edge-center").addEventListener("click", () => {
      $("settings-modal").hidden = true;
      openEdgeSyncModal();
    });
    $("btn-close-edge").addEventListener("click", () => ($("edge-modal").hidden = true));
    $("btn-done-edge").addEventListener("click", () => ($("edge-modal").hidden = true));
    $("ck-primary-source").addEventListener("change", async (e) => {
      if (!api()) return;
      const val = e.target.value || "";
      const r = await api().save_settings({ cookies_browser: val, cookies_file: val ? "" : state.settings.cookies_file });
      if (r && r.ok) {
        state.settings = r.settings;
        renderEdgeCookies();
        const bInfo = COOKIE_BROWSER_LABELS[val];
        toast(val ? `首选 Cookies 已切换为 ${bInfo ? bInfo.full : val}` : "首选 Cookies 已切换为内置统一同步库");
      }
    });
    $("ck-auto-fallback").addEventListener("change", async (e) => {
      if (!api()) return;
      const r = await api().save_settings({ cookies_auto_fallback: e.target.checked });
      if (r && r.ok) {
        state.settings = r.settings;
        renderEdgeCookies();
        toast(e.target.checked ? "已开启：解析/下载受限时自动切换其他浏览器 Cookies" : "已关闭自动切换（仅使用单一来源）");
      }
    });
    $("btn-ck-pick-file").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().choose_file("cookies");
      if (r && r.ok && r.path) {
        const sr = await api().save_settings({ cookies_file: r.path, cookies_browser: "" });
        if (sr && sr.ok) {
          state.settings = sr.settings;
          renderEdgeCookies();
          toast("已启用自定义 cookies.txt 文件");
        }
      }
    });
    $("btn-ck-clear-file").addEventListener("click", async () => {
      if (!api()) return;
      const sr = await api().save_settings({ cookies_file: "" });
      if (sr && sr.ok) {
        state.settings = sr.settings;
        renderEdgeCookies();
        toast("已清除自定义 cookies.txt 文件");
      }
    });
    $("btn-ck-open-custom").addEventListener("click", async () => {
      if (!api()) return;
      let u = ($("ck-custom-url").value || "").trim();
      if (!u) {
        toast("请先输入或粘贴目标网站地址");
        return;
      }
      if (!/^https?:\/\//i.test(u)) u = "https://" + u;
      $("edge-alert-box").hidden = true;
      const r = await api().open_edge_sync_window(u, state.lastFailedUrl || "");
      if (r && r.ok) {
        toast("已打开内置窗口：登录后直接关闭即可自动保存！");
      }
    });
    $("btn-revert-builtin-cookies").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().save_settings({ cookies_browser: "", cookies_file: "", auto_sync_edge_cookies: true });
      if (r && r.ok) {
        state.settings = r.settings;
        renderEdgeCookies();
        toast("已切回内置统一同步库");
      }
    });
    $("edge-modal-auto-toggle").addEventListener("change", async (e) => {
      if (!api()) return;
      const r = await api().save_settings({ auto_sync_edge_cookies: e.target.checked });
      if (r && r.ok) {
        state.settings = r.settings;
        renderEdgeCookies();
        toast(e.target.checked ? "已启用内置 Cookies 同步库" : "已暂停使用内置 Cookies 同步库");
      }
    });
    $("btn-sync-system-edge").addEventListener("click", async () => {
      if (!api()) return;
      const br = ($("ck-import-browser") && $("ck-import-browser").value) || "edge";
      const bLabel = (COOKIE_BROWSER_LABELS[br] && COOKIE_BROWSER_LABELS[br].full) || br;
      const btn = $("btn-sync-system-edge");
      btn.disabled = true;
      btn.textContent = `正在读取 ${bLabel}...`;
      try {
        const r = await api().sync_edge_cookies(`browser:${br}`);
        if (r && r.ok) {
          state.edgeCookies = r;
          $("edge-alert-box").hidden = true;
          renderEdgeCookies();
          toast(`已从 ${bLabel} 读取并合并（内置库现共 ${r.total} 条）`);
        } else {
          if (r && r.summary) state.edgeCookies = r.summary;
          renderEdgeCookies();
          const box = $("edge-alert-box");
          box.textContent = (r && r.error) || `无法直接读取 ${bLabel}，请点击上方平台使用「内置窗口登录」。`;
          box.hidden = false;
        }
      } finally {
        btn.disabled = false;
        btn.textContent = "读取并合并";
      }
    });
    $("btn-import-edge-file").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().import_edge_cookies_file();
      if (r && r.ok) {
        state.edgeCookies = r;
        $("edge-alert-box").hidden = true;
        renderEdgeCookies();
        toast(`已合并导入 Cookies（当前共 ${r.total} 条）`);
      } else if (r && !r.cancelled) {
        const box = $("edge-alert-box");
        box.textContent = r.error || "导入失败";
        box.hidden = false;
      }
    });
    $("btn-refresh-edge-now").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().sync_edge_cookies("webview");
      if (r) {
        state.edgeCookies = r;
        renderEdgeCookies();
        toast(`刷新完成，当前已保存 ${r.total || 0} 条 Edge Cookies`);
      }
    });
    $("btn-clear-edge-cookies").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().clear_edge_cookies();
      if (r && r.summary) {
        state.edgeCookies = r.summary;
        renderEdgeCookies();
        toast("已清空保存的 Edge Cookies");
      }
    });

    $("btn-preview-fav").addEventListener("click", async () => {
      if (!state.parsed || !api()) return;
      const r = await api().toggle_favorite({
        url: state.parsed.url,
        title: state.parsed.title,
        uploader: state.parsed.uploader || "",
        extractor: state.parsed.extractor || "",
        duration_str: state.parsed.duration_str || "",
        thumb_path: state.parsed.thumb_path || "",
      });
      if (r.ok) {
        state.favorites = r.favorites || [];
        updateNavCounts();
        updatePreviewFavButton();
        if (state.activeQueueTab === "favorites") renderFavorites();
        toast(r.favorited ? "已添加到收藏夹" : "已取消收藏");
      }
    });

    $("btn-pl-all").addEventListener("click", () => {
      document.querySelectorAll("#playlist-list input[type='checkbox']").forEach((c) => (c.checked = true));
      updateCtaLabel();
    });
    $("btn-pl-none").addEventListener("click", () => {
      document.querySelectorAll("#playlist-list input[type='checkbox']").forEach((c) => (c.checked = false));
      updateCtaLabel();
    });

    $("btn-clear-done").addEventListener("click", async () => {
      if (!api()) return;
      await api().clear_finished_tasks();
      toast("已清理非活动任务");
    });

    $("history-search").addEventListener("input", renderHistory);
    $("fav-search").addEventListener("input", renderFavorites);
    $("btn-clear-history").addEventListener("click", async () => {
      if (!api() || !state.history.length) return;
      const r = await api().clear_history();
      state.history = r.history || [];
      renderHistory();
      toast("下载历史已清空");
    });

    $("btn-open-outdir").addEventListener("click", () => api() && api().open_folder(state.settings.output_dir));
    $("btn-choose-outdir").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().choose_output_dir();
      if (r.ok) {
        state.settings = r.settings;
        updateDiskUi(r.disk);
        toast("已切换保存目录");
      }
    });

    // Quick Video Output Format Selector (next to "视频格式" column heading)
    const quickFmtSel = $("quick-video-container");
    if (quickFmtSel) {
      quickFmtSel.addEventListener("change", async (e) => {
        const val = e.target.value || "mp4";
        state.settings.container = val;
        syncVideoContainerSelects(val);
        if (api()) {
          const r = await api().save_settings({ container: val });
          if (r && r.ok) {
            state.settings = r.settings;
            state.defaultFormats = r.default_formats;
          }
        }
        if (!state.parsed) resetToDefaultFormats();
        else refreshVideoCardsContainerBadge(val);
        // If user had an audio format selected while actively picking a video container, switch back to first video format
        if (state.selectedFormat && state.selectedFormat.kind === "audio" && state.formats.video && state.formats.video.length) {
          state.selectedFormat = state.formats.video[0];
          renderFormats();
        }
        const preset = getVideoFormatPreset(val);
        toast(`视频输出格式已切换为 ${preset.short || preset.badge}`);
      });
    }

    // Quick Subtitle & Translation Strip
    async function saveQuickSubs(patch) {
      if (!api()) return;
      const r = await api().save_settings(patch);
      if (r && r.ok) {
        state.settings = r.settings;
        syncQuickSubBar();
      }
    }
    $("quick-write-subs").addEventListener("change", (e) => {
      const checked = e.target.checked;
      saveQuickSubs({ write_subs: checked, translate_subs: checked ? state.settings.translate_subs : false });
    });
    $("quick-translate-subs").addEventListener("change", (e) => {
      const checked = e.target.checked;
      saveQuickSubs({ translate_subs: checked, write_subs: checked ? true : state.settings.write_subs });
      if (checked) toast(`已开启字幕翻译（目标：${$("quick-translate-lang").selectedOptions[0]?.text || ""}）`);
    });
    $("quick-translate-lang").addEventListener("change", (e) => {
      saveQuickSubs({ translate_target_lang: e.target.value });
    });
    $("quick-translate-mode").addEventListener("change", (e) => {
      saveQuickSubs({ translate_mode: e.target.value });
    });
    $("quick-embed-mode").addEventListener("change", (e) => {
      saveQuickSubs({ sub_embed_mode: e.target.value, embed_subs: e.target.value !== "none" });
    });

    // Quick FFmpeg Mirror & aetilius/pHash Strip
    $("quick-mirror").addEventListener("change", (e) => {
      const checked = e.target.checked;
      saveQuickSubs({ video_mirror: checked });
      toast(checked ? "已开启下载镜像翻转" : "已关闭镜像");
    });
    $("quick-phash").addEventListener("change", (e) => {
      const checked = e.target.checked;
      saveQuickSubs({ phash_shift: checked });
      toast(checked ? "已开启下载后改哈希与 pHash 闭环校验" : "已关闭改哈希");
    });
    $("quick-phash-strength").addEventListener("change", (e) => {
      saveQuickSubs({ phash_strength: e.target.value });
    });
    $("btn-open-phash-tool").addEventListener("click", () => window.__ensureFfmpegReady("「pHash 工具 / 校验」需要 FFmpeg 音视频引擎来执行镜像翻转与感知哈希改写。", () => openPhashModal("transform")));
    $("btn-settings-open-phash").addEventListener("click", () => {
      $("settings-modal").hidden = true;
      window.__ensureFfmpegReady("「pHash 工具 / 校验」需要 FFmpeg 音视频引擎。", () => openPhashModal("transform"));
    });

    // pHash Modal Controls
    document.querySelectorAll(".phash-tab").forEach((b) => {
      b.addEventListener("click", () => switchPhashTab(b.dataset.ptab));
    });
    $("btn-close-phash").addEventListener("click", () => ($("phash-modal").hidden = true));
    $("btn-done-phash").addEventListener("click", () => ($("phash-modal").hidden = true));

    const kindLabels = { video: "视频", image: "图像", audio: "音频" };
    $("btn-phash-pick").addEventListener("click", async () => {
      if (!api() || state.phash.running) return;
      const btn = $("btn-phash-pick");
      btn.disabled = true;
      btn.textContent = "计算哈希中...";
      try {
        const r = await api().pick_media_for_phash();
        if (r && r.ok) {
          state.phash.src = r;
          state.phash.outputPath = "";
          const kindEl = $("ph-file-kind");
          kindEl.textContent = kindLabels[r.kind] || r.kind.toUpperCase();
          kindEl.hidden = false;
          $("ph-file-name").textContent = r.name;
          $("ph-file-name").title = r.path;
          const parts = [];
          if (r.width && r.height) parts.push(`${r.width}×${r.height}`);
          if (r.duration) parts.push(`时长 ${r.duration}s`);
          parts.push(r.path);
          $("ph-file-meta").textContent = parts.join(" · ");
          $("ph-orig-fp").hidden = false;
          $("ph-orig-vhex").textContent = r.video_hex || "无视频/图像轨";
          $("ph-orig-vhex").title = r.video_hex || "";
          $("ph-orig-ahex").textContent = r.audio_hex || "无音频轨";
          $("ph-orig-ahex").title = r.audio_hex || "";
          $("ph-orig-sha").textContent = shortHex(r.sha256, 20);
          $("ph-orig-sha").title = r.sha256 || "";
          $("btn-phash-run").disabled = false;
          $("ph-result-card").hidden = true;
          $("ph-progress-msg").textContent = "已提取原始 aetilius/pHash 指纹，可开始处理";
        } else if (r && !r.cancelled && r.error) {
          toast(r.error);
        }
      } finally {
        btn.disabled = false;
        btn.textContent = "选择媒体文件";
      }
    });

    $("btn-phash-run").addEventListener("click", async () => {
      if (!api() || !state.phash.src || state.phash.running) return;
      const mirror = $("ph-opt-mirror").checked;
      const shift = $("ph-opt-shift").checked;
      if (!mirror && !shift) {
        toast("请至少勾选「镜像翻转」或「改变感知哈希」之一");
        return;
      }
      state.phash.running = true;
      const btn = $("btn-phash-run");
      btn.disabled = true;
      btn.textContent = "处理中...";
      $("ph-result-card").hidden = true;
      const r = await api().run_local_phash_transform({
        path: state.phash.src.path,
        mirror,
        phash_shift: shift,
        strength: $("ph-opt-strength").value,
        video_threshold: Number($("ph-opt-vth").value) || 20,
        audio_threshold: Number($("ph-opt-ath").value) || 35,
      });
      if (!r || !r.ok) {
        state.phash.running = false;
        btn.disabled = false;
        btn.textContent = "开始处理并校验";
        toast((r && r.error) || "启动处理失败");
      }
    });

    $("btn-ph-open-file").addEventListener("click", async () => {
      if (!api() || !state.phash.outputPath) return;
      const r = await api().open_file(state.phash.outputPath);
      if (r && !r.ok) toast(r.error || "无法打开文件");
    });
    $("btn-ph-reveal-file").addEventListener("click", async () => {
      if (!api() || !state.phash.outputPath) return;
      await api().reveal_file(state.phash.outputPath, "");
    });

    async function pickCompareSlot(slot) {
      if (!api()) return;
      const btnId = slot === "a" ? "btn-cmp-pick-a" : "btn-cmp-pick-b";
      const btn = $(btnId);
      const oldTxt = btn.textContent;
      btn.disabled = true;
      btn.textContent = "计算中...";
      try {
        const r = await api().pick_media_for_phash();
        if (r && r.ok) {
          if (slot === "a") state.phash.cmpA = r;
          else state.phash.cmpB = r;
          $(slot === "a" ? "cmp-name-a" : "cmp-name-b").textContent = `${r.name} (${kindLabels[r.kind] || r.kind})`;
          const lines = [];
          if (r.video_hex) lines.push(`DCT: ${r.video_hex}`);
          if (r.audio_hex) lines.push(`Bark: ${r.audio_hex}`);
          $(slot === "a" ? "cmp-hash-a" : "cmp-hash-b").innerHTML = lines.map((l) => `<div>${esc(l)}</div>`).join("");
          $("btn-phash-compare").disabled = !(state.phash.cmpA && state.phash.cmpB);
          $("ph-cmp-result").hidden = true;
        } else if (r && !r.cancelled && r.error) {
          toast(r.error);
        }
      } finally {
        btn.disabled = false;
        btn.textContent = oldTxt;
      }
    }
    $("btn-cmp-pick-a").addEventListener("click", () => pickCompareSlot("a"));
    $("btn-cmp-pick-b").addEventListener("click", () => pickCompareSlot("b"));
    $("btn-phash-compare").addEventListener("click", async () => {
      if (!api() || !state.phash.cmpA || !state.phash.cmpB) return;
      const btn = $("btn-phash-compare");
      btn.disabled = true;
      btn.textContent = "比对中...";
      try {
        const r = await api().compare_local_phash_files(
          state.phash.cmpA.path,
          state.phash.cmpB.path,
          Number($("ph-opt-vth").value) || 20,
          Number($("ph-opt-ath").value) || 35
        );
        if (r && r.ok) {
          $("ph-cmp-result").hidden = false;
          renderPhashComparison(
            r.comparison,
            $("cmp-res-metrics"),
            $("cmp-res-diff"),
            $("cmp-res-verdict"),
            { isCompare: true }
          );
        } else {
          toast((r && r.error) || "对比失败");
        }
      } finally {
        btn.disabled = false;
        btn.textContent = "计算感知哈希距离";
      }
    });
    async function pickAndTranslateLocalSub(lang, mode, embedMode, doTr) {
      if (!api()) return;
      const r = await api().translate_local_subtitle(lang, mode, embedMode, doTr);
      if (r && r.ok && r.started) {
        toast(r.is_video ? "正在 AI 识别语音并生成字幕，进度见底部状态栏" : "开始翻译字幕，进度见底部状态栏");
      }
    }
    $("btn-quick-sub-style").addEventListener("click", () => {
      openSettings("post");
      setTimeout(() => {
        const el = $("sub-style-section");
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 60);
    });
    [
      "set-sub-font", "set-sub-size", "set-sub-position", "set-sub-margin",
      "set-sub-color", "set-sub-sec-color", "set-sub-outline-color",
      "set-sub-outline-width", "set-sub-bg-box",
    ].forEach((id) => {
      const el = $(id);
      if (el) {
        el.addEventListener("input", updateSubStylePreview);
        el.addEventListener("change", updateSubStylePreview);
      }
    });
    document.querySelectorAll(".swatch-group").forEach((grp) => {
      const targetId = grp.dataset.colorTarget;
      grp.querySelectorAll(".swatch").forEach((sw) => {
        sw.addEventListener("click", () => {
          const inp = $(targetId);
          if (inp) {
            inp.value = sw.dataset.hex;
            updateSubStylePreview();
          }
        });
      });
    });
    $("btn-reset-sub-style").addEventListener("click", () => {
      $("set-sub-font").value = "DouyinSans";
      $("set-sub-size").value = 50;
      $("set-sub-position").value = "bottom";
      $("set-sub-margin").value = 12;
      $("set-sub-color").value = "#FFFFFF";
      $("set-sub-sec-color").value = "#FFE64D";
      $("set-sub-outline-color").value = "#12141A";
      $("set-sub-outline-width").value = 3;
      $("set-sub-bg-box").checked = false;
      updateSubStylePreview();
    });
    $("btn-quick-local-sub").addEventListener("click", () => {
      window.__ensureFfmpegReady("处理本地视频/字幕（AI 语音识别与硬字幕烧录）需要 FFmpeg。", () =>
        pickAndTranslateLocalSub(
          $("quick-translate-lang").value,
          $("quick-translate-mode").value,
          $("quick-embed-mode").value,
          $("quick-translate-subs").checked
        )
      );
    });
    $("btn-settings-local-sub").addEventListener("click", () => {
      pickAndTranslateLocalSub(
        $("set-translate-lang").value,
        $("set-translate-mode").value,
        $("set-sub-embed-mode").value,
        $("set-translate-subs").checked
      );
    });

    // yt-dlp Auto-Updater controls
    $("btn-footer-update").addEventListener("click", async () => {
      if (!api()) return;
      if (state.updateReady) {
        await api().restart_app();
      } else {
        await api().install_ytdlp_update(false);
        toast("正在后台下载最新 yt-dlp...");
      }
    });
    $("btn-check-ytdlp").addEventListener("click", async () => {
      if (!api()) return;
      const btn = $("btn-check-ytdlp");
      btn.disabled = true;
      btn.textContent = "检查中...";
      try {
        const info = await api().check_ytdlp_update();
        if (info && info.ok) {
          state.updateInfo = info;
          renderUpdaterSettings();
          updateFooterUpdatePill();
          toast(info.has_update ? `发现新版本 yt-dlp ${info.latest_version}` : `当前已是最新 yt-dlp (${info.current_version})`);
        } else {
          toast((info && info.error) || "检查更新失败");
        }
      } finally {
        btn.disabled = false;
        btn.textContent = "检查更新";
      }
    });
    $("btn-install-ytdlp").addEventListener("click", async () => {
      if (!api()) return;
      await api().install_ytdlp_update(false);
      toast("正在检查并更新 yt-dlp，请查看底部进度...");
    });
    $("btn-restart-app").addEventListener("click", async () => {
      if (!api()) return;
      await api().restart_app();
    });

    // Settings modal
    $("btn-open-settings").addEventListener("click", () => openSettings("general"));
    $("btn-close-settings").addEventListener("click", () => ($("settings-modal").hidden = true));
    $("btn-cancel-settings").addEventListener("click", () => ($("settings-modal").hidden = true));
    $("btn-save-settings").addEventListener("click", saveSettings);
    $("btn-reset-settings").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().reset_settings();
      if (r.ok) {
        state.settings = r.settings;
        state.defaultFormats = r.default_formats;
        if (r.tools) applyToolsPayload(r.tools);
        updateDiskUi(r.disk);
        syncQuickSubBar();
        renderEdgeCookies();
        if (!state.parsed) resetToDefaultFormats();
        else refreshVideoCardsContainerBadge(state.settings.container);
        openSettings("general");
        toast("已恢复默认设置");
      }
    });
    document.querySelectorAll("#settings-modal .modal-tab").forEach((b) => {
      b.addEventListener("click", () => switchSettingsTab(b.dataset.stab));
    });
    $("btn-set-outdir").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().choose_output_dir();
      if (r.ok) {
        $("set-output-dir").value = r.path;
        state.settings = r.settings;
        updateDiskUi(r.disk);
      }
    });
    $("btn-pick-ffmpeg").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().choose_file("ffmpeg");
      if (r.ok) $("set-ffmpeg").value = r.path;
    });
    $("btn-copy-cmd").addEventListener("click", async () => {
      if (!api()) return;
      const urls = extractUrls($("url-input").value);
      const cmd = await api().get_preview_command(state.selectedFormat, urls[0] || "");
      await api().copy_text(cmd);
      toast("已复制等效 yt-dlp 命令");
    });
    $("btn-clear-logs").addEventListener("click", async () => {
      if (!api()) return;
      await api().clear_logs();
      state.logs = [];
      renderLogs();
    });

    // Raw & error modals
    $("btn-close-raw").addEventListener("click", () => ($("raw-modal").hidden = true));
    $("btn-close-error").addEventListener("click", () => ($("error-modal").hidden = true));
    $("btn-err-ok").addEventListener("click", () => ($("error-modal").hidden = true));
    $("btn-err-copy").addEventListener("click", async () => {
      if (!api()) return;
      await api().copy_text(state.errorModalText);
      toast("已复制错误信息");
    });

    // Whisper auto-deploy popup when user selects an undeployed Whisper model in Settings
    $("set-whisper-model").addEventListener("change", () => {
      const sel = $("set-whisper-model");
      const nextId = sel.value;
      const m = state.whisperModels.find((x) => x.id === nextId);
      updateWhisperInlineHint();
      if (m && !m.ready) {
        const prev = state.lastReadyWhisper || "base";
        openDeployModal("whisper", nextId, {
          onSuccess: () => {
            state.lastReadyWhisper = nextId;
            renderWhisperSelect(nextId);
          },
          onCancel: () => {
            sel.value = prev;
            updateWhisperInlineHint();
          },
        });
      } else if (m && m.ready) {
        state.lastReadyWhisper = m.id;
      }
    });
    $("btn-deploy-whisper-inline").addEventListener("click", () => {
      const id = $("set-whisper-model").value;
      openDeployModal("whisper", id, {
        onSuccess: () => {
          state.lastReadyWhisper = id;
          renderWhisperSelect(id);
        },
      });
    });

    // AI Hardware & Model Manager tab controls
    $("btn-ai-refresh").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().get_ai_status();
      if (r && r.ok) {
        applyAiPayload(r);
        toast("已刷新本机硬件与模型状态");
      }
    });
    $("btn-ai-unload-workers").addEventListener("click", async () => {
      if (!api()) return;
      await api().unload_ai_workers();
      toast("已释放驻留 AI 推理进程占用的显存与内存");
    });
    $("set-ai-device").addEventListener("change", async () => {
      if (!api()) return;
      const r = await api().save_settings({ ai_compute_device: $("set-ai-device").value });
      if (r && r.ok) {
        state.settings = r.settings;
        applyAiPayload(r);
        toast(`已切换算力策略：${(r.hardware && r.hardware.gpu_arch_label) || ""}`);
      }
    });
    $("set-ai-mirror").addEventListener("change", async () => {
      if (!api()) return;
      const r = await api().save_settings({ ai_mirror: $("set-ai-mirror").value });
      if (r && r.ok) state.settings = r.settings;
    });
    document.querySelectorAll("#ai-mgr-filters [data-aifilter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.aiFilter = btn.dataset.aifilter;
        document.querySelectorAll("#ai-mgr-filters [data-aifilter]").forEach((b) => b.classList.toggle("active", b === btn));
        renderAiManagerTab();
      });
    });

    // One-Click Deploy Modal buttons
    $("btn-dep-x").addEventListener("click", () => closeDeployModal(true));
    $("btn-dep-cancel").addEventListener("click", () => closeDeployModal(true));
    $("btn-dep-done").addEventListener("click", () => closeDeployModal(false));
    $("btn-dep-start").addEventListener("click", startActiveDeploy);
    $("btn-dep-abort").addEventListener("click", async () => {
      if (!api() || !state.deploy.jobId) return;
      $("btn-dep-abort").disabled = true;
      await api().cancel_model_deploy(state.deploy.jobId);
      toast("正在取消部署...");
    });

    // Backdrop click & Esc to close modals
    ["settings-modal", "raw-modal", "error-modal", "edge-modal", "phash-modal"].forEach((id) => {
      $(id).addEventListener("click", (e) => {
        if (e.target.id === id) $(id).hidden = true;
      });
    });
    $("tools-modal").addEventListener("click", (e) => {
      if (e.target.id === "tools-modal") closeToolsModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        $("settings-modal").hidden = true;
        $("raw-modal").hidden = true;
        $("error-modal").hidden = true;
        $("edge-modal").hidden = true;
        $("phash-modal").hidden = true;
        if (!state.toolsInstall.active) $("tools-modal").hidden = true;
        if ($("studio-media-modal")) $("studio-media-modal").hidden = true;
      }
    });
  }

  async function initApp() {
    if (!api()) return;
    const data = await api().get_init_state();
    state.env = {
      version: data.version,
      ytdlp_version: data.ytdlp_version,
      ffmpeg_ok: data.ffmpeg_ok,
      ffmpeg_path: data.ffmpeg_path,
      js_runtime_ok: data.js_runtime_ok !== false,
    };
    state.tools = data.tools || null;
    state.installedBrowsers = data.installed_browsers || [];
    state.settings = data.settings || {};
    state.templates = data.templates || [];
    state.videoFormats = data.video_formats || [];
    populateGroupedVideoFormatSelect($("quick-video-container"), true);
    populateGroupedVideoFormatSelect($("set-container"), false);
    state.translateTargets = data.translate_targets || [];
    state.subtitleFonts = data.subtitle_fonts || [];
    state.defaultFormats = data.default_formats || { video: [], audio: [] };
    state.tasks = data.tasks || [];
    state.history = data.history || [];
    state.favorites = data.favorites || [];
    state.logs = data.logs || [];
    state.edgeCookies = data.edge_cookies || null;

    // Populate subtitle translation target & Whisper model dropdowns
    const langOpts = state.translateTargets
      .map((t) => `<option value="${esc(t.code)}">${esc(t.label)}</option>`)
      .join("");
    if (langOpts) {
      $("quick-translate-lang").innerHTML = langOpts;
      $("set-translate-lang").innerHTML = langOpts;
    }
    const wmOpts = (data.whisper_models || []);
    state.hardware = data.hardware || null;
    state.runtimeSummary = data.runtime_summary || null;
    state.whisperModels = wmOpts;
    state.voiceModels = data.voice_models || [];
    state.digitalHumanModels = data.digital_human_models || [];
    renderWhisperSelect(state.settings.whisper_model || "base");
    renderAiManagerTab();
    const fontOpts = (state.subtitleFonts || [])
      .map((f) => `<option value="${esc(f.id)}">${esc(f.label)}</option>`)
      .join("");
    if (fontOpts) {
      $("set-sub-font").innerHTML = fontOpts;
    }

    resetToDefaultFormats();
    syncQuickSubBar();
    updateDiskUi(data.disk);
    updateNavCounts();
    renderQueue();
    renderHistory();
    renderFavorites();
    renderEdgeCookies();
    renderToolsUi();
    setIdleFooter();
    if (window.TikTokDownStudio) window.TikTokDownStudio.init(data);
    if (window.TikTokDownAvatar) window.TikTokDownAvatar.init(data);

    // Friendly startup prompt when required FFmpeg is missing on a fresh PC
    if (!state.env.ffmpeg_ok && !state.settings.dismissed_tools_prompt) {
      setTimeout(() => {
        openToolsModal({
          reason: "检测到当前电脑尚未安装核心组件 FFmpeg（缺少它会导致 YouTube 高清合并、手机格式转换、字幕生成、镜像改哈希、数字人等功能不可用）。点击下方即可一键便携安装，无需配置！",
        });
      }, 650);
    }

    // Auto-check yt-dlp updates shortly after opening
    api().trigger_startup_update_check();
  }

  document.addEventListener("DOMContentLoaded", () => {
    wireDom();
    if (window.pywebview && window.pywebview.api) {
      initApp();
    } else {
      window.addEventListener("pywebviewready", initApp, { once: true });
    }
  });
})();
