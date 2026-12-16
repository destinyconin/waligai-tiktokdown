/* TikTok Down · Universal Digital Human Studio (EchoMimic / LatentSync / LivePortrait / Hallo / InfiniteTalk + Integrated Voice Cloning & Audio Deck) */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const api = () => window.pywebview && window.pywebview.api;

  const dh = {
    initialized: false,
    models: [],
    voiceModels: [],
    prosodyStyles: [],
    qwen3Speakers: [],
    voices: [],
    hardware: null,
    lastReadyDhModel: "dh_quick_compose",
    lastReadyVoiceModel: "zipvoice_distill_int8",
    viewMode: "source", // "source" | "result" | "compare"
    source: null, // { media_type, path, name, width, height, duration, fps, url, has_audio }
    drivingVideo: null, // { path, name, url }
    audio: null, // { path, name, duration, url, peaks, sourceTag }
    bgm: { enabled: false, path: "", name: "", volume: 0.35 },
    sep: { vocalsPath: "", vocalsUrl: "", bgmPath: "", bgmUrl: "" },
    pendingRef: null,
    voiceClips: [],
    results: [],
    activeResult: null,
    generating: false,
    refAudioEl: null,
    awaitingVoiceRef: false,
    awaitingTts: false,
    awaitingSep: false,
  };

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function toast(msg) {
    if (window.__appToast) window.__appToast(msg);
  }
  function setFooter(opts) {
    if (window.__appSetFooter) window.__appSetFooter(opts);
  }
  function setIdleFooter() {
    if (window.__appSetIdleFooter) window.__appSetIdleFooter();
  }

  function fmtTc(sec) {
    const s = Math.max(0, Number(sec) || 0);
    const m = Math.floor(s / 60);
    const rem = s - m * 60;
    return `${String(m).padStart(2, "0")}:${rem.toFixed(1).padStart(4, "0")}`;
  }

  function fmtShort(sec) {
    const s = Math.max(0, Math.round(Number(sec) || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  }

  function fmtMb(mb) {
    const n = Number(mb) || 0;
    if (n <= 0) return "";
    return n >= 1000 ? `${(n / 1024).toFixed(1)}GB` : `${Math.round(n)}MB`;
  }

  function setSvgVis(el, vis) {
    if (!el) return;
    el.style.display = vis ? "" : "none";
  }

  function playTempAudio(url) {
    if (!url) return;
    if (dh.refAudioEl) dh.refAudioEl.pause();
    dh.refAudioEl = new Audio(url);
    dh.refAudioEl.play().catch(() => {});
  }

  // =========================================================================
  // VISUAL PREVIEW STAGE (Image / Source Video / Result Video / A-B Compare)
  // =========================================================================
  function getActivePreviewVideo() {
    if (dh.viewMode === "compare") return $("dh-cmp-out-video").hidden ? $("dh-cmp-src-video") : $("dh-cmp-out-video");
    if (dh.viewMode === "result") return $("dh-out-video");
    return $("dh-src-video");
  }

  function pauseAllStageVideos() {
    ["dh-src-video", "dh-out-video", "dh-cmp-src-video", "dh-cmp-out-video"].forEach((id) => {
      const v = $(id);
      if (v && !v.paused) v.pause();
    });
    updateVidPlayBtnUI(false);
  }

  function updateVidPlayBtnUI(playing) {
    const btn = $("dh-btn-vid-play");
    if (!btn) return;
    setSvgVis(btn.querySelector(".dh-v-play"), !playing);
    setSvgVis(btn.querySelector(".dh-v-pause"), playing);
  }

  function renderStage() {
    const empty = $("dh-stage-empty");
    const single = $("dh-single-pane");
    const cmp = $("dh-compare-pane");
    const srcImg = $("dh-src-img");
    const srcVid = $("dh-src-video");
    const outVid = $("dh-out-video");
    const noRes = $("dh-no-result-hint");
    const badge = $("dh-stage-badge");
    const revealBtn = $("dh-btn-reveal-out");

    document.querySelectorAll("[data-dh-view]").forEach((b) => {
      b.classList.toggle("active", b.dataset.dhView === dh.viewMode);
    });

    if (!dh.source && !dh.activeResult) {
      empty.hidden = false;
      single.hidden = true;
      cmp.hidden = true;
      badge.textContent = "未上传素材";
      revealBtn.hidden = true;
      $("dh-vid-transport").style.opacity = "0.5";
      return;
    }

    empty.hidden = true;
    revealBtn.hidden = !dh.activeResult;

    if (dh.viewMode === "compare") {
      single.hidden = true;
      cmp.hidden = false;
      const cImg = $("dh-cmp-img");
      const cSrcV = $("dh-cmp-src-video");
      const cOutV = $("dh-cmp-out-video");
      const cEmpty = $("dh-cmp-out-empty");

      if (dh.source && dh.source.media_type === "image") {
        cImg.src = dh.source.url || "";
        cImg.hidden = false;
        cSrcV.hidden = true;
      } else if (dh.source && dh.source.media_type === "video") {
        if (cSrcV.src !== dh.source.url) cSrcV.src = dh.source.url || "";
        cSrcV.hidden = false;
        cImg.hidden = true;
      } else {
        cImg.hidden = true;
        cSrcV.hidden = true;
      }

      if (dh.activeResult && dh.activeResult.url) {
        if (cOutV.src !== dh.activeResult.url) cOutV.src = dh.activeResult.url;
        cOutV.hidden = false;
        cEmpty.hidden = true;
      } else {
        cOutV.hidden = true;
        cEmpty.hidden = false;
      }
      badge.textContent = dh.activeResult
        ? `并排对比 · 成品 ${dh.activeResult.model_label} (${fmtShort(dh.activeResult.duration)})`
        : "并排对比模式";
      $("dh-vid-transport").style.opacity = "1";
      return;
    }

    cmp.hidden = true;
    single.hidden = false;
    srcImg.hidden = true;
    srcVid.hidden = true;
    outVid.hidden = true;
    noRes.hidden = true;

    if (dh.viewMode === "result") {
      if (dh.activeResult && dh.activeResult.url) {
        if (outVid.src !== dh.activeResult.url) outVid.src = dh.activeResult.url;
        outVid.hidden = false;
        badge.textContent = `成品预览 · ${dh.activeResult.model_label} · ${dh.activeResult.width}×${dh.activeResult.height} · ${fmtShort(dh.activeResult.duration)}`;
        $("dh-vid-transport").style.opacity = "1";
      } else {
        noRes.hidden = false;
        badge.textContent = "尚未生成成品";
        $("dh-vid-transport").style.opacity = "0.5";
      }
      return;
    }

    // viewMode === "source"
    if (dh.source && dh.source.media_type === "image") {
      srcImg.src = dh.source.url || "";
      srcImg.hidden = false;
      badge.textContent = `人物图片 · ${dh.source.width}×${dh.source.height}`;
      $("dh-vid-transport").style.opacity = "0.45";
    } else if (dh.source && dh.source.media_type === "video") {
      if (srcVid.src !== dh.source.url) srcVid.src = dh.source.url || "";
      srcVid.hidden = false;
      badge.textContent = `源视频 · ${dh.source.width}×${dh.source.height} · ${fmtShort(dh.source.duration)}`;
      $("dh-vid-transport").style.opacity = "1";
    }
  }

  function applyLoadedSource(info) {
    if (!info || !info.ok) {
      if (info && !info.cancelled && info.error) toast(info.error);
      return;
    }
    pauseAllStageVideos();
    dh.source = info;
    dh.viewMode = "source";
    dh.sep = { vocalsPath: "", vocalsUrl: "", bgmPath: "", bgmUrl: "" };
    $("dh-sep-stems").hidden = true;

    $("dh-source-chip").hidden = false;
    $("dh-source-name").textContent = info.name;
    $("dh-source-name").title = info.path;
    $("dh-source-spec").textContent =
      info.media_type === "image"
        ? `图片 · ${info.width}×${info.height}`
        : `视频 · ${info.width}×${info.height} · ${fmtShort(info.duration)}`;
    $("dh-btn-extract-src-aud").hidden = !(info.media_type === "video" && info.has_audio);

    renderStage();
    updateInputCompatTip();
    toast(`已载入数字人素材：${info.name}`);
  }

  // =========================================================================
  // DRIVING AUDIO AUDITION DECK (Waveform + Click-to-Scrub + Volume)
  // =========================================================================
  function setDrivingAudio(info, sourceTag = "上传音频") {
    if (!info || !info.ok) {
      if (info && !info.cancelled && info.error) toast(info.error);
      return;
    }
    const player = $("dh-aud-player");
    player.pause();
    dh.audio = {
      path: info.path,
      name: info.name || "驱动音频.wav",
      duration: Number(info.duration) || 0,
      url: info.url || "",
      peaks: info.peaks || [],
      sourceTag,
    };
    player.src = dh.audio.url;
    player.volume = (Number($("dh-aud-vol").value) || 100) / 100;
    player.load();

    $("dh-aud-source-tag").textContent = sourceTag;
    $("dh-aud-source-tag").className = "ai-hw-chip ok";
    $("dh-aud-name").textContent = `${dh.audio.name} (${fmtShort(dh.audio.duration)})`;
    $("dh-aud-name").title = dh.audio.path;
    $("dh-btn-aud-play").disabled = false;
    $("dh-btn-aud-export").hidden = false;
    $("dh-btn-aud-clear").hidden = false;
    $("dh-aud-tc").textContent = `00:00 / ${fmtShort(dh.audio.duration)}`;
    $("dh-aud-progress").style.width = "0%";
    $("dh-aud-playhead").style.left = "0%";
    updateAudPlayBtnUI(false);

    const barsBox = $("dh-aud-wave-bars");
    const peaks = dh.audio.peaks.length
      ? dh.audio.peaks
      : Array.from({ length: 64 }, (_, i) => 0.2 + 0.65 * Math.abs(Math.sin(i * 0.35)));
    barsBox.innerHTML = peaks
      .map((p) => `<div class="ed-wave-bar" style="height:${Math.max(10, Math.round(p * 100))}%"></div>`)
      .join("");
  }

  function clearDrivingAudio() {
    const player = $("dh-aud-player");
    player.pause();
    player.removeAttribute("src");
    dh.audio = null;
    $("dh-aud-source-tag").textContent = "未加载";
    $("dh-aud-source-tag").className = "ai-hw-chip";
    $("dh-aud-name").textContent = "请上传音频，或在右侧「声音克隆 & 音频」直接生成";
    $("dh-btn-aud-play").disabled = true;
    $("dh-btn-aud-export").hidden = true;
    $("dh-btn-aud-clear").hidden = true;
    $("dh-aud-tc").textContent = "00:00 / 00:00";
    $("dh-aud-progress").style.width = "0%";
    $("dh-aud-playhead").style.left = "0%";
    $("dh-aud-wave-bars").innerHTML = `<span class="dh-aud-empty-lbl">加载音频或生成克隆配音后显示实时波形并支持点击试听</span>`;
    updateAudPlayBtnUI(false);
  }

  function updateAudPlayBtnUI(playing) {
    const btn = $("dh-btn-aud-play");
    if (!btn) return;
    setSvgVis(btn.querySelector(".dh-a-play"), !playing);
    setSvgVis(btn.querySelector(".dh-a-pause"), playing);
  }

  // =========================================================================
  // DIGITAL HUMAN MODELS (EchoMimic / LatentSync / LivePortrait / Hallo / InfiniteTalk)
  // =========================================================================
  function renderDhModelsUI(forceId) {
    const sel = $("dh-model-sel");
    if (!sel || !dh.models.length) return;
    const prev = forceId || sel.value;

    const groups = [];
    const map = new Map();
    dh.models.forEach((m) => {
      const g = m.group || "数字人引擎";
      if (!map.has(g)) {
        map.set(g, []);
        groups.push(g);
      }
      map.get(g).push(m);
    });

    sel.innerHTML = groups
      .map((g) => {
        const opts = map
          .get(g)
          .map((m) => {
            const tag =
              m.kind === "builtin_quick"
                ? " [立即可用]"
                : m.kind === "api_dh"
                  ? " [远程API]"
                  : m.ready
                    ? " [已就绪]"
                    : ` [未部署 · ${fmtMb(m.size_mb)}]`;
            return `<option value="${esc(m.id)}">${esc(m.label)}${tag}</option>`;
          })
          .join("");
        return `<optgroup label="${esc(g)}">${opts}</optgroup>`;
      })
      .join("");

    if (prev && dh.models.some((m) => m.id === prev)) {
      sel.value = prev;
    } else {
      const pref =
        dh.models.find((m) => m.kind === "managed_dh" && m.ready) ||
        dh.models.find((m) => m.id === "dh_quick_compose") ||
        dh.models[0];
      if (pref) sel.value = pref.id;
    }
    const cur = dh.models.find((m) => m.id === sel.value);
    if (cur && (cur.ready || cur.kind !== "managed_dh")) {
      dh.lastReadyDhModel = cur.id;
    }
    syncDhModelDetails();
  }

  function updateInputCompatTip() {
    const tip = $("dh-input-compat-tip");
    const m = dh.models.find((x) => x.id === $("dh-model-sel").value);
    if (!tip || !m) return;
    const mode = m.input_mode || "image_or_video";
    if (!dh.source) {
      if (mode === "image") tip.textContent = "推荐素材：清晰正面人物肖像/半身图片（JPG/PNG） + 驱动音频";
      else if (mode === "video") tip.textContent = "推荐素材：真人实拍说话视频（MP4）+ 驱动音频（传图片将自动转视频基底）";
      else tip.textContent = "兼容素材：人物图片或实拍视频均可驱动 + 驱动音频";
      return;
    }
    if (mode === "video" && dh.source.media_type === "image") {
      tip.textContent = "提示：当前上传的是静态图片，使用 LatentSync 对口型时将自动转为静态视频基底再进行唇形驱动。";
    } else if (mode === "image" && dh.source.media_type === "video") {
      tip.textContent = "提示：当前引擎为图片肖像驱动，生成时将自动提取您视频的首帧人物形象进行驱动。";
    } else {
      tip.textContent = `当前素材（${dh.source.media_type === "image" ? "人物图片" : "实拍视频"}）与所选引擎完全匹配。`;
    }
  }

  function syncDhModelDetails() {
    const sel = $("dh-model-sel");
    if (!sel) return;
    const m = dh.models.find((x) => x.id === sel.value) || dh.models[0];
    if (!m) return;

    $("dh-model-desc").textContent = m.desc || "";
    const badge = $("dh-hw-badge");
    if (badge) {
      const adv = m.advice || { level: "ok", badge: "已适配" };
      badge.textContent = m.ready && m.kind === "managed_dh" ? `已就绪 · ${adv.badge}` : adv.badge;
      badge.className = `ai-hw-chip ${adv.level === "warn" ? "warn" : "ok"}`;
    }
    const depBtn = $("dh-btn-deploy-model");
    if (depBtn) {
      depBtn.hidden = m.kind !== "managed_dh" || !!m.ready;
      depBtn.textContent = `一键部署 (${fmtMb(m.size_mb)})`;
    }

    $("dh-driving-video-box").hidden = !m.supports_driving_video;
    $("dh-prompt-box").hidden = !m.supports_prompt;
    $("dh-api-box").hidden = m.kind !== "api_dh";
    if (m.kind === "api_dh" && !$("dh-api-url").value) {
      $("dh-api-url").value = m.default_url || "";
    }

    // Apply engine-tuned sensible parameter defaults
    $("dh-res-sel").value = m.default_resolution || "auto";
    $("dh-steps").value = m.default_steps || 20;
    $("lbl-dh-steps").textContent = m.default_steps || 20;
    $("dh-audio-cfg").value = m.default_audio_cfg ?? 2.5;
    $("lbl-dh-acfg").textContent = Number(m.default_audio_cfg ?? 2.5).toFixed(2);
    $("dh-visual-cfg").value = m.default_visual_cfg ?? 4.0;
    $("lbl-dh-vcfg").textContent = Number(m.default_visual_cfg ?? 4.0).toFixed(2);

    updateInputCompatTip();
  }

  function promptDeployDhModel(modelId, fallbackId) {
    if (!window.TikTokDownAI || !window.TikTokDownAI.openDeployModal) return;
    window.TikTokDownAI.openDeployModal("digital_human", modelId, {
      onSuccess: () => {
        dh.lastReadyDhModel = modelId;
        renderDhModelsUI(modelId);
      },
      onCancel: () => {
        const fb = fallbackId || dh.lastReadyDhModel || "dh_quick_compose";
        if (dh.models.some((x) => x.id === fb)) $("dh-model-sel").value = fb;
        syncDhModelDetails();
      },
    });
  }

  // =========================================================================
  // INTEGRATED VOICE CLONING TAB (Synced with Studio Voice Library & 23 Models!)
  // =========================================================================
  function renderDhVoiceLibrary() {
    $("dh-voice-count").textContent = dh.voices.length;
    const list = $("dh-voice-list");
    const sel = $("dh-tts-voice-sel");
    const prev = sel.value;

    if (!dh.voices.length) {
      list.innerHTML = `<div class="ed-model-desc" style="padding:4px 2px;">尚未保存克隆音色：点击上方「上传参考语音」或「从当前视频截取参考」即可一键克隆保存。</div>`;
      sel.innerHTML = `<option value="">请先克隆保存音色</option>`;
      return;
    }
    sel.innerHTML = dh.voices.map((v) => `<option value="${esc(v.id)}">${esc(v.name)} (${v.duration}s)</option>`).join("");
    if (prev && dh.voices.some((v) => v.id === prev)) sel.value = prev;

    list.innerHTML = dh.voices
      .map((v) => {
        const act = sel.value === v.id ? " active" : "";
        return `
        <div class="ed-voice-item${act}" data-dh-vid="${esc(v.id)}">
          <div class="ed-voice-meta">
            <div class="ed-voice-name">${esc(v.name)} · ${v.duration}s</div>
            <div class="ed-voice-sub" title="${esc(v.prompt_text)}">${esc(v.prompt_text)}</div>
          </div>
          <div style="display:flex;gap:4px;flex-shrink:0;">
            <button type="button" class="ed-mini-icon" data-dh-vact="play" data-vid="${esc(v.id)}" title="试听音色样本">▶</button>
            <button type="button" class="ed-mini-icon" data-dh-vact="del" data-vid="${esc(v.id)}" title="删除音色">×</button>
          </div>
        </div>`;
      })
      .join("");

    list.querySelectorAll("[data-dh-vid]").forEach((row) => {
      row.addEventListener("click", () => {
        sel.value = row.dataset.dhVid;
        renderDhVoiceLibrary();
      });
    });
    list.querySelectorAll("[data-dh-vact]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const act = btn.dataset.dhVact;
        const vid = btn.dataset.vid;
        const v = dh.voices.find((x) => x.id === vid);
        if (!v) return;
        if (act === "play" && v.audio_url) playTempAudio(v.audio_url);
        else if (act === "del" && api()) {
          const r = await api().studio_delete_voice(vid);
          if (r && r.ok) {
            broadcastVoicesSync(r.voices || []);
            toast("已删除音色");
          }
        }
      });
    });
  }

  function broadcastVoicesSync(voices) {
    dh.voices = voices || [];
    renderDhVoiceLibrary();
    if (window.TikTokDownStudio && window.TikTokDownStudio.syncVoices) {
      window.TikTokDownStudio.syncVoices(dh.voices);
    }
  }

  function renderDhVoiceModelsUI(forceId) {
    const sel = $("dh-tts-model-sel");
    if (!sel || !dh.voiceModels.length) return;
    const prev = forceId || sel.value;

    const groups = [];
    const map = new Map();
    dh.voiceModels.forEach((m) => {
      const g = m.group || "声音模型";
      if (!map.has(g)) {
        map.set(g, []);
        groups.push(g);
      }
      map.get(g).push(m);
    });

    sel.innerHTML = groups
      .map((g) => {
        const opts = map
          .get(g)
          .map((m) => {
            const tag = m.kind.startsWith("api_") ? " [外部API]" : m.ready ? " [已就绪]" : ` [未部署 · ${fmtMb(m.size_mb)}]`;
            return `<option value="${esc(m.id)}">${esc(m.label)}${tag}</option>`;
          })
          .join("");
        return `<optgroup label="${esc(g)}">${opts}</optgroup>`;
      })
      .join("");

    if (prev && dh.voiceModels.some((m) => m.id === prev)) {
      sel.value = prev;
    } else {
      const pref =
        dh.voiceModels.find((m) => m.id === "gptsovits_v5turbo" && m.ready) ||
        dh.voiceModels.find((m) => m.id === "zipvoice_base" && m.ready) ||
        dh.voiceModels.find((m) => m.id === "zipvoice_distill_int8" && m.ready) ||
        dh.voiceModels.find((m) => m.ready) ||
        dh.voiceModels[0];
      if (pref) sel.value = pref.id;
    }
    const cur = dh.voiceModels.find((m) => m.id === sel.value);
    if (cur && (cur.ready || cur.kind.startsWith("api_"))) {
      dh.lastReadyVoiceModel = cur.id;
    }
    syncDhVoiceModelDetails();
  }

  function syncDhVoiceModelDetails() {
    const sel = $("dh-tts-model-sel");
    if (!sel) return;
    const m = dh.voiceModels.find((x) => x.id === sel.value) || dh.voiceModels[0];
    if (!m) return;
    const isApi = m.kind.startsWith("api_");
    const isOnnx = m.kind === "local_zipvoice" || m.kind === "local_pocket";
    const isGsv = m.kind === "managed_gptsovits";
    const isQwenCustom = m.kind === "managed_qwen3" && m.variant === "custom";
    const isQwenDesign = m.kind === "managed_qwen3" && m.variant === "design";
    const supportsInstruct = !!m.supports_instruct || m.id === "cosyvoice_api";
    const needsRef = m.needs_ref_voice !== false;

    $("dh-tts-model-desc").textContent = m.desc || "";
    const hb = $("dh-tts-hw-badge");
    if (hb) {
      const adv = m.advice || { level: "ok", badge: "已适配" };
      hb.textContent = m.ready && !isApi ? `已就绪 · ${adv.badge}` : adv.badge;
      hb.className = `ai-hw-chip ${adv.level === "warn" ? "warn" : "ok"}`;
    }
    $("dh-local-tts-tune").hidden = !(isOnnx || isGsv);
    $("dh-cfg-field").hidden = !isOnnx;
    $("dh-qwen-speaker-box").hidden = !isQwenCustom;
    $("dh-qwen-design-box").hidden = !isQwenDesign;
    $("dh-instruct-box").hidden = !supportsInstruct;
    $("dh-tts-api-box").hidden = !isApi;
    $("dh-tts-voice-sel").disabled = !needsRef;

    const dlBtn = $("dh-btn-dl-voice-model");
    if (dlBtn) {
      dlBtn.hidden = isApi || !!m.ready;
      dlBtn.textContent = `一键部署 (${fmtMb(m.size_mb)})`;
    }
    if (isApi && !$("dh-tts-api-url").value) {
      $("dh-tts-api-url").value = m.default_url || "";
    } else if (isOnnx || isGsv) {
      $("dh-tts-steps").value = m.default_steps || 8;
      $("lbl-dh-tts-steps").textContent = m.default_steps || 8;
      $("dh-tts-cfg").value = m.default_guidance ?? 1.0;
      $("lbl-dh-tts-cfg").textContent = Number(m.default_guidance ?? 1.0).toFixed(2);
    }
  }

  function promptDeployVoiceFromDh(modelId, fallbackId) {
    if (!window.TikTokDownAI || !window.TikTokDownAI.openDeployModal) return;
    window.TikTokDownAI.openDeployModal("voice", modelId, {
      onSuccess: () => {
        dh.lastReadyVoiceModel = modelId;
        renderDhVoiceModelsUI(modelId);
      },
      onCancel: () => {
        const fb = fallbackId || dh.lastReadyVoiceModel || "zipvoice_distill_int8";
        if (dh.voiceModels.some((x) => x.id === fb)) $("dh-tts-model-sel").value = fb;
        syncDhVoiceModelDetails();
      },
    });
  }

  function renderDhVoiceClips() {
    const box = $("dh-voice-clips-list");
    if (!box) return;
    if (!dh.voiceClips.length) {
      box.innerHTML = "";
      return;
    }
    box.innerHTML = dh.voiceClips
      .map((c) => {
        const active = dh.audio && dh.audio.path === c.path ? " active" : "";
        return `
        <div class="ed-clip-row${active}" data-dh-clip="${esc(c.id)}">
          <div class="ed-voice-meta">
            <div class="ed-voice-name">🎙 ${esc(c.voice_name)} · ${c.duration}s</div>
            <div class="ed-voice-sub">${esc(c.text)}</div>
          </div>
          <div style="display:flex;gap:4px;flex-shrink:0;">
            <button type="button" class="ed-mini-icon" data-dh-cact="play" data-cid="${esc(c.id)}" title="试听">▶</button>
            <button type="button" class="text-pill-btn" data-dh-cact="use" data-cid="${esc(c.id)}">设为驱动</button>
          </div>
        </div>`;
      })
      .join("");

    box.querySelectorAll("[data-dh-cact]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const clip = dh.voiceClips.find((x) => x.id === btn.dataset.cid);
        if (!clip) return;
        if (btn.dataset.dhCact === "play") {
          playTempAudio(clip.url);
        } else {
          setDrivingAudio(
            { ok: true, path: clip.path, name: `${clip.voice_name}_${clip.duration}s.wav`, duration: clip.duration, url: clip.url, peaks: clip.peaks || [] },
            "克隆配音"
          );
          renderDhVoiceClips();
          toast("已设为数字人驱动音频，可直接试听或生成");
        }
      });
    });
  }

  function renderDhHistory() {
    $("dh-hist-count").textContent = dh.results.length;
    const box = $("dh-history-list");
    if (!box) return;
    if (!dh.results.length) {
      box.innerHTML = `<div class="ed-model-desc" style="padding:4px 2px;">生成后的数字人视频会显示在此处，支持回放对比、定位目录或一键送去加字幕。</div>`;
      return;
    }
    box.innerHTML = dh.results
      .map((r, i) => {
        const act = dh.activeResult && dh.activeResult.output_path === r.output_path ? " active" : "";
        return `
        <div class="ed-clip-row${act}" data-dh-res="${i}">
          <div class="ed-voice-meta">
            <div class="ed-voice-name">🎬 ${esc(r.model_label)} · ${fmtShort(r.duration)} · ${r.size_mb}MB</div>
            <div class="ed-voice-sub" title="${esc(r.output_path)}">${esc(r.name)}</div>
          </div>
          <div style="display:flex;gap:4px;flex-shrink:0;">
            <button type="button" class="ed-mini-icon" data-dh-ract="open" data-ri="${i}" title="在资源管理器中定位">📁</button>
            <button type="button" class="text-pill-btn" data-dh-ract="sub" data-ri="${i}" title="发送到字幕编辑加字幕">加字幕</button>
          </div>
        </div>`;
      })
      .join("");

    box.querySelectorAll("[data-dh-res]").forEach((row) => {
      row.addEventListener("click", () => {
        const r = dh.results[Number(row.dataset.dhRes)];
        if (!r) return;
        dh.activeResult = r;
        dh.viewMode = "result";
        $("dh-btn-send-editor").disabled = false;
        renderStage();
        renderDhHistory();
      });
    });
    box.querySelectorAll("[data-dh-ract]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const r = dh.results[Number(btn.dataset.ri)];
        if (!r) return;
        if (btn.dataset.dhRact === "open" && api()) {
          api().reveal_file(r.output_path, "");
        } else if (btn.dataset.dhRact === "sub" && window.TikTokDownStudio) {
          window.TikTokDownStudio.openVideo(r.output_path);
        }
      });
    });
  }

  // =========================================================================
  // RECENT DOWNLOADS PICKER FOR DIGITAL HUMAN SOURCE
  // =========================================================================
  async function openRecentDownloadsForDh() {
    if (!api()) return;
    const r = await api().studio_list_recent_media();
    const items = (r && r.items) || [];
    if (!items.length) {
      toast("暂无最近下载的视频，请点击「上传人物图/视频」选择本地文件");
      return;
    }
    const modal = $("studio-media-modal");
    const list = $("ed-recent-media-list");
    modal.hidden = false;
    list.innerHTML = items
      .map(
        (it) => `
      <div class="ed-recent-card" data-dh-pick-dl="${esc(it.filepath)}">
        <div class="ed-recent-thumb">
          ${it.thumb_data ? `<img src="${it.thumb_data}" alt="" />` : `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="5" width="18" height="14" rx="3"/></svg>`}
        </div>
        <div class="ed-recent-info">
          <div class="ed-recent-title" title="${esc(it.filepath)}">${esc(it.title)}</div>
          <div class="ed-recent-sub">
            <span class="task-badge">${esc(it.quality_tag)}</span>
            <span>${esc(it.duration_str || "")}</span>
            <span>${esc(it.size_text || "")}</span>
          </div>
        </div>
        <button type="button" class="neu-btn xs-btn">载入数字人</button>
      </div>`
      )
      .join("");
    list.querySelectorAll("[data-dh-pick-dl]").forEach((card) => {
      card.addEventListener("click", async () => {
        modal.hidden = true;
        const info = await api().dh_load_source(card.dataset.dhPickDl);
        applyLoadedSource(info);
      });
    });
  }

  // =========================================================================
  // WIRE ALL DIGITAL HUMAN EVENTS
  // =========================================================================
  function wireDigitalHuman() {
    if (dh.initialized) return;
    dh.initialized = true;

    // Right 3-tab switcher
    document.querySelectorAll(".dh-rtab").forEach((btn) => {
      btn.addEventListener("click", () => {
        const t = btn.dataset.dhtab;
        document.querySelectorAll(".dh-rtab").forEach((b) => b.classList.toggle("active", b.dataset.dhtab === t));
        document.querySelectorAll(".dh-tab-pane").forEach((p) => p.classList.toggle("active", p.id === `dhtab-${t}`));
      });
    });

    // Stage mode switcher (Source / Result / Compare)
    document.querySelectorAll("[data-dh-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        pauseAllStageVideos();
        dh.viewMode = btn.dataset.dhView;
        renderStage();
      });
    });

    // Source upload & import
    const pickSrc = async () => {
      if (!api()) return;
      const r = await api().dh_pick_source();
      applyLoadedSource(r);
    };
    $("dh-btn-add-source").addEventListener("click", pickSrc);
    $("dh-btn-empty-upload").addEventListener("click", pickSrc);
    $("dh-btn-import-dl").addEventListener("click", openRecentDownloadsForDh);
    $("dh-btn-empty-import").addEventListener("click", openRecentDownloadsForDh);

    // Driving audio upload & extraction
    const pickAud = async () => {
      if (!api()) return;
      const r = await api().dh_pick_audio();
      setDrivingAudio(r, "上传音频");
    };
    $("dh-btn-add-audio").addEventListener("click", pickAud);
    $("dh-btn-aud-pick").addEventListener("click", pickAud);
    $("dh-btn-extract-src-aud").addEventListener("click", async () => {
      if (!api() || !dh.source || dh.source.media_type !== "video") return;
      toast("正在提取源视频音频作为驱动音频...");
      const r = await api().dh_load_audio(dh.source.path);
      setDrivingAudio(r, "视频原音");
    });
    $("dh-btn-aud-clear").addEventListener("click", clearDrivingAudio);
    $("dh-btn-aud-export").addEventListener("click", async () => {
      if (!api() || !dh.audio) return;
      const r = await api().studio_export_audio_clip(dh.audio.path, "数字人驱动音频");
      if (r && r.ok) { toast("驱动音频 WAV 已保存"); api().reveal_file(r.output_path, ""); }
    });

    // Driving audio audition deck transport & waveform click-to-scrub
    const audEl = $("dh-aud-player");
    $("dh-btn-aud-play").addEventListener("click", () => {
      if (!dh.audio) return;
      if (audEl.paused) {
        pauseAllStageVideos();
        audEl.play().catch(() => {});
      } else {
        audEl.pause();
      }
    });
    audEl.addEventListener("play", () => updateAudPlayBtnUI(true));
    audEl.addEventListener("pause", () => updateAudPlayBtnUI(false));
    audEl.addEventListener("ended", () => updateAudPlayBtnUI(false));
    audEl.addEventListener("timeupdate", () => {
      const dur = audEl.duration || (dh.audio && dh.audio.duration) || 0;
      const cur = audEl.currentTime || 0;
      const pct = dur > 0 ? Math.min(100, (cur / dur) * 100) : 0;
      $("dh-aud-progress").style.width = `${pct}%`;
      $("dh-aud-playhead").style.left = `${pct}%`;
      $("dh-aud-tc").textContent = `${fmtShort(cur)} / ${fmtShort(dur)}`;
    });
    $("dh-aud-wave-box").addEventListener("click", (e) => {
      if (!dh.audio) return;
      const rect = $("dh-aud-wave-box").getBoundingClientRect();
      const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
      const dur = audEl.duration || dh.audio.duration || 0;
      if (dur > 0) {
        audEl.currentTime = frac * dur;
        if (audEl.paused) audEl.play().catch(() => {});
      }
    });
    $("dh-aud-vol").addEventListener("input", (e) => {
      audEl.volume = Number(e.target.value) / 100;
    });

    // Video stage transport controls
    $("dh-btn-vid-play").addEventListener("click", () => {
      const v = getActivePreviewVideo();
      if (!v || v.hidden || !v.src) return;
      if (v.paused) {
        audEl.pause();
        v.play().catch(() => {});
        if (dh.viewMode === "compare") {
          const sv = $("dh-cmp-src-video");
          if (sv && !sv.hidden && sv !== v) { sv.currentTime = v.currentTime || 0; sv.play().catch(() => {}); }
        }
      } else {
        pauseAllStageVideos();
      }
    });
    ["dh-src-video", "dh-out-video", "dh-cmp-out-video"].forEach((id) => {
      const v = $(id);
      v.addEventListener("play", () => updateVidPlayBtnUI(true));
      v.addEventListener("pause", () => updateVidPlayBtnUI(false));
      v.addEventListener("ended", () => updateVidPlayBtnUI(false));
      v.addEventListener("timeupdate", () => {
        if (v !== getActivePreviewVideo()) return;
        const dur = v.duration || 0;
        const cur = v.currentTime || 0;
        if (dur > 0) $("dh-vid-seek").value = (cur / dur) * 100;
        $("dh-vid-tc").textContent = `${fmtTc(cur)} / ${fmtTc(dur)}`;
      });
    });
    $("dh-vid-seek").addEventListener("input", (e) => {
      const v = getActivePreviewVideo();
      if (!v || !v.duration) return;
      v.currentTime = (Number(e.target.value) / 100) * v.duration;
    });
    $("dh-btn-vid-mute").addEventListener("click", () => {
      const btn = $("dh-btn-vid-mute");
      const next = !btn.classList.contains("muted");
      btn.classList.toggle("muted", next);
      ["dh-src-video", "dh-out-video", "dh-cmp-out-video"].forEach((id) => {
        const v = $(id);
        if (v) v.muted = next;
      });
    });

    // Reveal output & Send to Subtitle Editor
    $("dh-btn-reveal-out").addEventListener("click", () => {
      if (api() && dh.activeResult) api().reveal_file(dh.activeResult.output_path, "");
    });
    $("dh-btn-send-editor").addEventListener("click", () => {
      if (dh.activeResult && window.TikTokDownStudio) {
        window.TikTokDownStudio.openVideo(dh.activeResult.output_path);
        toast("已将数字人成品载入「字幕编辑」，可立即识别并美化字幕！");
      }
    });

    // Digital Human Model selector + auto-deploy popup
    $("dh-model-sel").addEventListener("change", () => {
      const mid = $("dh-model-sel").value;
      const m = dh.models.find((x) => x.id === mid);
      syncDhModelDetails();
      if (m && m.kind === "managed_dh" && !m.ready) {
        promptDeployDhModel(m.id, dh.lastReadyDhModel || "dh_quick_compose");
      } else if (m) {
        dh.lastReadyDhModel = m.id;
      }
    });
    $("dh-btn-deploy-model").addEventListener("click", () => {
      const mid = $("dh-model-sel").value;
      if (mid) promptDeployDhModel(mid, dh.lastReadyDhModel || "dh_quick_compose");
    });
    $("dh-btn-open-ai-settings").addEventListener("click", () => window.TikTokDownAI && window.TikTokDownAI.openAiSettings());
    $("dh-btn-open-voice-ai").addEventListener("click", () => window.TikTokDownAI && window.TikTokDownAI.openAiSettings());

    // LivePortrait / EchoMimic driving video picker
    $("dh-btn-pick-driving").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().dh_pick_driving_video();
      if (r && r.ok) {
        dh.drivingVideo = r;
        $("dh-driving-video-name").textContent = `已选驱动视频：${r.name}`;
        $("dh-btn-clear-driving").hidden = false;
      }
    });
    $("dh-btn-clear-driving").addEventListener("click", () => {
      dh.drivingVideo = null;
      $("dh-driving-video-name").textContent = "未选择（将使用引擎默认动作模板）";
      $("dh-btn-clear-driving").hidden = true;
    });

    // Parameter sliders
    $("dh-steps").addEventListener("input", (e) => { $("lbl-dh-steps").textContent = e.target.value; });
    $("dh-audio-cfg").addEventListener("input", (e) => { $("lbl-dh-acfg").textContent = Number(e.target.value).toFixed(2); });
    $("dh-visual-cfg").addEventListener("input", (e) => { $("lbl-dh-vcfg").textContent = Number(e.target.value).toFixed(2); });
    $("dh-motion-scale").addEventListener("input", (e) => { $("lbl-dh-motion").textContent = Number(e.target.value).toFixed(2); });

    // Generate Digital Human Video CTA
    $("dh-btn-generate").addEventListener("click", async () => {
      if (!api() || dh.generating) return;
      if (window.__ensureFfmpegReady && !window.__ensureFfmpegReady("「数字人视频生成与音画混音」需要 FFmpeg 音视频引擎。")) return;
      const mid = $("dh-model-sel").value;
      const spec = dh.models.find((m) => m.id === mid);
      if (spec && spec.kind === "managed_dh" && !spec.ready) {
        promptDeployDhModel(spec.id, dh.lastReadyDhModel || "dh_quick_compose");
        return;
      }
      if (!dh.source) { toast("请先上传人物照片或视频素材"); return; }
      const needAudio = !(spec && spec.engine === "liveportrait" && dh.drivingVideo);
      if (needAudio && !dh.audio) {
        toast("请先上传驱动音频，或在右侧「声音克隆 & 音频」生成配音");
        return;
      }

      dh.generating = true;
      $("dh-btn-generate").disabled = true;
      $("dh-btn-cancel-gen").hidden = false;
      setFooter({ text: "正在启动数字人视频生成...", percent: 8, busy: true });

      const r = await api().dh_generate({
        model_id: mid,
        source_path: dh.source.path,
        audio_path: dh.audio ? dh.audio.path : "",
        driving_video_path: dh.drivingVideo ? dh.drivingVideo.path : "",
        bgm_path: dh.bgm.enabled ? dh.bgm.path : "",
        bgm_volume: dh.bgm.enabled ? dh.bgm.volume : 0,
        prompt: ($("dh-prompt-inp").value || "").trim(),
        resolution: $("dh-res-sel").value || "auto",
        fps: Number($("dh-fps-sel").value) || 25,
        steps: Number($("dh-steps").value) || 20,
        audio_cfg: Number($("dh-audio-cfg").value) || 2.5,
        visual_cfg: Number($("dh-visual-cfg").value) || 4.0,
        motion_scale: Number($("dh-motion-scale").value) || 1.0,
        seed: Number($("dh-seed-inp").value ?? -1),
        face_enhance: $("dh-face-enhance").checked,
        low_vram: $("dh-low-vram").checked,
        api_url: ($("dh-api-url").value || "").trim(),
        api_key: ($("dh-api-key").value || "").trim(),
      });
      if (!r || !r.ok) {
        dh.generating = false;
        $("dh-btn-generate").disabled = false;
        $("dh-btn-cancel-gen").hidden = true;
        setIdleFooter();
        toast((r && r.error) || "启动数字人生成失败");
      }
    });
    $("dh-btn-cancel-gen").addEventListener("click", async () => {
      if (api()) await api().dh_cancel();
      toast("正在取消数字人生成...");
    });

    // --- Tab 2: Integrated Voice Cloning & Synthesis ---
    $("dh-btn-upload-voice").addEventListener("click", async () => {
      if (!api()) return;
      const p = await api().studio_pick_voice_sample();
      if (p && p.ok) {
        dh.awaitingVoiceRef = true;
        toast("正在提取参考人声并自动识别文字...");
        await api().studio_prepare_voice_sample(p.path, 0, 12);
      }
    });
    $("dh-btn-sample-from-video").addEventListener("click", async () => {
      if (!api()) return;
      const src = dh.sep.vocalsPath || (dh.source && dh.source.media_type === "video" ? dh.source.path : "");
      if (!src) { toast("请先上传视频素材或先进行 AI 人声分离"); return; }
      dh.awaitingVoiceRef = true;
      toast("正在从当前视频截取参考人声...");
      await api().studio_prepare_voice_sample(src, 0, 12);
    });
    $("dh-btn-play-ref").addEventListener("click", () => {
      if (dh.pendingRef && dh.pendingRef.audio_url) playTempAudio(dh.pendingRef.audio_url);
    });
    $("dh-btn-save-voice").addEventListener("click", async () => {
      if (!api() || !dh.pendingRef) return;
      const name = $("dh-voice-name-inp").value.trim() || `${dh.pendingRef.source_name || "数字人音色"}`;
      const ptxt = $("dh-ref-text").value.trim();
      const r = await api().studio_save_voice(name, dh.pendingRef.wav_path, ptxt, dh.pendingRef.language || "zh");
      if (r && r.ok) {
        dh.pendingRef = null;
        $("dh-voice-stage").hidden = true;
        broadcastVoicesSync(r.voices || []);
        if (r.voice) $("dh-tts-voice-sel").value = r.voice.id;
        renderDhVoiceLibrary();
        toast(`已保存音色「${r.voice.name}」（同步至数字人与字幕编辑）`);
      } else {
        toast((r && r.error) || "保存音色失败");
      }
    });

    $("dh-tts-model-sel").addEventListener("change", () => {
      const mid = $("dh-tts-model-sel").value;
      const m = dh.voiceModels.find((x) => x.id === mid);
      if (m && m.default_url) $("dh-tts-api-url").value = m.default_url;
      syncDhVoiceModelDetails();
      if (m && !m.kind.startsWith("api_") && !m.ready) {
        promptDeployVoiceFromDh(m.id, dh.lastReadyVoiceModel || "zipvoice_distill_int8");
      } else if (m) {
        dh.lastReadyVoiceModel = m.id;
      }
    });
    $("dh-btn-dl-voice-model").addEventListener("click", () => {
      const mid = $("dh-tts-model-sel").value;
      if (mid) promptDeployVoiceFromDh(mid, dh.lastReadyVoiceModel || "zipvoice_distill_int8");
    });
    $("dh-tts-voice-sel").addEventListener("change", renderDhVoiceLibrary);
    $("dh-tts-steps").addEventListener("input", (e) => { $("lbl-dh-tts-steps").textContent = e.target.value; });
    $("dh-tts-cfg").addEventListener("input", (e) => { $("lbl-dh-tts-cfg").textContent = Number(e.target.value).toFixed(2); });
    $("dh-tts-speed").addEventListener("input", (e) => { $("lbl-dh-tts-speed").textContent = Number(e.target.value).toFixed(2); });

    $("dh-btn-gen-tts").addEventListener("click", async () => {
      if (!api()) return;
      const mid = $("dh-tts-model-sel").value || "zipvoice_distill_int8";
      const spec = dh.voiceModels.find((m) => m.id === mid);
      if (spec && !spec.kind.startsWith("api_") && !spec.ready) {
        promptDeployVoiceFromDh(spec.id, dh.lastReadyVoiceModel || "zipvoice_distill_int8");
        return;
      }
      const needsRef = !spec || spec.needs_ref_voice !== false;
      const vid = $("dh-tts-voice-sel").value;
      const txt = $("dh-tts-text").value.trim();
      if (needsRef && !vid) { toast("请先上传参考语音并保存一个音色"); return; }
      if (!txt) { toast("请输入想让数字人说的口播台词"); return; }

      dh.awaitingTts = true;
      const r = await api().studio_synthesize_speech({
        voice_id: vid,
        text: txt,
        offset_sec: 0,
        model_id: mid,
        speed: Number($("dh-tts-speed").value) || 1.0,
        num_steps: Number($("dh-tts-steps").value) || 8,
        guidance_scale: Number($("dh-tts-cfg").value) || 1.0,
        prosody_style: $("dh-tts-prosody").value || "auto",
        instruct_text: ($("dh-tts-instruct").value || "").trim(),
        speaker: $("dh-qwen-speaker-sel").value || "Vivian",
        voice_design: ($("dh-qwen-design-inp").value || "").trim(),
        api_url: ($("dh-tts-api-url").value || "").trim(),
        api_key: ($("dh-tts-api-key").value || "").trim(),
      });
      if (r && r.ok) toast("正在合成克隆配音，完成后自动加载至左侧试听区...");
      else { dh.awaitingTts = false; toast((r && r.error) || "合成失败"); }
    });

    // --- Tab 3: Audio Separation & BGM Mixing ---
    const doExtractSrc = async (fmt) => {
      if (!api() || !dh.source || dh.source.media_type !== "video") {
        toast("请先上传视频人物素材后再提取音频");
        return;
      }
      setFooter({ text: `正在导出视频原音 (${fmt.toUpperCase()})...`, percent: 45, busy: true });
      const r = await api().studio_extract_audio(dh.source.path, fmt);
      setIdleFooter();
      if (r && r.ok) { toast(`已导出原音 (${fmt.toUpperCase()})`); api().reveal_file(r.output_path, ""); }
      else toast((r && r.error) || "导出失败");
    };
    $("dh-btn-sep-mp3").addEventListener("click", () => doExtractSrc("mp3"));
    $("dh-btn-sep-wav").addEventListener("click", () => doExtractSrc("wav"));
    $("dh-btn-sep-uvr").addEventListener("click", async () => {
      if (!api() || !dh.source || dh.source.media_type !== "video") {
        toast("请先上传视频素材后再执行 AI 人声/伴奏分离");
        return;
      }
      dh.awaitingSep = true;
      const r = await api().studio_separate_vocals(dh.source.path);
      if (r && r.ok) toast("开始 AI 分离人声与伴奏，进度见底部状态栏...");
      else { dh.awaitingSep = false; toast((r && r.error) || "启动分离失败"); }
    });
    $("dh-btn-play-vocals").addEventListener("click", () => playTempAudio(dh.sep.vocalsUrl));
    $("dh-btn-play-bgm").addEventListener("click", () => playTempAudio(dh.sep.bgmUrl));
    $("dh-btn-vocals-as-drv").addEventListener("click", async () => {
      if (!api() || !dh.sep.vocalsPath) return;
      const info = await api().dh_load_audio(dh.sep.vocalsPath);
      setDrivingAudio(info, "分离纯人声");
      toast("已将分离出的纯人声设为数字人驱动音频");
    });
    $("dh-btn-clone-from-vocals").addEventListener("click", async () => {
      if (!api() || !dh.sep.vocalsPath) return;
      dh.awaitingVoiceRef = true;
      document.querySelector('.dh-rtab[data-dhtab="voice"]').click();
      await api().studio_prepare_voice_sample(dh.sep.vocalsPath, 0, 12);
      toast("正在分析纯人声并准备保存音色...");
    });
    $("dh-btn-bgm-as-mix").addEventListener("click", () => {
      if (!dh.sep.bgmPath) return;
      dh.bgm.enabled = true;
      dh.bgm.path = dh.sep.bgmPath;
      dh.bgm.name = "原视频 AI 分离纯伴奏.wav";
      $("dh-bgm-enable").checked = true;
      $("dh-bgm-name").textContent = dh.bgm.name;
      $("dh-btn-clear-bgm").hidden = false;
      toast("已将纯伴奏设为成品背景音乐 (BGM)");
    });
    $("dh-bgm-enable").addEventListener("change", (e) => { dh.bgm.enabled = e.target.checked; });
    $("dh-bgm-vol").addEventListener("input", (e) => {
      dh.bgm.volume = Number(e.target.value) / 100;
      $("lbl-dh-bgm-vol").textContent = e.target.value;
    });
    $("dh-btn-pick-bgm").addEventListener("click", async () => {
      if (!api()) return;
      const r = await api().dh_pick_audio();
      if (r && r.ok) {
        dh.bgm.enabled = true;
        dh.bgm.path = r.path;
        dh.bgm.name = r.name;
        $("dh-bgm-enable").checked = true;
        $("dh-bgm-name").textContent = r.name;
        $("dh-btn-clear-bgm").hidden = false;
      }
    });
    $("dh-btn-clear-bgm").addEventListener("click", () => {
      dh.bgm.enabled = false;
      dh.bgm.path = "";
      dh.bgm.name = "";
      $("dh-bgm-enable").checked = false;
      $("dh-bgm-name").textContent = "尚未选择 BGM 音轨";
      $("dh-btn-clear-bgm").hidden = true;
    });
  }

  // =========================================================================
  // PUBLIC HOOKS FOR APP.JS
  // =========================================================================
  window.TikTokDownAvatar = {
    init(data) {
      wireDigitalHuman();
      dh.models = data.digital_human_models || [];
      dh.voiceModels = data.voice_models || [];
      dh.prosodyStyles = data.prosody_styles || [];
      dh.qwen3Speakers = data.qwen3_speakers || [];
      dh.voices = data.voices || [];
      dh.hardware = data.hardware || null;

      if (dh.prosodyStyles.length) {
        $("dh-tts-prosody").innerHTML = dh.prosodyStyles.map((p) => `<option value="${esc(p.id)}">${esc(p.label)}</option>`).join("");
      }
      if (dh.qwen3Speakers.length) {
        $("dh-qwen-speaker-sel").innerHTML = dh.qwen3Speakers.map((s) => `<option value="${esc(s.id)}">${esc(s.label)}</option>`).join("");
      }
      renderDhModelsUI();
      renderDhVoiceModelsUI();
      renderDhVoiceLibrary();
      renderStage();
      renderDhHistory();
    },

    onTabActivated() {
      renderStage();
    },

    syncCatalogs(data) {
      if (data && data.hardware) dh.hardware = data.hardware;
      if (data && data.digital_human_models && data.digital_human_models.length) {
        dh.models = data.digital_human_models;
        renderDhModelsUI();
      }
      if (data && data.voice_models && data.voice_models.length) {
        dh.voiceModels = data.voice_models;
        renderDhVoiceModelsUI();
      }
    },

    syncVoices(voices) {
      dh.voices = voices || [];
      renderDhVoiceLibrary();
    },

    openVideo(filepath) {
      if (window.__appSwitchTab) window.__appSwitchTab("avatar");
      if (api() && filepath) {
        api().dh_load_source(filepath).then(applyLoadedSource);
      }
    },

    handleEvent(name, payload) {
      if (name === "dh_progress") {
        setFooter({ text: (payload && payload.message) || "正在生成数字人...", percent: payload ? payload.percent : null, busy: true });
        return true;
      }
      if (name === "dh_done") {
        dh.generating = false;
        $("dh-btn-generate").disabled = false;
        $("dh-btn-cancel-gen").hidden = true;
        setIdleFooter();
        if (payload && payload.ok) {
          dh.activeResult = payload;
          dh.results.unshift(payload);
          dh.viewMode = "result";
          $("dh-btn-send-editor").disabled = false;
          renderStage();
          renderDhHistory();
          toast(`数字人成品已生成（${payload.model_label}），可立即预览对比或送至字幕编辑！`);
        } else if (payload && payload.needs_deploy && payload.model_id) {
          promptDeployDhModel(payload.model_id, dh.lastReadyDhModel);
        } else if (payload && !payload.cancelled) {
          toast((payload && payload.error) || "数字人生成失败");
        }
        return true;
      }

      // Intercept shared Voice / UVR events when triggered from Digital Human tab!
      const onAvatarTab = $("view-avatar") && $("view-avatar").classList.contains("active");
      if (name === "studio_voice_ref_ready" && (dh.awaitingVoiceRef || onAvatarTab)) {
        dh.awaitingVoiceRef = false;
        setIdleFooter();
        if (payload && payload.ok) {
          dh.pendingRef = payload;
          $("dh-voice-stage").hidden = false;
          $("dh-ref-info").textContent = `参考语音已就绪（${payload.duration}s · ${payload.language}）`;
          $("dh-ref-text").value = payload.prompt_text || "";
          $("dh-voice-name-inp").value = payload.source_name ? `${payload.source_name} 音色` : "";
          toast("参考语音已就绪，请确认文字后点击「保存音色」");
        } else {
          toast((payload && payload.error) || "参考语音处理失败");
        }
        return true;
      }
      if (name === "studio_tts_done" && (dh.awaitingTts || onAvatarTab)) {
        dh.awaitingTts = false;
        setIdleFooter();
        if (payload && payload.voice_models) {
          dh.voiceModels = payload.voice_models;
          renderDhVoiceModelsUI();
        }
        if (payload && payload.ok && payload.clip) {
          dh.voiceClips.unshift(payload.clip);
          if ($("dh-tts-auto-bind").checked) {
            setDrivingAudio(
              {
                ok: true,
                path: payload.clip.path,
                name: `${payload.clip.voice_name}_${payload.clip.duration}s.wav`,
                duration: payload.clip.duration,
                url: payload.clip.url,
                peaks: payload.clip.peaks || [],
              },
              "克隆配音"
            );
            toast(`已合成克隆配音（${payload.clip.duration}s）并自动设为数字人驱动音频，可立即试听！`);
          } else {
            toast(`已合成克隆配音（${payload.clip.duration}s）`);
          }
          renderDhVoiceClips();
        } else {
          toast((payload && payload.error) || "克隆配音合成失败");
        }
        return true;
      }
      if (name === "studio_separate_done" && (dh.awaitingSep || onAvatarTab)) {
        dh.awaitingSep = false;
        setIdleFooter();
        if (payload && payload.ok) {
          dh.sep = {
            vocalsPath: payload.vocals_path,
            vocalsUrl: payload.vocals_url,
            bgmPath: payload.bgm_path,
            bgmUrl: payload.bgm_url,
          };
          $("dh-sep-stems").hidden = false;
          toast("AI 人声与伴奏分离完成！可将纯人声设为驱动或保留纯伴奏 BGM");
        } else {
          toast((payload && payload.error) || "AI 分离失败");
        }
        return true;
      }
      return false;
    },
  };

  document.addEventListener("DOMContentLoaded", wireDigitalHuman);
})();
