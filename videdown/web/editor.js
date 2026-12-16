/* TikTok Down · Subtitle, 17-Effect Style, Audio Separation & Voice Cloning Studio */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const api = () => window.pywebview && window.pywebview.api;

  const DEFAULT_STYLE = {
    font: "DouyinSans",
    size: 54,
    bold: true,
    italic: false,
    underline: false,
    color: "#FFFFFF",
    letterSpacing: 0,
    lineHeight: 1.25,
    align: "center",
    lockScale: true,
    scaleX: 100,
    scaleY: 100,
    posX: 50,
    posY: 84,
    rotation: 0,
    opacity: 100,
    curveOn: false,
    curveAngle: 0,
    strokeOn: true,
    strokeColor: "#12141A",
    strokeWidth: 5,
    bgOn: false,
    bgColor: "#0E1016",
    bgOpacity: 60,
    bgRadius: 12,
    bgPad: 14,
    glowOn: false,
    glowColor: "#FFE64D",
    glowBlur: 18,
    shadowOn: true,
    shadowColor: "#000000",
    shadowBlur: 8,
    shadowX: 2,
    shadowY: 4,
    shadowOpacity: 65,
  };

  const STYLE_PRESETS = {
    douyin: {
      ...DEFAULT_STYLE,
      font: "DouyinSans",
      size: 58,
      color: "#FFE64D",
      strokeOn: true,
      strokeColor: "#12141A",
      strokeWidth: 7,
      shadowOn: true,
      shadowBlur: 10,
      shadowY: 4,
      bgOn: false,
      glowOn: false,
      curveOn: false,
    },
    clean: {
      ...DEFAULT_STYLE,
      font: "DouyinSans",
      size: 50,
      color: "#FFFFFF",
      strokeOn: true,
      strokeColor: "#14161C",
      strokeWidth: 4,
      shadowOn: true,
      shadowBlur: 6,
      bgOn: false,
      glowOn: false,
      curveOn: false,
    },
    neon: {
      ...DEFAULT_STYLE,
      font: "DouyinSans",
      size: 58,
      color: "#FFFFFF",
      strokeOn: true,
      strokeColor: "#5CE1E6",
      strokeWidth: 3.5,
      glowOn: true,
      glowColor: "#00E5FF",
      glowBlur: 28,
      shadowOn: false,
      bgOn: false,
      curveOn: false,
    },
    cinema: {
      ...DEFAULT_STYLE,
      font: "Microsoft YaHei UI",
      size: 46,
      bold: false,
      color: "#FFFFFF",
      letterSpacing: 2,
      strokeOn: false,
      shadowOn: false,
      glowOn: false,
      bgOn: true,
      bgColor: "#0B0D12",
      bgOpacity: 74,
      bgRadius: 10,
      bgPad: 16,
      curveOn: false,
    },
    arc: {
      ...DEFAULT_STYLE,
      font: "DouyinSans",
      size: 60,
      color: "#FFE64D",
      posY: 24,
      curveOn: true,
      curveAngle: 48,
      strokeOn: true,
      strokeColor: "#1C1E24",
      strokeWidth: 6,
      glowOn: true,
      glowColor: "#FF914D",
      glowBlur: 14,
      bgOn: false,
    },
  };

  const ed = {
    initialized: false,
    media: null,           // { path, name, url, width, height, fps, duration, has_audio, peaks }
    cues: [],              // [{ id, start_ms, end_ms, text, styleOverride?: {...} }]
    selectedCueId: null,
    selectedTarget: null,  // "orig_audio" | "cue" | "voice_clip" | null
    lastPlayingCueId: null,
    globalStyle: { ...DEFAULT_STYLE },
    perCueStyleMode: false,
    fonts: [],
    translateTargets: [],
    voices: [],
    voiceModels: [],
    prosodyStyles: [],
    pendingRef: null,      // { wav_path, audio_url, duration, prompt_text, language, source_name }
    sep: { vocalsPath: "", vocalsUrl: "", bgmPath: "", bgmUrl: "", vocalsPeaks: [], bgmPeaks: [] },
    origAudioMode: "original", // original | bgm | vocals | mute
    origAudioVol: 1.0,
    origAudioDetached: false,
    origAudioRemoved: false,
    origTrackMuted: false,
    voiceTrackMuted: false,
    subsHidden: false,
    voiceClips: [],        // [{ id, path, url, voice_id, voice_name, text, duration, offset_sec, speed, volume, peaks }]
    selectedClipId: null,
    zoom: 1.0,
    busy: false,
    audioPool: new Map(),  // clipId -> HTMLAudioElement
    refAudioEl: null,
    draggingCanvas: false,
    dragStart: null,
    rafId: 0,
  };

  function toast(msg) {
    if (window.__appToast) window.__appToast(msg);
  }
  function setFooter(opts) {
    if (window.__appSetFooter) window.__appSetFooter(opts);
  }
  function setIdleFooter() {
    if (window.__appSetIdleFooter) window.__appSetIdleFooter();
  }
  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtTc(sec) {
    const s = Math.max(0, Number(sec) || 0);
    const m = Math.floor(s / 60);
    const rem = s - m * 60;
    return `${String(m).padStart(2, "0")}:${rem < 10 ? "0" : ""}${rem.toFixed(2)}`;
  }

  function parseTcToMs(str) {
    const clean = String(str || "").trim().replace(",", ".");
    const parts = clean.split(":").map((x) => parseFloat(x));
    if (parts.some((x) => Number.isNaN(x))) return null;
    if (parts.length === 1) return Math.max(0, Math.round(parts[0] * 1000));
    if (parts.length === 2) return Math.max(0, Math.round((parts[0] * 60 + parts[1]) * 1000));
    if (parts.length === 3) return Math.max(0, Math.round((parts[0] * 3600 + parts[1] * 60 + parts[2]) * 1000));
    return null;
  }

  function hexToRgba(hex, alpha01) {
    const h = String(hex || "#000000").replace("#", "");
    const full = h.length === 3 ? h.split("").map((c) => c + c).join("") : h.padEnd(6, "0");
    const r = parseInt(full.slice(0, 2), 16) || 0;
    const g = parseInt(full.slice(2, 4), 16) || 0;
    const b = parseInt(full.slice(4, 6), 16) || 0;
    return `rgba(${r},${g},${b},${Math.max(0, Math.min(1, alpha01))})`;
  }

  function fontCssFor(fontId) {
    const found = ed.fonts.find((f) => f.id === fontId);
    if (found && found.css) return found.css;
    return `'${fontId || "DouyinSans"}', 'Microsoft YaHei UI', sans-serif`;
  }

  function activeStyleForCue(cue) {
    if (cue && cue.styleOverride) return { ...ed.globalStyle, ...cue.styleOverride };
    return ed.globalStyle;
  }

  function currentEditableStyle() {
    if (ed.perCueStyleMode && ed.selectedCueId) {
      const c = ed.cues.find((x) => x.id === ed.selectedCueId);
      if (c) {
        if (!c.styleOverride) c.styleOverride = { ...ed.globalStyle };
        return c.styleOverride;
      }
    }
    return ed.globalStyle;
  }

  // =========================================================================
  // WYSIWYG 17-EFFECT CANVAS 2D SUBTITLE RENDERER (Used for Preview & Export!)
  // =========================================================================
  function measureLineWithSpacing(ctx, line, ls) {
    const chars = Array.from(line);
    if (!chars.length) return { chars: [], widths: [], total: 0 };
    const widths = chars.map((ch) => ctx.measureText(ch).width);
    const total = widths.reduce((a, b) => a + b, 0) + ls * Math.max(0, chars.length - 1);
    return { chars, widths, total };
  }

  function drawRoundedRectPath(ctx, x, y, w, h, r) {
    const rad = Math.max(0, Math.min(r, w / 2, h / 2));
    ctx.beginPath();
    ctx.moveTo(x + rad, y);
    ctx.arcTo(x + w, y, x + w, y + h, rad);
    ctx.arcTo(x + w, y + h, x, y + h, rad);
    ctx.arcTo(x, y + h, x, y, rad);
    ctx.arcTo(x, y, x + w, y, rad);
    ctx.closePath();
  }

  function drawSubtitleOnCanvas(ctx, cw, ch, text, st, showGuide = false) {
    ctx.clearRect(0, 0, cw, ch);
    if (!text || !text.trim()) return;

    const k = ch / 1080;
    const fontSize = Math.max(8, (Number(st.size) || 54) * k);
    const ls = (Number(st.letterSpacing) || 0) * k;
    const lh = Math.max(0.8, Number(st.lineHeight) || 1.25);
    const lineStep = fontSize * lh;
    const weight = st.bold ? "700" : "400";
    const slant = st.italic ? "italic" : "normal";
    const fontStr = `${slant} ${weight} ${fontSize}px ${fontCssFor(st.font)}`;

    const lines = String(text).replace(/\r\n/g, "\n").split("\n").filter((l, i, arr) => l.length > 0 || arr.length === 1);
    ctx.save();
    ctx.font = fontStr;
    ctx.textBaseline = "middle";
    ctx.textAlign = "left";

    const measured = lines.map((line) => measureLineWithSpacing(ctx, line, ls));
    const maxLineW = Math.max(1, ...measured.map((m) => m.total));
    const totalH = (lines.length - 1) * lineStep + fontSize;

    const cx = (Number(st.posX ?? 50) / 100) * cw;
    const cy = (Number(st.posY ?? 84) / 100) * ch;

    if (showGuide && Math.abs((Number(st.posX ?? 50)) - 50) < 0.8) {
      ctx.save();
      ctx.strokeStyle = "rgba(255, 230, 77, 0.55)";
      ctx.lineWidth = 1;
      ctx.setLineDash([5, 5]);
      ctx.beginPath();
      ctx.moveTo(cw / 2, 0);
      ctx.lineTo(cw / 2, ch);
      ctx.stroke();
      ctx.restore();
    }

    ctx.globalAlpha = Math.max(0, Math.min(1, (Number(st.opacity ?? 100)) / 100));
    ctx.translate(cx, cy);
    ctx.rotate(((Number(st.rotation) || 0) * Math.PI) / 180);
    ctx.scale((Number(st.scaleX ?? 100)) / 100, (Number(st.scaleY ?? 100)) / 100);

    const curved = !!(st.curveOn && Math.abs(Number(st.curveAngle) || 0) >= 2);
    const curveDeg = Number(st.curveAngle) || 0;
    const bgPadX = (Number(st.bgPad ?? 14) * 1.35) * k;
    const bgPadY = (Number(st.bgPad ?? 14) * 0.72) * k;

    // 1) Optional Background Box
    if (st.bgOn) {
      let boxH = totalH + bgPadY * 2;
      let boxY = -totalH / 2 - bgPadY;
      if (curved) {
        const halfRad = (Math.abs(curveDeg) * Math.PI) / 360;
        const arcR = Math.max(fontSize * 1.4, maxLineW / Math.max(0.08, halfRad * 2));
        const sagitta = arcR * (1 - Math.cos(halfRad));
        boxH += sagitta;
        if (curveDeg < 0) boxY -= sagitta * 0.5;
        else boxY -= sagitta * 0.35;
      }
      ctx.save();
      ctx.fillStyle = hexToRgba(st.bgColor || "#0E1016", (Number(st.bgOpacity ?? 60)) / 100);
      drawRoundedRectPath(ctx, -maxLineW / 2 - bgPadX, boxY, maxLineW + bgPadX * 2, boxH, (Number(st.bgRadius ?? 12)) * k);
      ctx.fill();
      ctx.restore();
    }

    // Helper to stroke/fill/underline a single glyph at current origin
    const renderGlyphPass = (passType, drawFn) => {
      ctx.save();
      ctx.font = fontStr;
      ctx.textBaseline = "middle";
      ctx.textAlign = "left";
      ctx.lineJoin = "round";
      ctx.miterLimit = 2;

      if (passType === "shadow") {
        ctx.shadowColor = hexToRgba(st.shadowColor || "#000000", (Number(st.shadowOpacity ?? 65)) / 100);
        ctx.shadowBlur = (Number(st.shadowBlur ?? 8)) * k;
        ctx.shadowOffsetX = (Number(st.shadowX ?? 2)) * k;
        ctx.shadowOffsetY = (Number(st.shadowY ?? 4)) * k;
        ctx.fillStyle = st.color || "#FFFFFF";
      } else if (passType === "glow") {
        ctx.shadowColor = st.glowColor || "#FFE64D";
        ctx.shadowBlur = (Number(st.glowBlur ?? 18)) * k;
        ctx.shadowOffsetX = 0;
        ctx.shadowOffsetY = 0;
        ctx.fillStyle = st.glowColor || "#FFE64D";
      } else if (passType === "stroke") {
        ctx.strokeStyle = st.strokeColor || "#12141A";
        ctx.lineWidth = Math.max(0.5, (Number(st.strokeWidth ?? 5)) * k * 1.4);
      } else {
        ctx.fillStyle = st.color || "#FFFFFF";
      }
      drawFn(passType);
      ctx.restore();
    };

    const drawAllLines = (passType) => {
      for (let li = 0; li < lines.length; li++) {
        const m = measured[li];
        const yLine = -totalH / 2 + fontSize / 2 + li * lineStep;

        if (!curved) {
          let xStart = -m.total / 2;
          if (st.align === "left") xStart = -maxLineW / 2;
          else if (st.align === "right") xStart = maxLineW / 2 - m.total;

          let x = xStart;
          for (let ci = 0; ci < m.chars.length; ci++) {
            const ch = m.chars[ci];
            if (passType === "stroke") ctx.strokeText(ch, x, yLine);
            else ctx.fillText(ch, x, yLine);
            x += m.widths[ci] + ls;
          }
          if (st.underline && (passType === "fill" || passType === "stroke")) {
            const uy = yLine + fontSize * 0.48;
            ctx.beginPath();
            ctx.moveTo(xStart, uy);
            ctx.lineTo(xStart + m.total, uy);
            if (passType === "stroke") {
              ctx.lineWidth = Math.max(1, (Number(st.strokeWidth ?? 4) * 0.5 + 2) * k);
              ctx.stroke();
            } else {
              ctx.strokeStyle = st.color || "#FFFFFF";
              ctx.lineWidth = Math.max(1, fontSize * 0.065);
              ctx.stroke();
            }
          }
        } else {
          // Circular arc curved text (弯曲)
          const totalRad = (Math.abs(curveDeg) * Math.PI) / 180;
          const baseRadius = Math.max(fontSize * 1.35, maxLineW / Math.max(0.08, totalRad));
          const sign = curveDeg >= 0 ? 1 : -1; // +1 = arch up, -1 = smile down
          const rLine = sign > 0 ? Math.max(fontSize, baseRadius - li * lineStep) : baseRadius + li * lineStep;
          const lineSpanRad = m.total / rLine;
          let angleStart = -lineSpanRad / 2;
          if (st.align === "left") angleStart = -(maxLineW / baseRadius) / 2;
          else if (st.align === "right") angleStart = (maxLineW / baseRadius) / 2 - lineSpanRad;

          let curDist = 0;
          for (let ci = 0; ci < m.chars.length; ci++) {
            const ch = m.chars[ci];
            const w = m.widths[ci];
            const theta = angleStart + (curDist + w / 2) / rLine;
            ctx.save();
            ctx.translate(0, sign * baseRadius - (lines.length - 1) * lineStep * 0.35);
            ctx.rotate(sign * theta);
            ctx.translate(-w / 2, -sign * rLine);
            if (passType === "stroke") ctx.strokeText(ch, 0, 0);
            else ctx.fillText(ch, 0, 0);
            if (st.underline && passType === "fill") {
              ctx.strokeStyle = st.color || "#FFFFFF";
              ctx.lineWidth = Math.max(1, fontSize * 0.065);
              ctx.beginPath();
              ctx.moveTo(0, fontSize * 0.48);
              ctx.lineTo(w, fontSize * 0.48);
              ctx.stroke();
            }
            ctx.restore();
            curDist += w + ls;
          }
        }
      }
    };

    // Layer order: Shadow -> Outer Glow -> Stroke -> Crisp Fill
    if (st.shadowOn) renderGlyphPass("shadow", drawAllLines);
    if (st.glowOn) {
      renderGlyphPass("glow", drawAllLines);
      renderGlyphPass("glow", drawAllLines);
    }
    if (st.strokeOn && Number(st.strokeWidth) > 0) renderGlyphPass("stroke", drawAllLines);
    renderGlyphPass("fill", drawAllLines);

    ctx.restore();
  }

  function renderCueToExportPng(cue) {
    if (!ed.media) return "";
    const w = ed.media.width || 1280;
    const h = ed.media.height || 720;
    // Cap export overlay canvas at 1920px max dim for fast memory usage while preserving sharp vector clarity
    const maxDim = 1920;
    const scale = Math.min(1, maxDim / Math.max(w, h));
    const cw = Math.max(2, Math.round((w * scale) / 2) * 2);
    const ch = Math.max(2, Math.round((h * scale) / 2) * 2);
    const off = document.createElement("canvas");
    off.width = cw;
    off.height = ch;
    const ctx = off.getContext("2d");
    drawSubtitleOnCanvas(ctx, cw, ch, cue.text, activeStyleForCue(cue), false);
    return off.toDataURL("image/png");
  }

  // =========================================================================
  // PREVIEW CANVAS SIZING & FRAME RENDER LOOP
  // =========================================================================
  function syncOverlayCanvasSize() {
    const video = $("ed-video");
    const canvas = $("ed-sub-canvas");
    const box = $("ed-stage-box");
    const inner = $("ed-stage-inner");
    if (!video || !canvas || !box || video.hidden || !ed.media) return;

    const vw = video.videoWidth || ed.media.width || 1280;
    const vh = video.videoHeight || ed.media.height || 720;
    const bw = box.clientWidth;
    const bh = box.clientHeight;
    if (bw < 20 || bh < 20) return;

    const scale = Math.min(bw / vw, bh / vh);
    const dispW = Math.max(20, Math.floor(vw * scale));
    const dispH = Math.max(20, Math.floor(vh * scale));
    video.style.width = `${dispW}px`;
    video.style.height = `${dispH}px`;

    const vRect = video.getBoundingClientRect();
    const iRect = inner.getBoundingClientRect();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.style.left = `${vRect.left - iRect.left}px`;
    canvas.style.top = `${vRect.top - iRect.top}px`;
    canvas.style.width = `${dispW}px`;
    canvas.style.height = `${dispH}px`;
    const targetW = Math.round(dispW * dpr);
    const targetH = Math.round(dispH * dpr);
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
    }
    renderPreviewOverlay();
  }

  function getActiveCueAt(ms) {
    for (const c of ed.cues) {
      if (ms >= c.start_ms && ms <= c.end_ms) return c;
    }
    return null;
  }

  function renderPreviewOverlay() {
    const canvas = $("ed-sub-canvas");
    const video = $("ed-video");
    if (!canvas || canvas.hidden || !ed.media) return;
    const ctx = canvas.getContext("2d");
    if (ed.subsHidden) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      return;
    }
    const nowMs = Math.round((video.currentTime || 0) * 1000);
    let cue = getActiveCueAt(nowMs);

    // If paused and user is tweaking styles with no cue at exact frame, show selected cue (or sample text) so edits stay WYSIWYG!
    if (!cue && video.paused) {
      if (ed.selectedCueId) cue = ed.cues.find((c) => c.id === ed.selectedCueId) || null;
      if (!cue && ed.cues.length === 0 && document.querySelector(".ed-rtab.active")?.dataset.etab === "style") {
        cue = { text: "抖音美好体 · 实时预览字幕特效", styleOverride: null };
      }
    }
    if (!cue) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      return;
    }
    drawSubtitleOnCanvas(ctx, canvas.width, canvas.height, cue.text, activeStyleForCue(cue), ed.draggingCanvas);
  }

  // =========================================================================
  // AUDIO SYNCHRONIZATION (Original / Separated Stem + Cloned Voice Clips)
  // =========================================================================
  function isOrigEffectivelyMuted() {
    return ed.origAudioRemoved || ed.origTrackMuted || ed.origAudioMode === "mute" || ed.origAudioVol <= 0.001;
  }

  function setSvgVisible(el, visible) {
    if (!el) return;
    el.style.display = visible ? "" : "none";
    if (visible) el.removeAttribute("hidden");
    else el.setAttribute("hidden", "");
  }

  function syncTrackMuteButtonsUI() {
    const oBtn = $("ed-btn-mute-orig");
    if (oBtn) {
      const m = ed.origTrackMuted || ed.origAudioRemoved;
      oBtn.classList.toggle("muted", m);
      setSvgVisible(oBtn.querySelector(".spk-on"), !m);
      setSvgVisible(oBtn.querySelector(".spk-off"), m);
    }
    const vBtn = $("ed-btn-mute-voice");
    if (vBtn) {
      vBtn.classList.toggle("muted", ed.voiceTrackMuted);
      setSvgVisible(vBtn.querySelector(".spk-on"), !ed.voiceTrackMuted);
      setSvgVisible(vBtn.querySelector(".spk-off"), ed.voiceTrackMuted);
    }
    const sBtn = $("ed-btn-hide-subs");
    if (sBtn) {
      sBtn.classList.toggle("muted", ed.subsHidden);
      setSvgVisible(sBtn.querySelector(".eye-on"), !ed.subsHidden);
      setSvgVisible(sBtn.querySelector(".eye-off"), ed.subsHidden);
    }
  }

  function syncStemAudioSource() {
    const video = $("ed-video");
    const stemEl = $("ed-stem-audio");
    if (!video || !stemEl) return;
    syncTrackMuteButtonsUI();

    if (isOrigEffectivelyMuted()) {
      video.muted = true;
      stemEl.pause();
      return;
    }
    if (ed.origAudioMode === "original") {
      video.muted = false;
      video.volume = Math.min(1, Math.max(0, ed.origAudioVol));
      stemEl.pause();
      stemEl.removeAttribute("src");
    } else if (ed.origAudioMode === "bgm" && ed.sep.bgmUrl) {
      video.muted = true;
      if (stemEl.src !== ed.sep.bgmUrl) stemEl.src = ed.sep.bgmUrl;
      stemEl.volume = Math.min(1, Math.max(0, ed.origAudioVol));
    } else if (ed.origAudioMode === "vocals" && ed.sep.vocalsUrl) {
      video.muted = true;
      if (stemEl.src !== ed.sep.vocalsUrl) stemEl.src = ed.sep.vocalsUrl;
      stemEl.volume = Math.min(1, Math.max(0, ed.origAudioVol));
    }
  }

  function syncAudioTracksToVideo(forceSeek = false) {
    const video = $("ed-video");
    if (!video || !ed.media) return;
    const t = video.currentTime || 0;
    const playing = !video.paused && !video.ended;

    // 1) Sync separated stem audio if active and not muted/deleted
    const stemEl = $("ed-stem-audio");
    if (stemEl && (ed.origAudioMode === "bgm" || ed.origAudioMode === "vocals") && stemEl.src) {
      if (isOrigEffectivelyMuted()) {
        if (!stemEl.paused) stemEl.pause();
      } else {
        stemEl.volume = Math.min(1, Math.max(0, ed.origAudioVol));
        if (forceSeek || Math.abs((stemEl.currentTime || 0) - t) > 0.18) {
          try { stemEl.currentTime = t; } catch {}
        }
        if (playing && stemEl.paused) stemEl.play().catch(() => {});
        else if (!playing && !stemEl.paused) stemEl.pause();
      }
    }

    // 2) Sync Track 4 cloned voice clips (respect track speaker mute button!)
    const activeIds = new Set(ed.voiceClips.map((c) => c.id));
    for (const [cid, el] of ed.audioPool.entries()) {
      if (!activeIds.has(cid)) {
        el.pause();
        ed.audioPool.delete(cid);
      }
    }

    for (const clip of ed.voiceClips) {
      let el = ed.audioPool.get(clip.id);
      if (!el) {
        el = new Audio(clip.url);
        el.preload = "auto";
        ed.audioPool.set(clip.id, el);
      }
      const spd = Math.max(0.5, Math.min(2.0, Number(clip.speed) || 1.0));
      const effDur = (clip.duration || 0) / spd;
      const start = Number(clip.offset_sec) || 0;
      const end = start + effDur;
      const inRange = playing && !ed.voiceTrackMuted && t >= start && t < end - 0.03;

      if (inRange) {
        el.playbackRate = spd;
        el.volume = Math.min(1, Math.max(0, Number(clip.volume ?? 1.0)));
        const wantPos = (t - start) * spd;
        if (forceSeek || el.paused || Math.abs((el.currentTime || 0) - wantPos) > 0.22) {
          try { el.currentTime = Math.max(0, wantPos); } catch {}
        }
        if (el.paused) el.play().catch(() => {});
      } else if (!el.paused) {
        el.pause();
      }
    }
  }

  function startPreviewLoop() {
    if (ed.rafId) return;
    const tick = () => {
      const video = $("ed-video");
      if (video && ed.media) {
        updatePlayheadUI();
        renderPreviewOverlay();
        syncAudioTracksToVideo(false);
        highlightPlayingCueCard();
      }
      if (video && !video.paused && !video.ended) {
        ed.rafId = requestAnimationFrame(tick);
      } else {
        ed.rafId = 0;
      }
    };
    ed.rafId = requestAnimationFrame(tick);
  }

  function updatePlayheadUI() {
    const video = $("ed-video");
    const dur = (ed.media && ed.media.duration) || (video && video.duration) || 0;
    const cur = (video && video.currentTime) || 0;
    $("ed-timecode").textContent = `${fmtTc(cur)} / ${fmtTc(dur)}`;

    const canvas = $("ed-tl-canvas");
    const ph = $("ed-playhead");
    if (canvas && ph && dur > 0) {
      const x = (cur / dur) * canvas.clientWidth;
      ph.style.left = `${Math.max(0, Math.min(canvas.clientWidth, x))}px`;
    }
  }

  function scrollCueCardIntoView(cueId, center = false, smooth = true) {
    if (!cueId) return;
    const list = $("ed-cue-list");
    const pane = $("etab-cues");
    if (!list || !pane || !pane.classList.contains("active")) return;
    const card = list.querySelector(`.ed-cue-card[data-cue-id="${cueId}"]`);
    if (!card) return;
    const listRect = list.getBoundingClientRect();
    const cardRect = card.getBoundingClientRect();
    if (listRect.height <= 0) return;
    const relTop = cardRect.top - listRect.top + list.scrollTop;
    const relBottom = relTop + cardRect.height;
    const viewTop = list.scrollTop;
    const viewBottom = viewTop + list.clientHeight;
    if (center || relTop < viewTop + 12 || relBottom > viewBottom - 12) {
      const targetTop = Math.max(0, relTop - (list.clientHeight - cardRect.height) / 2);
      const bigJump = Math.abs(targetTop - list.scrollTop) > list.clientHeight * 1.2;
      const useSmooth = smooth && !center && !bigJump;
      list.scrollTo({ top: targetTop, behavior: useSmooth ? "smooth" : "auto" });
    }
  }

  function highlightPlayingCueCard() {
    const video = $("ed-video");
    if (!video) return;
    const nowMs = Math.round((video.currentTime || 0) * 1000);
    const active = getActiveCueAt(nowMs);
    const aid = active ? active.id : null;
    document.querySelectorAll(".ed-cue-card").forEach((el) => {
      el.classList.toggle("playing", Number(el.dataset.cueId) === aid);
    });
    if (aid && aid !== ed.lastPlayingCueId) {
      ed.lastPlayingCueId = aid;
      // Auto-scroll right-hand cue list unless user is actively typing inside a cue textarea
      const focused = document.activeElement;
      const typingInCue = focused && focused.classList && focused.classList.contains("ed-cue-text");
      if (!typingInCue) {
        scrollCueCardIntoView(aid, false);
      }
    }
  }

  // =========================================================================
  // 4-TRACK VISUAL TIMELINE RENDERING & DRAG INTERACTION
  // =========================================================================
  function getTimelinePxWidth() {
    const scroller = $("ed-tl-scroll");
    const base = Math.max(420, (scroller ? scroller.clientWidth : 520));
    const dur = (ed.media && ed.media.duration) || 30;
    return Math.max(base, Math.round(base * ed.zoom * Math.max(1, dur / 25)));
  }

  function renderTimeline() {
    const canvas = $("ed-tl-canvas");
    const ruler = $("ed-tl-ruler");
    const vidTrack = $("ed-tl-track-video");
    const origTrack = $("ed-tl-track-orig");
    const subTrack = $("ed-tl-track-subs");
    const voiceTrack = $("ed-tl-track-voice");
    if (!canvas) return;

    const dur = (ed.media && ed.media.duration) || 30;
    const pxW = getTimelinePxWidth();
    canvas.style.width = `${pxW}px`;

    // Ruler ticks
    const step = dur <= 15 ? 2 : dur <= 45 ? 5 : dur <= 120 ? 10 : 30;
    let rHtml = "";
    for (let t = 0; t <= dur; t += step) {
      const leftPct = (t / dur) * 100;
      rHtml += `<div class="ed-ruler-tick" style="left:${leftPct}%">${fmtTc(t).slice(0, 5)}</div>`;
    }
    ruler.innerHTML = rHtml;

    // Track 1: Video Track (视频轨)
    if (ed.media) {
      const vidAudioState = ed.origAudioRemoved ? "仅画面（已删原音）" : ed.origAudioDetached ? "仅画面（音频已分离）" : "画面 + 原音";
      $("ed-tl-vid-tag").textContent = ed.origAudioDetached || ed.origAudioRemoved ? "仅画面" : "含原音";
      vidTrack.innerHTML = `
        <div class="ed-tl-block video-blk" style="left:0%;width:100%" title="${esc(ed.media.name)}">
          <span>🎬 ${esc(ed.media.name)}</span>
          <span style="opacity:0.75;font-size:9.5px;">${vidAudioState} · ${fmtTc(ed.media.duration)}</span>
        </div>`;
    } else {
      $("ed-tl-vid-tag").textContent = "画面";
      vidTrack.innerHTML = `<div class="ed-tl-hint-empty"><span>添加视频后显示视频轨</span></div>`;
    }

    // Track 2: Original Video Audio Track (原音轨 — detached via 「分离原音频」, selectable & Del-deletable!)
    const peaks =
      ed.origAudioMode === "bgm" && ed.sep.bgmPeaks.length
        ? ed.sep.bgmPeaks
        : ed.origAudioMode === "vocals" && ed.sep.vocalsPeaks.length
          ? ed.sep.vocalsPeaks
          : (ed.media && ed.media.peaks) || [];
    const modeLbl = { original: "原声", bgm: "仅伴奏", vocals: "仅人声", mute: "静音" };

    if (!ed.media) {
      $("ed-tl-orig-tag").textContent = "空闲";
      origTrack.innerHTML = "";
    } else if (ed.origAudioRemoved) {
      $("ed-tl-orig-tag").textContent = "已删除";
      origTrack.innerHTML = `
        <div class="ed-tl-hint-empty">
          <span>原视频音频已删除（当前仅留画面）</span>
          <button type="button" class="ed-tl-restore-btn" id="ed-btn-restore-orig">恢复原音</button>
        </div>`;
      const rbtn = $("ed-btn-restore-orig");
      if (rbtn) {
        rbtn.addEventListener("click", (e) => {
          e.stopPropagation();
          ed.origAudioRemoved = false;
          ed.origAudioDetached = true;
          ed.origTrackMuted = false;
          syncStemAudioSource();
          syncAudioTracksToVideo(true);
          renderTimeline();
          toast("已恢复原视频音频到原音轨");
        });
      }
    } else if (!ed.origAudioDetached) {
      $("ed-tl-orig-tag").textContent = ed.origTrackMuted ? "静音" : "附着";
      const waveBars = peaks.map((p) => `<div class="ed-wave-bar" style="height:${Math.round(p * 100)}%"></div>`).join("");
      origTrack.innerHTML = `
        <div class="ed-tl-hint-empty" style="border-style:dotted;">
          <div class="ed-wave-wrap${ed.origTrackMuted ? " muted" : ""}" style="opacity:0.4;">${waveBars}</div>
          <span style="position:relative;z-index:2;">原音附着于视频 · 点上方「分离原音频」可拆出独立原音轨并按 Del 删除</span>
        </div>`;
    } else {
      const selOrig = ed.selectedTarget === "orig_audio" ? " selected" : "";
      const mutedCls = isOrigEffectivelyMuted() ? " muted" : "";
      $("ed-tl-orig-tag").textContent = ed.origTrackMuted ? "静音" : (modeLbl[ed.origAudioMode] || "已分离");
      const waveBars = peaks.map((p) => `<div class="ed-wave-bar" style="height:${Math.round(p * 100)}%"></div>`).join("");
      origTrack.innerHTML = `
        <div class="ed-tl-block orig-blk${selOrig}${mutedCls}" id="ed-orig-audio-block" style="left:0%;width:100%" title="点击选中原音轨，按键盘 Del 键可删除音频仅留画面">
          <div class="ed-wave-wrap${mutedCls}">${waveBars}</div>
          <span class="ed-orig-blk-label">🎵 原视频音频（${modeLbl[ed.origAudioMode] || "原声"} · 选中按 Del 可删除）</span>
        </div>`;
      const blk = $("ed-orig-audio-block");
      if (blk) {
        blk.addEventListener("mousedown", (e) => {
          e.stopPropagation();
          if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
          ed.selectedTarget = "orig_audio";
          renderTimeline();
        });
      }
    }

    // Track 3: Subtitle Blocks
    $("ed-tl-sub-count").textContent = `${ed.cues.length} 条`;
    subTrack.innerHTML = ed.cues
      .map((c) => {
        const left = ((c.start_ms / 1000) / dur) * 100;
        const width = Math.max(0.8, (((c.end_ms - c.start_ms) / 1000) / dur) * 100);
        const sel = c.id === ed.selectedCueId && ed.selectedTarget !== "orig_audio" && ed.selectedTarget !== "voice_clip" ? " selected" : "";
        return `<div class="ed-tl-block sub-blk${sel}" data-tl-cue="${c.id}" style="left:${left}%;width:${width}%" title="${esc(c.text)}（选中按 Del 可删除）">${esc(c.text)}</div>`;
      })
      .join("");

    // Track 4: Cloned Voice Clips (draggable horizontally for audio-video alignment!)
    $("ed-tl-voice-count").textContent = `${ed.voiceClips.length} 段`;
    const vMutedCls = ed.voiceTrackMuted ? " muted" : "";
    voiceTrack.innerHTML = ed.voiceClips
      .map((c) => {
        const spd = Math.max(0.5, Number(c.speed) || 1.0);
        const effDur = (c.duration || 1) / spd;
        const left = ((c.offset_sec || 0) / dur) * 100;
        const width = Math.max(1.2, (effDur / dur) * 100);
        const sel = c.id === ed.selectedClipId && ed.selectedTarget === "voice_clip" ? " selected" : "";
        return `<div class="ed-tl-block voice-blk${sel}${vMutedCls}" data-tl-clip="${esc(c.id)}" style="left:${left}%;width:${width}%" title="拖拽对齐 / 按 Del 删除 · ${esc(c.voice_name)}：${esc(c.text)}">🎙 ${esc(c.text)}</div>`;
      })
      .join("");

    // Bind drag & click for Subtitle blocks (auto-scrolls right cue list & enables Del!)
    subTrack.querySelectorAll("[data-tl-cue]").forEach((blk) => {
      blk.addEventListener("mousedown", (e) => {
        e.stopPropagation();
        if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
        const cid = Number(blk.dataset.tlCue);
        const cue = ed.cues.find((x) => x.id === cid);
        if (!cue) return;
        ed.selectedTarget = "cue";
        // If user is on Voice tab, switch to Subtitle Cues tab so clicking timeline jumps straight to the text!
        const activeRTab = document.querySelector(".ed-rtab.active")?.dataset.etab;
        if (activeRTab === "voice") switchRightTab("cues");
        selectCue(cid, true, true);

        const startX = e.clientX;
        const origS = cue.start_ms;
        const origE = cue.end_ms;
        const span = origE - origS;
        const durMs = Math.round(dur * 1000);
        const pxTotal = canvas.clientWidth || 1;
        let moved = false;

        const onMove = (ev) => {
          const dx = ev.clientX - startX;
          if (Math.abs(dx) > 3) moved = true;
          if (!moved) return;
          const deltaMs = Math.round((dx / pxTotal) * durMs);
          cue.start_ms = Math.max(0, Math.min(durMs - 200, origS + deltaMs));
          cue.end_ms = Math.min(durMs, cue.start_ms + span);
          blk.style.left = `${((cue.start_ms / 1000) / dur) * 100}%`;
          renderPreviewOverlay();
        };
        const onUp = () => {
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
          if (moved) {
            renderCueList();
            renderTimeline();
          }
        };
        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      });
    });

    // Bind drag & click for Voice Clips
    voiceTrack.querySelectorAll("[data-tl-clip]").forEach((blk) => {
      blk.addEventListener("mousedown", (e) => {
        e.stopPropagation();
        if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
        const cid = blk.dataset.tlClip;
        const clip = ed.voiceClips.find((x) => x.id === cid);
        if (!clip) return;
        ed.selectedTarget = "voice_clip";
        selectVoiceClip(cid);

        const startX = e.clientX;
        const origOff = Number(clip.offset_sec) || 0;
        const pxTotal = canvas.clientWidth || 1;

        const onMove = (ev) => {
          const dx = ev.clientX - startX;
          const nextOff = Math.max(0, Math.min(Math.max(0, dur - 0.1), origOff + (dx / pxTotal) * dur));
          clip.offset_sec = Math.round(nextOff * 100) / 100;
          blk.style.left = `${(clip.offset_sec / dur) * 100}%`;
          syncSelectedClipInspector();
        };
        const onUp = () => {
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
          syncAudioTracksToVideo(true);
          renderVoiceClipsList();
        };
        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      });
    });

    syncTrackMuteButtonsUI();
    updatePlayheadUI();
  }

  function seekToClientX(clientX) {
    const video = $("ed-video");
    const canvas = $("ed-tl-canvas");
    if (!video || !canvas || !ed.media) return;
    const rect = canvas.getBoundingClientRect();
    const frac = Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
    video.currentTime = frac * (ed.media.duration || 0);
    updatePlayheadUI();
    renderPreviewOverlay();
    highlightPlayingCueCard();
    syncAudioTracksToVideo(true);
  }

  function switchRightTab(tab) {
    document.querySelectorAll(".ed-rtab").forEach((b) => b.classList.toggle("active", b.dataset.etab === tab));
    document.querySelectorAll(".etab-pane").forEach((p) => p.classList.toggle("active", p.id === `etab-${tab}`));
    if (tab === "cues") {
      setTimeout(() => scrollCueCardIntoView(ed.selectedCueId || ed.lastPlayingCueId, true), 20);
    }
    renderPreviewOverlay();
  }

  // =========================================================================
  // TAB 1: SUBTITLE CUES LIST
  // =========================================================================
  function selectCue(cueId, seekVideo = false, scrollList = true) {
    ed.selectedCueId = cueId;
    ed.selectedTarget = "cue";
    const cue = ed.cues.find((c) => c.id === cueId);
    if (cue && seekVideo && ed.media) {
      const v = $("ed-video");
      v.currentTime = (cue.start_ms + 30) / 1000;
      updatePlayheadUI();
      syncAudioTracksToVideo(true);
    }
    document.querySelectorAll(".ed-cue-card").forEach((el) => {
      el.classList.toggle("active", Number(el.dataset.cueId) === cueId);
    });
    document.querySelectorAll("[data-tl-cue]").forEach((el) => {
      el.classList.toggle("selected", Number(el.dataset.tlCue) === cueId);
    });
    const origBlk = $("ed-orig-audio-block");
    if (origBlk) origBlk.classList.remove("selected");
    document.querySelectorAll("[data-tl-clip]").forEach((el) => el.classList.remove("selected"));
    if (scrollList) scrollCueCardIntoView(cueId, true);
    if (ed.perCueStyleMode) syncStyleControlsToUI();
    renderPreviewOverlay();
  }

  function deleteSelectedCue() {
    if (!ed.selectedCueId) return false;
    const idx = ed.cues.findIndex((x) => x.id === ed.selectedCueId);
    if (idx < 0) return false;
    ed.cues.splice(idx, 1);
    const next = ed.cues[idx] || ed.cues[idx - 1] || null;
    ed.selectedCueId = next ? next.id : null;
    if (!next) ed.selectedTarget = null;
    renderCueList();
    renderTimeline();
    renderPreviewOverlay();
    if (next) scrollCueCardIntoView(next.id, false);
    return true;
  }

  function deleteSelectedVoiceClip() {
    if (!ed.selectedClipId) return false;
    const idx = ed.voiceClips.findIndex((c) => c.id === ed.selectedClipId);
    if (idx < 0) return false;
    const removed = ed.voiceClips.splice(idx, 1)[0];
    const el = ed.audioPool.get(removed.id);
    if (el) { el.pause(); ed.audioPool.delete(removed.id); }
    const next = ed.voiceClips[idx] || ed.voiceClips[idx - 1] || null;
    ed.selectedClipId = next ? next.id : null;
    if (!next) ed.selectedTarget = null;
    renderVoiceClipsList();
    syncSelectedClipInspector();
    renderTimeline();
    syncAudioTracksToVideo(true);
    return true;
  }

  function renderCueList() {
    const box = $("ed-cue-list");
    const empty = $("ed-cue-empty");
    ed.cues.sort((a, b) => a.start_ms - b.start_ms);
    if (!ed.cues.length) {
      box.innerHTML = "";
      empty.hidden = false;
      return;
    }
    empty.hidden = true;
    box.innerHTML = ed.cues
      .map((c, idx) => {
        const act = c.id === ed.selectedCueId ? " active" : "";
        return `
        <div class="ed-cue-card${act}" data-cue-id="${c.id}">
          <div class="ed-cue-head">
            <span class="ed-cue-idx">#${idx + 1}</span>
            <input type="text" class="ed-time-inp" data-cue-start="${c.id}" value="${fmtTc(c.start_ms / 1000)}" title="开始时间 (mm:ss.xx)" />
            <span style="font-size:10px;color:var(--ink-3);">→</span>
            <input type="text" class="ed-time-inp" data-cue-end="${c.id}" value="${fmtTc(c.end_ms / 1000)}" title="结束时间 (mm:ss.xx)" />
            <div class="ed-cue-mini-acts">
              <button type="button" class="ed-mini-icon" data-cue-act="seek" data-cid="${c.id}" title="跳转到此句预览">▶</button>
              <button type="button" class="ed-mini-icon" data-cue-act="set-s" data-cid="${c.id}" title="起点对齐到当前帧">[</button>
              <button type="button" class="ed-mini-icon" data-cue-act="set-e" data-cid="${c.id}" title="终点对齐到当前帧">]</button>
              <button type="button" class="ed-mini-icon" data-cue-act="merge" data-cid="${c.id}" title="与下一句合并">⤓</button>
              <button type="button" class="ed-mini-icon" data-cue-act="del" data-cid="${c.id}" title="删除此句">×</button>
            </div>
          </div>
          <textarea class="ed-cue-text" data-cue-text="${c.id}" rows="2" placeholder="直接修改文字修复错别字...">${esc(c.text)}</textarea>
        </div>`;
      })
      .join("");

    box.querySelectorAll(".ed-cue-card").forEach((card) => {
      card.addEventListener("click", () => selectCue(Number(card.dataset.cueId), false));
    });

    box.querySelectorAll("[data-cue-text]").forEach((ta) => {
      ta.addEventListener("input", () => {
        const cid = Number(ta.dataset.cueText);
        const cue = ed.cues.find((x) => x.id === cid);
        if (!cue) return;
        cue.text = ta.value;
        const blk = document.querySelector(`[data-tl-cue="${cid}"]`);
        if (blk) blk.textContent = cue.text;
        renderPreviewOverlay();
      });
    });

    box.querySelectorAll("[data-cue-start]").forEach((inp) => {
      inp.addEventListener("change", () => {
        const cid = Number(inp.dataset.cueStart);
        const cue = ed.cues.find((x) => x.id === cid);
        const ms = parseTcToMs(inp.value);
        if (cue && ms !== null) {
          cue.start_ms = ms;
          if (cue.end_ms <= cue.start_ms + 150) cue.end_ms = cue.start_ms + 500;
          renderCueList();
          renderTimeline();
          renderPreviewOverlay();
        }
      });
    });

    box.querySelectorAll("[data-cue-end]").forEach((inp) => {
      inp.addEventListener("change", () => {
        const cid = Number(inp.dataset.cueEnd);
        const cue = ed.cues.find((x) => x.id === cid);
        const ms = parseTcToMs(inp.value);
        if (cue && ms !== null) {
          cue.end_ms = Math.max(cue.start_ms + 200, ms);
          renderCueList();
          renderTimeline();
          renderPreviewOverlay();
        }
      });
    });

    box.querySelectorAll("[data-cue-act]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const act = btn.dataset.cueAct;
        const cid = Number(btn.dataset.cid);
        const idx = ed.cues.findIndex((x) => x.id === cid);
        if (idx < 0) return;
        const cue = ed.cues[idx];
        const nowMs = Math.round(($("ed-video").currentTime || 0) * 1000);
        if (act === "seek") {
          selectCue(cid, true);
        } else if (act === "set-s") {
          cue.start_ms = nowMs;
          if (cue.end_ms <= cue.start_ms + 200) cue.end_ms = cue.start_ms + 1000;
          renderCueList();
          renderTimeline();
          renderPreviewOverlay();
        } else if (act === "set-e") {
          cue.end_ms = Math.max(cue.start_ms + 200, nowMs);
          renderCueList();
          renderTimeline();
          renderPreviewOverlay();
        } else if (act === "merge") {
          if (idx + 1 < ed.cues.length) {
            const nxt = ed.cues[idx + 1];
            cue.end_ms = Math.max(cue.end_ms, nxt.end_ms);
            cue.text = `${cue.text.trim()} ${nxt.text.trim()}`.trim();
            ed.cues.splice(idx + 1, 1);
            renderCueList();
            renderTimeline();
            renderPreviewOverlay();
          }
        } else if (act === "del") {
          ed.cues.splice(idx, 1);
          if (ed.selectedCueId === cid) ed.selectedCueId = ed.cues[0] ? ed.cues[0].id : null;
          renderCueList();
          renderTimeline();
          renderPreviewOverlay();
        }
      });
    });
  }

  // =========================================================================
  // TAB 2: ALL 17 SUBTITLE STYLE CONTROLS SYNC
  // =========================================================================
  function syncStyleControlsToUI() {
    const st = currentEditableStyle();
    $("st-font").value = st.font || "DouyinSans";
    $("st-size").value = st.size;
    $("lbl-st-size").textContent = st.size;
    $("st-bold").classList.toggle("active", !!st.bold);
    $("st-italic").classList.toggle("active", !!st.italic);
    $("st-underline").classList.toggle("active", !!st.underline);
    $("st-color").value = st.color || "#FFFFFF";
    $("st-letter-spacing").value = st.letterSpacing;
    $("lbl-st-ls").textContent = st.letterSpacing;
    $("st-line-height").value = st.lineHeight;
    $("lbl-st-lh").textContent = Number(st.lineHeight).toFixed(2);
    document.querySelectorAll("[data-st-align]").forEach((b) => {
      b.classList.toggle("active", b.dataset.stAlign === st.align);
    });

    $("st-lock-scale").checked = !!st.lockScale;
    $("st-scale-x").value = st.scaleX;
    $("lbl-st-sx").textContent = st.scaleX;
    $("st-scale-y").value = st.scaleY;
    $("lbl-st-sy").textContent = st.scaleY;
    $("st-pos-x").value = st.posX;
    $("lbl-st-px").textContent = st.posX;
    $("st-pos-y").value = st.posY;
    $("lbl-st-py").textContent = st.posY;
    $("st-rotation").value = st.rotation;
    $("lbl-st-rot").textContent = st.rotation;
    $("st-opacity").value = st.opacity;
    $("lbl-st-op").textContent = st.opacity;

    $("st-curve-on").checked = !!st.curveOn;
    $("st-curve-angle").value = st.curveAngle;
    $("lbl-st-curve").textContent = `${st.curveAngle}°`;

    $("st-stroke-on").checked = !!st.strokeOn;
    $("st-stroke-color").value = st.strokeColor || "#12141A";
    $("st-stroke-width").value = st.strokeWidth;
    $("lbl-st-sw").textContent = st.strokeWidth;

    $("st-bg-on").checked = !!st.bgOn;
    $("st-bg-color").value = st.bgColor || "#0E1016";
    $("st-bg-opacity").value = st.bgOpacity;
    $("lbl-st-bgo").textContent = st.bgOpacity;
    $("st-bg-radius").value = st.bgRadius;
    $("lbl-st-bgr").textContent = st.bgRadius;
    $("st-bg-pad").value = st.bgPad;
    $("lbl-st-bgp").textContent = st.bgPad;

    $("st-glow-on").checked = !!st.glowOn;
    $("st-glow-color").value = st.glowColor || "#FFE64D";
    $("st-glow-blur").value = st.glowBlur;
    $("lbl-st-gb").textContent = st.glowBlur;

    $("st-shadow-on").checked = !!st.shadowOn;
    $("st-shadow-color").value = st.shadowColor || "#000000";
    $("st-shadow-blur").value = st.shadowBlur;
    $("lbl-st-shb").textContent = st.shadowBlur;
    $("st-shadow-opacity").value = st.shadowOpacity;
    $("lbl-st-sho").textContent = st.shadowOpacity;
    $("st-shadow-x").value = st.shadowX;
    $("lbl-st-shx").textContent = st.shadowX;
    $("st-shadow-y").value = st.shadowY;
    $("lbl-st-shy").textContent = st.shadowY;
  }

  function applyStyleChange(mutator) {
    const st = currentEditableStyle();
    mutator(st);
    syncStyleControlsToUI();
    renderPreviewOverlay();
  }

  // =========================================================================
  // TAB 3: VOICES & CLONED VOICE CLIPS RENDERING
  // =========================================================================
  function renderVoiceLibrary() {
    $("ed-voice-count").textContent = ed.voices.length;
    const list = $("ed-voice-list");
    const sel = $("ed-tts-voice-sel");
    const prevVal = sel.value;

    if (!ed.voices.length) {
      list.innerHTML = `<div style="font-size:11.5px;color:var(--ink-3);padding:6px 2px;">尚未保存克隆音色：点击上方「上传参考语音」或「从当前视频截取」即可一键克隆并保存。</div>`;
      sel.innerHTML = `<option value="">请先克隆保存音色</option>`;
      return;
    }

    sel.innerHTML = ed.voices.map((v) => `<option value="${esc(v.id)}">${esc(v.name)} (${v.duration}s)</option>`).join("");
    if (prevVal && ed.voices.some((v) => v.id === prevVal)) sel.value = prevVal;

    list.innerHTML = ed.voices
      .map((v) => {
        const act = sel.value === v.id ? " active" : "";
        return `
        <div class="ed-voice-item${act}" data-vid="${esc(v.id)}">
          <div class="ed-voice-meta">
            <div class="ed-voice-name">${esc(v.name)} · ${v.duration}s</div>
            <div class="ed-voice-sub" title="${esc(v.prompt_text)}">${esc(v.prompt_text)}</div>
          </div>
          <div style="display:flex;gap:4px;flex-shrink:0;">
            <button type="button" class="ed-mini-icon" data-v-act="play" data-vid="${esc(v.id)}" title="试听音色样本">▶</button>
            <button type="button" class="ed-mini-icon" data-v-act="del" data-vid="${esc(v.id)}" title="删除音色">×</button>
          </div>
        </div>`;
      })
      .join("");

    list.querySelectorAll(".ed-voice-item").forEach((row) => {
      row.addEventListener("click", () => {
        sel.value = row.dataset.vid;
        renderVoiceLibrary();
      });
    });

    list.querySelectorAll("[data-v-act]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const act = btn.dataset.vAct;
        const vid = btn.dataset.vid;
        const v = ed.voices.find((x) => x.id === vid);
        if (!v) return;
        if (act === "play" && v.audio_url) {
          playTempAudio(v.audio_url);
        } else if (act === "del" && api()) {
          const r = await api().studio_delete_voice(vid);
          if (r && r.ok) {
            ed.voices = r.voices || [];
            renderVoiceLibrary();
            if (window.TikTokDownAvatar && window.TikTokDownAvatar.syncVoices) {
              window.TikTokDownAvatar.syncVoices(ed.voices);
            }
            toast("已删除音色");
          }
        }
      });
    });
  }

  function playTempAudio(url) {
    if (ed.refAudioEl) ed.refAudioEl.pause();
    ed.refAudioEl = new Audio(url);
    ed.refAudioEl.play().catch(() => {});
  }

  function fmtMbSize(mb) {
    const n = Number(mb) || 0;
    if (n <= 0) return "";
    return n >= 1000 ? `${(n / 1024).toFixed(1)}GB` : `${Math.round(n)}MB`;
  }

  function renderVoiceModelsUI(forceSelectId) {
    const sel = $("ed-tts-model-sel");
    if (!sel || !ed.voiceModels.length) return;
    const prev = forceSelectId || sel.value;

    // Group models cleanly by engine family (<optgroup>)
    const groupOrder = [];
    const grouped = new Map();
    ed.voiceModels.forEach((m) => {
      const g = m.group || "声音克隆模型";
      if (!grouped.has(g)) {
        grouped.set(g, []);
        groupOrder.push(g);
      }
      grouped.get(g).push(m);
    });

    sel.innerHTML = groupOrder
      .map((g) => {
        const opts = grouped
          .get(g)
          .map((m) => {
            const tag = m.kind.startsWith("api_")
              ? " [外部API]"
              : m.ready
                ? " [已就绪]"
                : ` [未部署 · ${fmtMbSize(m.size_mb)}]`;
            return `<option value="${esc(m.id)}">${esc(m.label)}${tag}</option>`;
          })
          .join("");
        return `<optgroup label="${esc(g)}">${opts}</optgroup>`;
      })
      .join("");

    if (prev && ed.voiceModels.some((m) => m.id === prev)) {
      sel.value = prev;
    } else {
      const readyPref =
        ed.voiceModels.find((m) => m.id === "gptsovits_v5turbo" && m.ready) ||
        ed.voiceModels.find((m) => m.id === "indextts_2_5" && m.ready) ||
        ed.voiceModels.find((m) => m.id === "qwen3_1_7b_base" && m.ready) ||
        ed.voiceModels.find((m) => m.id === "zipvoice_base" && m.ready) ||
        ed.voiceModels.find((m) => m.id === "zipvoice_distill_int8" && m.ready) ||
        ed.voiceModels.find((m) => m.ready) ||
        ed.voiceModels[0];
      if (readyPref) sel.value = readyPref.id;
    }
    const cur = ed.voiceModels.find((m) => m.id === sel.value);
    if (cur && (cur.ready || cur.kind.startsWith("api_"))) {
      ed.lastReadyVoiceModel = cur.id;
    }
    syncVoiceModelDetails();
  }

  function syncVoiceModelDetails() {
    const sel = $("ed-tts-model-sel");
    if (!sel) return;
    const m = ed.voiceModels.find((x) => x.id === sel.value) || ed.voiceModels[0];
    if (!m) return;
    const isApi = m.kind.startsWith("api_");
    const isOnnx = m.kind === "local_zipvoice" || m.kind === "local_pocket";
    const isGsv = m.kind === "managed_gptsovits";
    const isQwenCustom = m.kind === "managed_qwen3" && m.variant === "custom";
    const isQwenDesign = m.kind === "managed_qwen3" && m.variant === "design";
    const supportsInstruct = !!m.supports_instruct || m.id === "cosyvoice_api";
    const needsRef = m.needs_ref_voice !== false;

    $("ed-tts-model-desc").textContent = m.desc || "";
    const hwBadge = $("ed-tts-hw-badge");
    if (hwBadge) {
      const adv = m.advice || { level: "ok", badge: "已适配本机硬件" };
      hwBadge.textContent = m.ready && !isApi ? `已就绪 · ${adv.badge}` : adv.badge;
      hwBadge.className = `ai-hw-chip ${adv.level === "warn" ? "warn" : "ok"}`;
    }

    $("ed-local-tts-tune").hidden = !(isOnnx || isGsv);
    const cfgField = $("ed-cfg-field");
    if (cfgField) cfgField.hidden = !isOnnx;

    $("ed-qwen-speaker-box").hidden = !isQwenCustom;
    $("ed-qwen-design-box").hidden = !isQwenDesign;
    $("ed-instruct-box").hidden = !supportsInstruct;
    $("ed-api-opts-box").hidden = !isApi;

    const voiceSel = $("ed-tts-voice-sel");
    if (voiceSel) voiceSel.disabled = !needsRef;

    const dlBtn = $("ed-btn-dl-voice-model");
    if (dlBtn) {
      dlBtn.hidden = isApi || !!m.ready;
      dlBtn.disabled = false;
      dlBtn.textContent = `一键部署 (${fmtMbSize(m.size_mb)})`;
    }
    if (isApi) {
      const urlInp = $("ed-tts-api-url");
      if (urlInp && !urlInp.dataset.userEdited) urlInp.value = m.default_url || "";
      else if (urlInp && !urlInp.value) urlInp.value = m.default_url || "";
    } else if (isOnnx || isGsv) {
      $("ed-tts-steps").value = m.default_steps || 8;
      $("lbl-tts-steps").textContent = m.default_steps || 8;
      $("ed-tts-cfg").value = m.default_guidance ?? 1.0;
      $("lbl-tts-cfg").textContent = Number(m.default_guidance ?? 1.0).toFixed(2);
    }
  }

  function promptDeployVoiceModel(modelId, fallbackId) {
    if (!window.TikTokDownAI || !window.TikTokDownAI.openDeployModal) return;
    window.TikTokDownAI.openDeployModal("voice", modelId, {
      onSuccess: () => {
        ed.lastReadyVoiceModel = modelId;
        renderVoiceModelsUI(modelId);
      },
      onCancel: () => {
        const fb = fallbackId || ed.lastReadyVoiceModel || "zipvoice_distill_int8";
        if (ed.voiceModels.some((x) => x.id === fb)) {
          $("ed-tts-model-sel").value = fb;
        }
        syncVoiceModelDetails();
      },
    });
  }

  function collectTtsParams() {
    const mid = $("ed-tts-model-sel").value || "zipvoice_distill_int8";
    return {
      model_id: mid,
      speed: Number($("ed-tts-speed").value) || 1.0,
      num_steps: Number($("ed-tts-steps").value) || 8,
      guidance_scale: Number($("ed-tts-cfg").value) || 1.0,
      prosody_style: $("ed-tts-prosody").value || "auto",
      instruct_text: ($("ed-tts-instruct").value || "").trim(),
      speaker: ($("ed-qwen-speaker-sel") && $("ed-qwen-speaker-sel").value) || "Vivian",
      voice_design: ($("ed-qwen-design-inp") && $("ed-qwen-design-inp").value.trim()) || "",
      api_url: ($("ed-tts-api-url").value || "").trim(),
      api_key: ($("ed-tts-api-key").value || "").trim(),
    };
  }

  function selectVoiceClip(clipId) {
    ed.selectedClipId = clipId;
    ed.selectedTarget = "voice_clip";
    renderVoiceClipsList();
    syncSelectedClipInspector();
    const origBlk = $("ed-orig-audio-block");
    if (origBlk) origBlk.classList.remove("selected");
    document.querySelectorAll("[data-tl-cue]").forEach((el) => el.classList.remove("selected"));
    document.querySelectorAll("[data-tl-clip]").forEach((el) => {
      el.classList.toggle("selected", el.dataset.tlClip === clipId);
    });
  }

  function syncSelectedClipInspector() {
    const box = $("ed-clip-inspector");
    const clip = ed.voiceClips.find((c) => c.id === ed.selectedClipId);
    if (!clip) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    const dur = (ed.media && ed.media.duration) || 60;
    $("ed-sel-clip-title").textContent = `对齐：${clip.voice_name} (${clip.duration}s)`;
    $("ed-clip-offset").value = Number(clip.offset_sec || 0).toFixed(2);
    const rng = $("ed-clip-offset-range");
    rng.max = Math.max(10, Math.ceil(dur));
    rng.value = Number(clip.offset_sec || 0);
    $("ed-clip-speed").value = Number(clip.speed || 1.0);
    $("lbl-clip-spd").textContent = Number(clip.speed || 1.0).toFixed(2);
    $("ed-clip-vol").value = Math.round((clip.volume ?? 1.0) * 100);
    $("lbl-clip-vol").textContent = Math.round((clip.volume ?? 1.0) * 100);
  }

  function renderVoiceClipsList() {
    const box = $("ed-clips-list");
    if (!ed.voiceClips.length) {
      box.innerHTML = "";
      $("ed-clip-inspector").hidden = true;
      return;
    }
    box.innerHTML = ed.voiceClips
      .map((c) => {
        const act = c.id === ed.selectedClipId ? " active" : "";
        return `
        <div class="ed-clip-row${act}" data-clip-row="${esc(c.id)}">
          <div class="ed-voice-meta">
            <div class="ed-voice-name">🎙 ${esc(c.voice_name)} · 起点 ${fmtTc(c.offset_sec)} · ${c.duration}s</div>
            <div class="ed-voice-sub">${esc(c.text)}</div>
          </div>
          <button type="button" class="ed-mini-icon" data-clip-play="${esc(c.id)}" title="试听该配音">▶</button>
        </div>`;
      })
      .join("");

    box.querySelectorAll("[data-clip-row]").forEach((row) => {
      row.addEventListener("click", () => selectVoiceClip(row.dataset.clipRow));
    });
    box.querySelectorAll("[data-clip-play]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const c = ed.voiceClips.find((x) => x.id === btn.dataset.clipPlay);
        if (c && c.url) playTempAudio(c.url);
      });
    });
  }

  // =========================================================================
  // LOAD VIDEO INTO STUDIO
  // =========================================================================
  async function loadVideoIntoStudio(filepath) {
    if (!api() || !filepath) return;
    setFooter({ text: "正在加载视频素材与波形...", percent: 25, busy: true });
    const info = await api().studio_load_video(filepath);
    setIdleFooter();
    if (!info || !info.ok) {
      toast((info && info.error) || "加载视频失败");
      return;
    }

    ed.media = info;
    ed.sep = { vocalsPath: "", vocalsUrl: "", bgmPath: "", bgmUrl: "", vocalsPeaks: [], bgmPeaks: [] };
    ed.origAudioMode = "original";
    ed.origAudioVol = 1.0;
    ed.origAudioDetached = false;
    ed.origAudioRemoved = false;
    ed.origTrackMuted = false;
    ed.voiceTrackMuted = false;
    ed.subsHidden = false;
    ed.selectedTarget = null;
    ed.lastPlayingCueId = null;
    ed.voiceClips = [];
    ed.selectedClipId = null;
    $("ed-sep-stems").hidden = true;
    $("ed-lang-badge").hidden = true;
    document.querySelectorAll("[data-orig-mode]").forEach((b) => b.classList.toggle("active", b.dataset.origMode === "original"));
    $("ed-orig-vol").value = 100;
    $("lbl-orig-vol").textContent = "100";

    $("ed-media-chip").hidden = false;
    $("ed-media-name").textContent = info.name;
    $("ed-media-name").title = info.path;
    $("ed-media-spec").textContent = `${info.width}×${info.height} · ${fmtTc(info.duration)}`;

    const video = $("ed-video");
    const canvas = $("ed-sub-canvas");
    $("ed-stage-empty").hidden = true;
    video.hidden = false;
    canvas.hidden = false;
    $("ed-drag-hint").hidden = false;
    video.src = info.url;
    video.load();
    syncStemAudioSource();

    // Auto-load matching .srt if one already exists alongside the video
    if (info.existing_cues && info.existing_cues.length) {
      ed.cues = info.existing_cues;
      ed.selectedCueId = ed.cues[0].id;
      toast(`已载入素材并自动加载同目录 ${ed.cues.length} 条字幕`);
    } else {
      ed.cues = [];
      ed.selectedCueId = null;
      toast(`已载入视频：${info.name}`);
    }

    renderCueList();
    renderVoiceClipsList();
    renderTimeline();
    $("studio-media-modal").hidden = true;
  }

  async function openAddMediaModal() {
    $("studio-media-modal").hidden = false;
    const list = $("ed-recent-media-list");
    list.innerHTML = `<div style="font-size:12px;color:var(--ink-3);padding:8px;">正在读取最近下载的视频...</div>`;
    if (!api()) return;
    const r = await api().studio_list_recent_media();
    const items = (r && r.items) || [];
    if (!items.length) {
      list.innerHTML = `<div style="font-size:12px;color:var(--ink-3);padding:12px;text-align:center;">暂无最近下载的视频记录，请点击上方「选择电脑本地视频...」或先在「解析下载」下载视频</div>`;
      return;
    }
    list.innerHTML = items
      .map(
        (it) => `
      <div class="ed-recent-card" data-recent-path="${esc(it.filepath)}">
        <div class="ed-recent-thumb">
          ${it.thumb_data ? `<img src="${it.thumb_data}" alt="" />` : `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="5" width="18" height="14" rx="3"/><polygon points="10 9 15 12 10 15" fill="currentColor" stroke="none"/></svg>`}
        </div>
        <div class="ed-recent-info">
          <div class="ed-recent-title" title="${esc(it.filepath)}">${esc(it.title)}</div>
          <div class="ed-recent-sub">
            <span class="task-badge">${esc(it.quality_tag)}</span>
            <span>${esc(it.duration_str || "")}</span>
            <span>${esc(it.size_text || "")}</span>
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(it.name)}</span>
          </div>
        </div>
        <button type="button" class="neu-btn xs-btn">载入</button>
      </div>`
      )
      .join("");
    list.querySelectorAll("[data-recent-path]").forEach((card) => {
      card.addEventListener("click", () => loadVideoIntoStudio(card.dataset.recentPath));
    });
  }

  // =========================================================================
  // WIRING ALL STUDIO EVENTS
  // =========================================================================
  function wireStudio() {
    if (ed.initialized) return;
    ed.initialized = true;

    // Right inspector tabs
    document.querySelectorAll(".ed-rtab").forEach((btn) => {
      btn.addEventListener("click", () => switchRightTab(btn.dataset.etab));
    });

    // Track Speaker Mute & Subtitle Eye toggles
    $("ed-btn-mute-orig").addEventListener("click", () => {
      if (ed.origAudioRemoved) {
        toast("原音轨已被删除（可点击轨道上的「恢复原音」）");
        return;
      }
      ed.origTrackMuted = !ed.origTrackMuted;
      syncStemAudioSource();
      syncAudioTracksToVideo(false);
      renderTimeline();
      toast(ed.origTrackMuted ? "已关闭原音轨声音" : "已开启原音轨声音");
    });
    $("ed-btn-mute-voice").addEventListener("click", () => {
      ed.voiceTrackMuted = !ed.voiceTrackMuted;
      syncTrackMuteButtonsUI();
      syncAudioTracksToVideo(true);
      renderTimeline();
      toast(ed.voiceTrackMuted ? "已关闭配音轨声音" : "已开启配音轨声音");
    });
    $("ed-btn-hide-subs").addEventListener("click", () => {
      ed.subsHidden = !ed.subsHidden;
      syncTrackMuteButtonsUI();
      renderPreviewOverlay();
      toast(ed.subsHidden ? "已隐藏字幕显示" : "已显示字幕");
    });

    // Add Media modal triggers
    $("ed-btn-add-media").addEventListener("click", openAddMediaModal);
    $("ed-btn-empty-add").addEventListener("click", openAddMediaModal);
    $("btn-close-studio-media").addEventListener("click", () => ($("studio-media-modal").hidden = true));
    $("btn-cancel-studio-media").addEventListener("click", () => ($("studio-media-modal").hidden = true));
    $("studio-media-modal").addEventListener("click", (e) => {
      if (e.target.id === "studio-media-modal") $("studio-media-modal").hidden = true;
    });
    $("btn-studio-pick-local").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().studio_pick_video();
      if (r && r.ok) {
        $("studio-media-modal").hidden = true;
        // Already loaded via studio_load_video inside studio_pick_video!
        loadVideoIntoStudio(r.path);
      } else if (r && !r.cancelled && r.error) {
        toast(r.error);
      }
    });
    const doImportSrt = async () => {
      if (!api()) return;
      const r = await api().studio_import_srt();
      if (r && r.ok) {
        ed.cues = r.cues || [];
        ed.selectedCueId = ed.cues[0] ? ed.cues[0].id : null;
        renderCueList();
        renderTimeline();
        renderPreviewOverlay();
        $("studio-media-modal").hidden = true;
        toast(`已导入 ${ed.cues.length} 条字幕`);
      } else if (r && !r.cancelled && r.error) {
        toast(r.error);
      }
    };
    $("btn-studio-pick-srt").addEventListener("click", doImportSrt);
    $("ed-btn-import-srt").addEventListener("click", doImportSrt);

    // Video player events
    const video = $("ed-video");
    video.addEventListener("loadedmetadata", () => {
      if (ed.media && video.duration && !Number.isNaN(video.duration)) {
        ed.media.duration = video.duration;
      }
      syncOverlayCanvasSize();
      renderTimeline();
      updatePlayheadUI();
    });
    video.addEventListener("play", () => {
      setSvgVisible($("ed-icon-play"), false);
      setSvgVisible($("ed-icon-pause"), true);
      syncAudioTracksToVideo(true);
      startPreviewLoop();
    });
    video.addEventListener("pause", () => {
      setSvgVisible($("ed-icon-play"), true);
      setSvgVisible($("ed-icon-pause"), false);
      syncAudioTracksToVideo(false);
      renderPreviewOverlay();
    });
    video.addEventListener("ended", () => {
      setSvgVisible($("ed-icon-play"), true);
      setSvgVisible($("ed-icon-pause"), false);
      syncAudioTracksToVideo(false);
    });
    video.addEventListener("timeupdate", () => {
      highlightPlayingCueCard();
    });
    video.addEventListener("seeked", () => {
      updatePlayheadUI();
      renderPreviewOverlay();
      highlightPlayingCueCard();
      syncAudioTracksToVideo(true);
    });

    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(() => syncOverlayCanvasSize()).observe($("ed-stage-box"));
    }
    window.addEventListener("resize", () => {
      syncOverlayCanvasSize();
      renderTimeline();
    });

    // Direct mouse drag on subtitle preview canvas to reposition X/Y!
    const subCanvas = $("ed-sub-canvas");
    subCanvas.addEventListener("mousedown", (e) => {
      if (!ed.media) return;
      const rect = subCanvas.getBoundingClientRect();
      const st = currentEditableStyle();
      ed.draggingCanvas = true;
      subCanvas.classList.add("dragging");
      ed.dragStart = { x: e.clientX, y: e.clientY, px: st.posX, py: st.posY, w: rect.width, h: rect.height };
    });
    window.addEventListener("mousemove", (e) => {
      if (!ed.draggingCanvas || !ed.dragStart) return;
      const dxPct = ((e.clientX - ed.dragStart.x) / Math.max(1, ed.dragStart.w)) * 100;
      const dyPct = ((e.clientY - ed.dragStart.y) / Math.max(1, ed.dragStart.h)) * 100;
      let nx = Math.max(5, Math.min(95, ed.dragStart.px + dxPct));
      let ny = Math.max(5, Math.min(95, ed.dragStart.py + dyPct));
      if (Math.abs(nx - 50) < 1.5) nx = 50; // Soft center snap!
      applyStyleChange((st) => {
        st.posX = Math.round(nx * 2) / 2;
        st.posY = Math.round(ny * 2) / 2;
      });
    });
    window.addEventListener("mouseup", () => {
      if (!ed.draggingCanvas) return;
      ed.draggingCanvas = false;
      subCanvas.classList.remove("dragging");
      renderPreviewOverlay();
    });

    // Transport buttons
    $("ed-btn-play").addEventListener("click", () => {
      if (!ed.media) return;
      if (video.paused) video.play().catch(() => {});
      else video.pause();
    });
    $("ed-btn-prev-cue").addEventListener("click", () => {
      if (!ed.cues.length) return;
      const nowMs = Math.round((video.currentTime || 0) * 1000);
      const prev = [...ed.cues].reverse().find((c) => c.start_ms < nowMs - 200) || ed.cues[0];
      selectCue(prev.id, true);
    });
    $("ed-btn-next-cue").addEventListener("click", () => {
      if (!ed.cues.length) return;
      const nowMs = Math.round((video.currentTime || 0) * 1000);
      const nxt = ed.cues.find((c) => c.start_ms > nowMs + 100) || ed.cues[ed.cues.length - 1];
      selectCue(nxt.id, true);
    });

    // Timeline ruler scrub
    const ruler = $("ed-tl-ruler");
    ruler.addEventListener("mousedown", (e) => {
      seekToClientX(e.clientX);
      const onMove = (ev) => seekToClientX(ev.clientX);
      const onUp = () => {
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });

    $("ed-btn-zoom-in").addEventListener("click", () => {
      ed.zoom = Math.min(4, Math.round((ed.zoom + 0.4) * 10) / 10);
      $("ed-zoom-lbl").textContent = `${Math.round(ed.zoom * 100)}%`;
      renderTimeline();
    });
    $("ed-btn-zoom-out").addEventListener("click", () => {
      ed.zoom = Math.max(1, Math.round((ed.zoom - 0.4) * 10) / 10);
      $("ed-zoom-lbl").textContent = `${Math.round(ed.zoom * 100)}%`;
      renderTimeline();
    });

    // Add & split cues
    const insertCueAt = (ms) => {
      const nextId = (ed.cues.reduce((m, c) => Math.max(m, c.id), 0)) + 1;
      const durMs = Math.round(((ed.media && ed.media.duration) || 30) * 1000);
      const s = Math.max(0, Math.min(durMs - 300, ms));
      const e = Math.min(durMs, s + 2200);
      ed.cues.push({ id: nextId, start_ms: s, end_ms: e, text: "新字幕内容" });
      ed.selectedCueId = nextId;
      renderCueList();
      renderTimeline();
      renderPreviewOverlay();
    };
    $("ed-btn-add-cue-here").addEventListener("click", () => insertCueAt(Math.round((video.currentTime || 0) * 1000)));
    $("ed-btn-new-cue").addEventListener("click", () => {
      const last = ed.cues[ed.cues.length - 1];
      insertCueAt(last ? last.end_ms + 100 : Math.round((video.currentTime || 0) * 1000));
    });
    $("ed-btn-split-cue").addEventListener("click", () => {
      const nowMs = Math.round((video.currentTime || 0) * 1000);
      const cue = getActiveCueAt(nowMs) || ed.cues.find((c) => c.id === ed.selectedCueId);
      if (!cue) { toast("请先将播放头定位到需要拆分的字幕内"); return; }
      const splitMs = (nowMs > cue.start_ms + 180 && nowMs < cue.end_ms - 180)
        ? nowMs
        : Math.round((cue.start_ms + cue.end_ms) / 2);
      const mid = Math.max(1, Math.floor(cue.text.length / 2));
      const nextId = (ed.cues.reduce((m, c) => Math.max(m, c.id), 0)) + 1;
      const origEnd = cue.end_ms;
      const rightText = cue.text.slice(mid).trim() || cue.text;
      cue.text = cue.text.slice(0, mid).trim() || cue.text;
      cue.end_ms = splitMs;
      ed.cues.push({ id: nextId, start_ms: splitMs, end_ms: origEnd, text: rightText });
      renderCueList();
      renderTimeline();
      renderPreviewOverlay();
      toast("已将字幕拆分为两段");
    });
    $("ed-btn-clear-cues").addEventListener("click", () => {
      ed.cues = [];
      ed.selectedCueId = null;
      renderCueList();
      renderTimeline();
      renderPreviewOverlay();
    });

    // Find & Replace typos
    $("ed-btn-toggle-find").addEventListener("click", () => ($("ed-find-drawer").hidden = !$("ed-find-drawer").hidden));
    $("ed-btn-do-replace").addEventListener("click", () => {
      const find = $("ed-find-inp").value;
      const rep = $("ed-replace-inp").value;
      if (!find) return;
      let cnt = 0;
      ed.cues.forEach((c) => {
        if (c.text.includes(find)) {
          c.text = c.text.split(find).join(rep);
          cnt++;
        }
      });
      renderCueList();
      renderTimeline();
      renderPreviewOverlay();
      toast(cnt ? `已批量修正 ${cnt} 条字幕` : "未找到匹配文本");
    });

    // Translate cues in editor
    $("ed-btn-toggle-tr").addEventListener("click", () => ($("ed-tr-drawer").hidden = !$("ed-tr-drawer").hidden));
    $("ed-btn-do-translate").addEventListener("click", async () => {
      if (!api() || !ed.cues.length) { toast("请先识别或添加字幕"); return; }
      const r = await api().studio_translate_cues(ed.cues, $("ed-tr-lang").value, $("ed-tr-mode").value);
      if (r && r.ok) toast("正在翻译字幕...");
      else toast((r && r.error) || "翻译失败");
    });

    // Auto Language Detection + Recognize & Align
    $("ed-btn-detect-lang").addEventListener("click", async () => {
      if (!api() || !ed.media) { toast("请先添加视频素材"); return; }
      const r = await api().studio_detect_language(ed.media.path);
      if (r && r.ok) toast("正在自动检测人声语言...");
      else toast((r && r.error) || "检测失败");
    });
    $("ed-btn-asr").addEventListener("click", async () => {
      if (!api() || !ed.media) { toast("请先添加视频素材"); return; }
      if (window.__ensureFfmpegReady && !window.__ensureFfmpegReady("「开始识别字幕」需要 FFmpeg 提取视频音轨供 Whisper 识别。")) return;
      const lang = $("ed-lang-select").value || "auto";
      const r = await api().studio_recognize_subtitles(ed.media.path, lang, "");
      if (r && r.ok) toast("开始本地 AI 识别并自动对齐时间线...");
      else toast((r && r.error) || "启动识别失败");
    });

    // Export SRT
    $("ed-btn-export-srt").addEventListener("click", async () => {
      if (!api() || !ed.cues.length) { toast("当前没有可导出的字幕"); return; }
      const stem = ed.media ? ed.media.name.replace(/\.[^.]+$/, "") : "subtitle";
      const r = await api().studio_export_srt(ed.cues, stem);
      if (r && r.ok) {
        toast(`已导出 ${r.cue_count} 条字幕 (.srt)`);
        api().reveal_file(r.output_path, "");
      } else {
        toast((r && r.error) || "导出失败");
      }
    });

    // --- Wire ALL 17 Style Controls ---
    $("st-per-cue-mode").addEventListener("change", (e) => {
      ed.perCueStyleMode = e.target.checked;
      syncStyleControlsToUI();
    });
    document.querySelectorAll("[data-st-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = STYLE_PRESETS[btn.dataset.stPreset];
        if (!p) return;
        applyStyleChange((st) => Object.assign(st, p));
        toast(`已套用「${btn.textContent}」字幕风格`);
      });
    });
    $("ed-btn-reset-style").addEventListener("click", () => {
      applyStyleChange((st) => Object.assign(st, DEFAULT_STYLE));
      toast("已恢复默认字幕样式");
    });

    const bindVal = (id, key, parseFn = Number) => {
      const el = $(id);
      if (!el) return;
      const fn = () => applyStyleChange((st) => { st[key] = parseFn(el.value); });
      el.addEventListener("input", fn);
      el.addEventListener("change", fn);
    };
    const bindChk = (id, key) => {
      const el = $(id);
      if (!el) return;
      el.addEventListener("change", () => applyStyleChange((st) => { st[key] = el.checked; }));
    };

    bindVal("st-font", "font", String);
    bindVal("st-size", "size", Number);
    bindVal("st-color", "color", String);
    bindVal("st-letter-spacing", "letterSpacing", Number);
    bindVal("st-line-height", "lineHeight", Number);
    bindVal("st-pos-x", "posX", Number);
    bindVal("st-pos-y", "posY", Number);
    bindVal("st-rotation", "rotation", Number);
    bindVal("st-opacity", "opacity", Number);
    bindChk("st-curve-on", "curveOn");
    $("st-curve-angle").addEventListener("input", (e) => {
      const val = Number(e.target.value);
      applyStyleChange((st) => {
        st.curveAngle = val;
        if (Math.abs(val) >= 2 && !st.curveOn) st.curveOn = true;
      });
    });
    bindChk("st-stroke-on", "strokeOn");
    bindVal("st-stroke-color", "strokeColor", String);
    bindVal("st-stroke-width", "strokeWidth", Number);
    bindChk("st-bg-on", "bgOn");
    bindVal("st-bg-color", "bgColor", String);
    bindVal("st-bg-opacity", "bgOpacity", Number);
    bindVal("st-bg-radius", "bgRadius", Number);
    bindVal("st-bg-pad", "bgPad", Number);
    bindChk("st-glow-on", "glowOn");
    bindVal("st-glow-color", "glowColor", String);
    bindVal("st-glow-blur", "glowBlur", Number);
    bindChk("st-shadow-on", "shadowOn");
    bindVal("st-shadow-color", "shadowColor", String);
    bindVal("st-shadow-blur", "shadowBlur", Number);
    bindVal("st-shadow-opacity", "shadowOpacity", Number);
    bindVal("st-shadow-x", "shadowX", Number);
    bindVal("st-shadow-y", "shadowY", Number);

    // Bold / Italic / Underline / Align / Scale Lock / Position presets / Color Swatches
    $("st-bold").addEventListener("click", () => applyStyleChange((st) => { st.bold = !st.bold; }));
    $("st-italic").addEventListener("click", () => applyStyleChange((st) => { st.italic = !st.italic; }));
    $("st-underline").addEventListener("click", () => applyStyleChange((st) => { st.underline = !st.underline; }));
    document.querySelectorAll("[data-st-align]").forEach((b) => {
      b.addEventListener("click", () => applyStyleChange((st) => { st.align = b.dataset.stAlign; }));
    });
    $("st-lock-scale").addEventListener("change", (e) => {
      applyStyleChange((st) => {
        st.lockScale = e.target.checked;
        if (st.lockScale) st.scaleY = st.scaleX;
      });
    });
    $("st-scale-x").addEventListener("input", (e) => {
      const v = Number(e.target.value);
      applyStyleChange((st) => {
        st.scaleX = v;
        if (st.lockScale) st.scaleY = v;
      });
    });
    $("st-scale-y").addEventListener("input", (e) => {
      const v = Number(e.target.value);
      applyStyleChange((st) => {
        st.scaleY = v;
        if (st.lockScale) st.scaleX = v;
      });
    });
    document.querySelectorAll("[data-st-pos]").forEach((b) => {
      b.addEventListener("click", () => {
        const [x, y] = b.dataset.stPos.split(",").map(Number);
        applyStyleChange((st) => { st.posX = x; st.posY = y; });
      });
    });
    document.querySelectorAll("[data-ed-swatch]").forEach((grp) => {
      grp.querySelectorAll(".swatch").forEach((sw) => {
        sw.addEventListener("click", () => applyStyleChange((st) => { st.color = sw.dataset.hex; }));
      });
    });

    // --- Wire Audio Separation ---
    // Top toolbar 「分离原音频」 detaches original video audio onto the bottom-left 原音轨 (NOT saving to disk!)
    $("ed-btn-quick-extract").addEventListener("click", () => {
      if (!ed.media) { toast("请先添加视频素材"); return; }
      if (!ed.media.has_audio) { toast("该视频本身不含音轨"); return; }
      ed.origAudioDetached = true;
      ed.origAudioRemoved = false;
      ed.selectedTarget = "orig_audio";
      if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
      syncStemAudioSource();
      renderTimeline();
      toast("已将原视频音频分离至下方原音轨（选中后按 Del 键可删除音频仅保留画面）");
    });

    const doExtractOrig = async (fmt) => {
      if (!api() || !ed.media) { toast("请先添加视频素材"); return; }
      setFooter({ text: `正在导出原视频音频 (${fmt.toUpperCase()})...`, percent: 40, busy: true });
      const r = await api().studio_extract_audio(ed.media.path, fmt);
      setIdleFooter();
      if (r && r.ok) {
        toast(`原视频音频已导出 (${fmt.toUpperCase()})`);
        api().reveal_file(r.output_path, "");
      } else {
        toast((r && r.error) || "导出音频失败");
      }
    };
    $("ed-btn-sep-mp3").addEventListener("click", () => doExtractOrig("mp3"));
    $("ed-btn-sep-wav").addEventListener("click", () => doExtractOrig("wav"));

    $("ed-btn-sep-uvr").addEventListener("click", async () => {
      if (!api() || !ed.media) { toast("请先添加视频素材"); return; }
      if (window.__ensureFfmpegReady && !window.__ensureFfmpegReady("「UVR 人声与伴奏分离」需要 FFmpeg 解码音轨。")) return;
      const r = await api().studio_separate_vocals(ed.media.path);
      if (r && r.ok) toast("开始 AI 分离人声与伴奏，进度见底部状态栏...");
      else toast((r && r.error) || "启动分离失败");
    });

    $("ed-btn-save-vocals").addEventListener("click", async () => {
      if (!api() || !ed.sep.vocalsPath) return;
      const stem = ed.media ? ed.media.name.replace(/\.[^.]+$/, "") : "audio";
      const r = await api().studio_export_stem(ed.sep.vocalsPath, stem, "纯人声");
      if (r && r.ok) { toast("已保存纯人声 WAV"); api().reveal_file(r.output_path, ""); }
    });
    $("ed-btn-save-bgm").addEventListener("click", async () => {
      if (!api() || !ed.sep.bgmPath) return;
      const stem = ed.media ? ed.media.name.replace(/\.[^.]+$/, "") : "audio";
      const r = await api().studio_export_stem(ed.sep.bgmPath, stem, "纯伴奏");
      if (r && r.ok) { toast("已保存纯伴奏 WAV"); api().reveal_file(r.output_path, ""); }
    });
    $("ed-btn-clone-from-vocals").addEventListener("click", async () => {
      if (!api() || !ed.sep.vocalsPath) return;
      const r = await api().studio_prepare_voice_sample(ed.sep.vocalsPath, 0, 12);
      if (r && r.ok) toast("正在分析分离人声并准备克隆音色...");
    });

    document.querySelectorAll("[data-orig-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const m = btn.dataset.origMode;
        if ((m === "bgm" || m === "vocals") && !ed.sep.bgmUrl) {
          toast("请先点击「AI 分离人声 + 伴奏」后再切换该音轨");
          return;
        }
        ed.origAudioMode = m;
        document.querySelectorAll("[data-orig-mode]").forEach((b) => b.classList.toggle("active", b.dataset.origMode === m));
        syncStemAudioSource();
        syncAudioTracksToVideo(true);
        renderTimeline();
      });
    });
    $("ed-orig-vol").addEventListener("input", (e) => {
      ed.origAudioVol = Number(e.target.value) / 100;
      $("lbl-orig-vol").textContent = e.target.value;
      syncStemAudioSource();
      renderTimeline();
    });

    // --- Wire Voice Cloning & Saved Voice Library ---
    $("ed-btn-upload-voice").addEventListener("click", async () => {
      if (!api()) return;
      const p = await api().studio_pick_voice_sample();
      if (p && p.ok) {
        toast("正在提取参考人声并自动识别参考文字...");
        await api().studio_prepare_voice_sample(p.path, 0, 12);
      }
    });
    $("ed-btn-sample-from-video").addEventListener("click", async () => {
      if (!api() || !ed.media) { toast("请先添加视频素材"); return; }
      const src = ed.sep.vocalsPath || ed.media.path;
      const curSec = Math.max(0, ($("ed-video").currentTime || 0));
      toast("正在从当前位置截取最多 12 秒参考人声...");
      await api().studio_prepare_voice_sample(src, curSec, 12);
    });
    $("ed-btn-play-ref").addEventListener("click", () => {
      if (ed.pendingRef && ed.pendingRef.audio_url) playTempAudio(ed.pendingRef.audio_url);
    });
    $("ed-btn-save-voice").addEventListener("click", async () => {
      if (!api() || !ed.pendingRef) return;
      const name = $("ed-voice-name-inp").value.trim() || `${ed.pendingRef.source_name || "音色"}`;
      const ptxt = $("ed-ref-text").value.trim();
      const r = await api().studio_save_voice(name, ed.pendingRef.wav_path, ptxt, ed.pendingRef.language || "zh");
      if (r && r.ok) {
        ed.voices = r.voices || [];
        ed.pendingRef = null;
        $("ed-voice-stage").hidden = true;
        renderVoiceLibrary();
        if (r.voice) $("ed-tts-voice-sel").value = r.voice.id;
        renderVoiceLibrary();
        if (window.TikTokDownAvatar && window.TikTokDownAvatar.syncVoices) {
          window.TikTokDownAvatar.syncVoices(ed.voices);
        }
        toast(`已保存音色「${r.voice.name}」，现在可输入文字生成配音`);
      } else {
        toast((r && r.error) || "保存音色失败");
      }
    });

    // --- Wire High-Precision Voice Models & Auto-Deploy Popup ---
    $("ed-tts-model-sel").addEventListener("change", () => {
      const mid = $("ed-tts-model-sel").value;
      const m = ed.voiceModels.find((x) => x.id === mid);
      const urlInp = $("ed-tts-api-url");
      if (urlInp && m && m.default_url) urlInp.value = m.default_url;
      syncVoiceModelDetails();
      if (m && !m.kind.startsWith("api_") && !m.ready) {
        promptDeployVoiceModel(m.id, ed.lastReadyVoiceModel || "zipvoice_distill_int8");
      } else if (m) {
        ed.lastReadyVoiceModel = m.id;
      }
    });
    $("ed-tts-steps").addEventListener("input", (e) => { $("lbl-tts-steps").textContent = e.target.value; });
    $("ed-tts-cfg").addEventListener("input", (e) => { $("lbl-tts-cfg").textContent = Number(e.target.value).toFixed(2); });
    $("ed-btn-dl-voice-model").addEventListener("click", () => {
      const mid = $("ed-tts-model-sel").value;
      if (mid) promptDeployVoiceModel(mid, ed.lastReadyVoiceModel || "zipvoice_distill_int8");
    });
    if ($("ed-btn-open-ai-settings")) {
      $("ed-btn-open-ai-settings").addEventListener("click", () => {
        if (window.TikTokDownAI) window.TikTokDownAI.openAiSettings();
      });
    }

    // --- Wire Speech Synthesis & Audio-Video Alignment ---
    $("ed-tts-voice-sel").addEventListener("change", renderVoiceLibrary);
    $("ed-tts-speed").addEventListener("input", (e) => {
      $("lbl-tts-speed").textContent = Number(e.target.value).toFixed(2);
    });
    $("ed-btn-fill-from-subs").addEventListener("click", () => {
      if (!ed.cues.length) { toast("当前字幕列表为空"); return; }
      $("ed-tts-text").value = ed.cues.map((c) => c.text.trim()).filter(Boolean).join("。");
    });
    $("ed-btn-gen-tts").addEventListener("click", async () => {
      if (!api()) return;
      const params = collectTtsParams();
      const spec = ed.voiceModels.find((m) => m.id === params.model_id);
      if (spec && !spec.kind.startsWith("api_") && !spec.ready) {
        promptDeployVoiceModel(spec.id, ed.lastReadyVoiceModel || "zipvoice_distill_int8");
        return;
      }
      const needsRef = !spec || spec.needs_ref_voice !== false;
      const vid = $("ed-tts-voice-sel").value;
      const txt = $("ed-tts-text").value.trim();
      if (needsRef && !vid) { toast("请先上传参考语音并保存一个音色"); return; }
      if (!txt) { toast("请输入想生成的配音文字"); return; }
      const off = ed.media ? Math.max(0, $("ed-video").currentTime || 0) : 0;
      const r = await api().studio_synthesize_speech({
        voice_id: vid,
        text: txt,
        offset_sec: off,
        ...params,
      });
      if (r && r.ok) toast("正在用所选精度模型生成配音，请看底部进度...");
      else toast((r && r.error) || "生成失败");
    });
    $("ed-btn-gen-batch-tts").addEventListener("click", async () => {
      if (!api()) return;
      const params = collectTtsParams();
      const spec = ed.voiceModels.find((m) => m.id === params.model_id);
      if (spec && !spec.kind.startsWith("api_") && !spec.ready) {
        promptDeployVoiceModel(spec.id, ed.lastReadyVoiceModel || "zipvoice_distill_int8");
        return;
      }
      const needsRef = !spec || spec.needs_ref_voice !== false;
      const vid = $("ed-tts-voice-sel").value;
      if (needsRef && !vid) { toast("请先保存一个克隆音色"); return; }
      if (!ed.cues.length) { toast("请先识别或添加字幕后再批量生成对齐配音"); return; }
      const r = await api().studio_synthesize_subtitles({
        voice_id: vid,
        cues: ed.cues,
        auto_fit_timing: true,
        ...params,
      });
      if (r && r.ok) toast("正在按字幕时间线批量生成配音...");
      else toast((r && r.error) || "启动批量配音失败");
    });

    // Selected voice clip alignment inspector
    const updateSelClip = (fn) => {
      const clip = ed.voiceClips.find((c) => c.id === ed.selectedClipId);
      if (!clip) return;
      fn(clip);
      syncSelectedClipInspector();
      renderVoiceClipsList();
      renderTimeline();
      syncAudioTracksToVideo(true);
    };
    $("ed-clip-offset").addEventListener("input", (e) => updateSelClip((c) => { c.offset_sec = Math.max(0, Number(e.target.value) || 0); }));
    $("ed-clip-offset-range").addEventListener("input", (e) => updateSelClip((c) => { c.offset_sec = Math.max(0, Number(e.target.value) || 0); }));
    $("ed-clip-speed").addEventListener("input", (e) => updateSelClip((c) => { c.speed = Number(e.target.value) || 1.0; }));
    $("ed-clip-vol").addEventListener("input", (e) => updateSelClip((c) => { c.volume = Number(e.target.value) / 100; }));
    $("ed-btn-clip-align-here").addEventListener("click", () => {
      const cur = Math.round(($("ed-video").currentTime || 0) * 100) / 100;
      updateSelClip((c) => { c.offset_sec = cur; });
      toast(`配音起点已对齐到 ${fmtTc(cur)}`);
    });
    $("ed-btn-clip-fit-vid").addEventListener("click", () => {
      if (!ed.media) return;
      updateSelClip((c) => {
        const remain = Math.max(0.5, ed.media.duration - (c.offset_sec || 0));
        c.speed = Math.round(Math.max(0.6, Math.min(1.6, c.duration / remain)) * 100) / 100;
      });
      toast("已自动调整语速匹配视频剩余时长");
    });
    $("ed-btn-clip-export").addEventListener("click", async () => {
      const clip = ed.voiceClips.find((c) => c.id === ed.selectedClipId);
      if (!clip || !api()) return;
      const r = await api().studio_export_audio_clip(clip.path, clip.voice_name || "克隆配音");
      if (r && r.ok) { toast("配音 WAV 已保存"); api().reveal_file(r.output_path, ""); }
    });
    $("ed-btn-clip-del").addEventListener("click", () => {
      const idx = ed.voiceClips.findIndex((c) => c.id === ed.selectedClipId);
      if (idx < 0) return;
      ed.voiceClips.splice(idx, 1);
      ed.selectedClipId = ed.voiceClips[0] ? ed.voiceClips[0].id : null;
      renderVoiceClipsList();
      syncSelectedClipInspector();
      renderTimeline();
      syncAudioTracksToVideo(true);
    });

    // --- Export Complete Final Video ---
    $("ed-btn-export-video").addEventListener("click", async () => {
      if (!api() || !ed.media) { toast("请先添加视频素材"); return; }
      if (window.__ensureFfmpegReady && !window.__ensureFfmpegReady("「字幕编辑 · 导出成品视频」需要 FFmpeg 音视频引擎来合成画面、字幕与多音轨。")) return;
      const btn = $("ed-btn-export-video");
      btn.disabled = true;
      try {
        setFooter({ text: "正在渲染高清透明字幕图层...", percent: 8, busy: true });
        await new Promise((r) => setTimeout(r, 30));

        const overlays = [];
        if (!ed.subsHidden) {
          for (const c of ed.cues) {
            if (!c.text || !c.text.trim()) continue;
            const png_b64 = renderCueToExportPng(c);
            if (png_b64) {
              overlays.push({ start_ms: c.start_ms, end_ms: c.end_ms, png_b64 });
            }
          }
        }

        const effectiveOrigMode = isOrigEffectivelyMuted() ? "mute" : ed.origAudioMode;
        const origPath =
          effectiveOrigMode === "bgm"
            ? ed.sep.bgmPath
            : effectiveOrigMode === "vocals"
              ? ed.sep.vocalsPath
              : "";
        const exportVoiceClips = ed.voiceTrackMuted
          ? []
          : ed.voiceClips.map((c) => ({
              path: c.path,
              offset_sec: c.offset_sec,
              speed: c.speed,
              volume: c.volume,
            }));

        const r = await api().studio_export_video({
          video_path: ed.media.path,
          subtitle_overlays: overlays,
          cues: ed.subsHidden ? [] : ed.cues,
          export_srt: !ed.subsHidden,
          orig_audio_mode: effectiveOrigMode,
          orig_audio_path: origPath,
          orig_audio_volume: ed.origAudioVol,
          voice_clips: exportVoiceClips,
        });
        if (!r || !r.ok) {
          btn.disabled = false;
          setIdleFooter();
          toast((r && r.error) || "启动视频合成失败");
        }
      } catch (err) {
        btn.disabled = false;
        setIdleFooter();
        toast(`导出异常：${err}`);
      }
    });

    // Keyboard shortcuts when inside editor view (not typing in input/textarea)
    document.addEventListener("keydown", (e) => {
      if (!$("view-editor").classList.contains("active")) return;
      const tag = (document.activeElement && document.activeElement.tagName || "").toUpperCase();
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;

      if (e.code === "Space") {
        if (!ed.media) return;
        e.preventDefault();
        if (video.paused) video.play().catch(() => {});
        else video.pause();
        return;
      }

      if (e.key === "Delete" || e.key === "Backspace") {
        if (ed.selectedTarget === "orig_audio" && ed.origAudioDetached && !ed.origAudioRemoved) {
          e.preventDefault();
          ed.origAudioRemoved = true;
          ed.selectedTarget = null;
          syncStemAudioSource();
          syncAudioTracksToVideo(true);
          renderTimeline();
          toast("已删除原音轨，仅保留视频画面（可在原音轨点击恢复）");
        } else if (ed.selectedTarget === "cue" || (ed.selectedTarget === null && ed.selectedCueId)) {
          if (deleteSelectedCue()) {
            e.preventDefault();
            toast("已删除选中的字幕片段");
          }
        } else if (ed.selectedTarget === "voice_clip") {
          if (deleteSelectedVoiceClip()) {
            e.preventDefault();
            toast("已删除选中的配音片段");
          }
        }
      }
    });

    syncStyleControlsToUI();
  }

  // =========================================================================
  // PUBLIC HOOKS FOR APP.JS
  // =========================================================================
  window.TikTokDownStudio = {
    init(data) {
      wireStudio();
      ed.fonts = data.subtitle_fonts || [];
      ed.translateTargets = data.translate_targets || [];
      ed.voices = data.voices || [];
      ed.voiceModels = data.voice_models || [];
      ed.prosodyStyles = data.prosody_styles || [];
      ed.qwen3Speakers = data.qwen3_speakers || [];
      ed.hardware = data.hardware || null;

      if (ed.fonts.length) {
        $("st-font").innerHTML = ed.fonts.map((f) => `<option value="${esc(f.id)}">${esc(f.label)}</option>`).join("");
      }
      if (ed.translateTargets.length) {
        $("ed-tr-lang").innerHTML = ed.translateTargets.map((t) => `<option value="${esc(t.code)}">${esc(t.label)}</option>`).join("");
      }
      if (data.whisper_langs && data.whisper_langs.length) {
        $("ed-lang-select").innerHTML = data.whisper_langs.map((l) => `<option value="${esc(l.code)}">${esc(l.label)}</option>`).join("");
      }
      if (ed.prosodyStyles.length) {
        $("ed-tts-prosody").innerHTML = ed.prosodyStyles.map((p) => `<option value="${esc(p.id)}">${esc(p.label)}</option>`).join("");
      }
      if (ed.qwen3Speakers.length && $("ed-qwen-speaker-sel")) {
        $("ed-qwen-speaker-sel").innerHTML = ed.qwen3Speakers
          .map((s) => `<option value="${esc(s.id)}">${esc(s.label)}</option>`)
          .join("");
      }
      renderVoiceModelsUI();
      syncStyleControlsToUI();
      renderVoiceLibrary();
      renderTimeline();
    },

    syncCatalogs(data) {
      if (data && data.hardware) ed.hardware = data.hardware;
      if (data && data.voice_models && data.voice_models.length) {
        ed.voiceModels = data.voice_models;
        renderVoiceModelsUI();
      }
    },

    syncVoices(voices) {
      ed.voices = voices || [];
      renderVoiceLibrary();
    },

    onTabActivated() {
      setTimeout(() => {
        syncOverlayCanvasSize();
        renderTimeline();
        renderPreviewOverlay();
      }, 40);
    },

    openVideo(filepath) {
      if (window.__appSwitchTab) window.__appSwitchTab("editor");
      loadVideoIntoStudio(filepath);
    },

    handleEvent(name, payload) {
      if (name === "studio_progress" || name === "studio_export_progress") {
        setFooter({ text: (payload && payload.message) || "处理中...", percent: payload ? payload.percent : null, busy: true });
        return true;
      }
      if (name === "studio_lang_detected") {
        setIdleFooter();
        if (payload && payload.ok) {
          const pct = Math.round((payload.probability || 0) * 100);
          const badge = $("ed-lang-badge");
          badge.textContent = `检测到：${payload.label} ${pct}%`;
          badge.hidden = false;
          const sel = $("ed-lang-select");
          if ([...sel.options].some((o) => o.value === payload.language)) sel.value = payload.language;
          toast(`自动检测到人声语言：${payload.label}（置信度 ${pct}%）`);
        } else {
          toast((payload && payload.error) || "自动检测语言失败");
        }
        return true;
      }
      if (name === "studio_asr_done") {
        setIdleFooter();
        if (payload && payload.ok) {
          ed.cues = payload.cues || [];
          ed.selectedCueId = ed.cues[0] ? ed.cues[0].id : null;
          if (payload.language_label) {
            const badge = $("ed-lang-badge");
            badge.textContent = `${payload.language_label} · ${ed.cues.length} 条`;
            badge.hidden = false;
          }
          renderCueList();
          renderTimeline();
          renderPreviewOverlay();
          toast(`语音识别完成，已自动对齐 ${ed.cues.length} 条字幕到视频时间线`);
        } else {
          toast((payload && payload.error) || "字幕识别失败");
        }
        return true;
      }
      if (name === "studio_translate_done") {
        setIdleFooter();
        if (payload && payload.ok) {
          ed.cues = payload.cues || ed.cues;
          renderCueList();
          renderTimeline();
          renderPreviewOverlay();
          $("ed-tr-drawer").hidden = true;
          toast(`已翻译 ${ed.cues.length} 条字幕`);
        } else {
          toast((payload && payload.error) || "翻译失败");
        }
        return true;
      }
      if (name === "studio_separate_done") {
        setIdleFooter();
        if (payload && payload.ok) {
          ed.sep = {
            vocalsPath: payload.vocals_path,
            vocalsUrl: payload.vocals_url,
            bgmPath: payload.bgm_path,
            bgmUrl: payload.bgm_url,
            vocalsPeaks: payload.vocals_peaks || [],
            bgmPeaks: payload.bgm_peaks || [],
          };
          $("ed-sep-stems").hidden = false;
          renderTimeline();
          toast("AI 人声与伴奏分离完成！可切换「仅伴奏」搭配克隆配音");
        } else {
          toast((payload && payload.error) || "AI 分离失败");
        }
        return true;
      }
      if (name === "studio_voice_ref_ready") {
        setIdleFooter();
        if (payload && payload.ok) {
          ed.pendingRef = payload;
          $("ed-voice-stage").hidden = false;
          $("ed-ref-info").textContent = `参考语音已就绪（${payload.duration}s · ${payload.language}）`;
          $("ed-ref-text").value = payload.prompt_text || "";
          $("ed-voice-name-inp").value = payload.source_name ? `${payload.source_name} 音色` : "";
          toast("参考语音处理完成，请确认文字后点击「保存音色」");
        } else {
          toast((payload && payload.error) || "参考语音处理失败");
        }
        return true;
      }
      if (name === "studio_model_downloaded") {
        setIdleFooter();
        const dlBtn = $("ed-btn-dl-voice-model");
        if (dlBtn) dlBtn.disabled = false;
        if (payload && payload.ok) {
          if (payload.voice_models) ed.voiceModels = payload.voice_models;
          renderVoiceModelsUI();
          toast("高精度声音克隆模型已下载就绪，现在可直接合成！");
        } else {
          syncVoiceModelDetails();
          toast((payload && payload.error) || "模型下载失败");
        }
        return true;
      }
      if (name === "studio_tts_done") {
        setIdleFooter();
        if (payload && payload.voice_models) {
          ed.voiceModels = payload.voice_models;
          renderVoiceModelsUI();
        }
        if (payload && payload.ok && payload.clip) {
          ed.voiceClips.push(payload.clip);
          selectVoiceClip(payload.clip.id);
          renderTimeline();
          toast(`已生成克隆配音（${payload.clip.duration}s），可在下方时间线拖拽对齐`);
        } else {
          toast((payload && payload.error) || "声音克隆合成失败");
        }
        return true;
      }
      if (name === "studio_tts_batch_done") {
        setIdleFooter();
        if (payload && payload.voice_models) {
          ed.voiceModels = payload.voice_models;
          renderVoiceModelsUI();
        }
        if (payload && payload.ok && payload.clips) {
          ed.voiceClips = payload.clips;
          ed.selectedClipId = ed.voiceClips[0] ? ed.voiceClips[0].id : null;
          ed.selectedTarget = ed.selectedClipId ? "voice_clip" : null;
          renderVoiceClipsList();
          syncSelectedClipInspector();
          renderTimeline();
          toast(`已按字幕时间线批量生成并对齐 ${ed.voiceClips.length} 段克隆配音`);
        } else {
          toast((payload && payload.error) || "批量克隆配音失败");
        }
        return true;
      }
      if (name === "studio_export_done") {
        $("ed-btn-export-video").disabled = false;
        setIdleFooter();
        if (payload && payload.ok) {
          toast("整体成品视频已生成！");
          if (api() && payload.output_path) api().reveal_file(payload.output_path, "");
        } else {
          toast((payload && payload.error) || "生成成品视频失败");
        }
        return true;
      }
      return false;
    },
  };

  document.addEventListener("DOMContentLoaded", wireStudio);
})();
