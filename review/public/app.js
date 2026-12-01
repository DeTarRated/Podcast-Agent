(function () {
  "use strict";

  const root = document.getElementById("app");
  const notice = document.getElementById("notice");
  const reviewCountBadge = document.getElementById("review-count-badge");
  const themeToggle = document.getElementById("theme-toggle");
  const shortcutsToggle = document.getElementById("shortcuts-toggle");
  const shortcutsModal = document.getElementById("shortcuts-modal");
  const shortcutsClose = document.getElementById("shortcuts-close");

  const playbackDock = document.getElementById("playback-dock");
  const playbackAudio = document.getElementById("playback-audio");
  const playbackFeed = document.getElementById("playback-feed");
  const playbackTitle = document.getElementById("playback-title");
  const playbackJump = document.getElementById("playback-jump");
  const playbackPlay = document.getElementById("playback-play");
  const playbackRew = document.getElementById("playback-rew");
  const playbackFwd = document.getElementById("playback-fwd");
  const playbackSeek = document.getElementById("playback-seek");
  const playbackMarkers = document.getElementById("playback-markers");
  const playbackCurrent = document.getElementById("playback-current");
  const playbackDuration = document.getElementById("playback-duration");
  const playbackRate = document.getElementById("playback-rate");
  const playbackMute = document.getElementById("playback-mute");
  const playbackClose = document.getElementById("playback-close");

  const RATES = [0.75, 1, 1.25, 1.5, 1.75, 2];
  const FEED_PALETTES = [
    ["#1a543f", "#2f7d5f"],
    ["#23476b", "#396d9e"],
    ["#7b4b24", "#b47d28"],
    ["#5e3252", "#8d507b"],
    ["#2d4f4f", "#4c807c"],
    ["#6e342d", "#a65449"],
  ];

  const STATUS_LABELS = {
    reviewing: "待审核",
    rejected: "已驳回重跑",
    approved: "已通过待交付",
    delivered: "已发布",
    discovered: "已发现",
    downloaded: "已下载",
    transcribed: "已转写",
    translated: "已翻译",
    failed: "失败",
    parked: "已挂起",
  };

  const PURPOSE_LABELS = {
    transcribe: "语音转写",
    translate: "字幕翻译",
    review: "译文复核",
    research: "专名调研",
    highlights: "看点生成",
    classify: "节目分类",
  };

  const USAGE_STATUS_LABELS = {
    success: "成功",
    failed: "失败",
    unknown: "待对账",
    intent: "进行中",
  };

  const operationKeys = new Map();
  let playbackSource = null;
  let playbackRoute = null;
  let playbackHighlights = [];
  let isScrubbing = false;
  let playerCleanup = null;
  let currentDetail = null;
  let currentLibraryDetail = null;
  let editing = null;
  let noticeTimer = null;

  const libraryState = { query: "", feed: "", sort: "newest" };
  const inboxState = { query: "", filter: "all" };

  /* ---------- Preferences & Utilities ---------- */

  function readPref(key, fallback) {
    try {
      const value = localStorage.getItem(key);
      return value === null ? fallback : value;
    } catch (_) {
      return fallback;
    }
  }

  function writePref(key, value) {
    try {
      localStorage.setItem(key, String(value));
    } catch (_) {}
  }

  function element(tag, options = {}, text) {
    const node = document.createElement(tag);
    if (options.className) node.className = options.className;
    if (options.attributes) {
      for (const [key, value] of Object.entries(options.attributes)) {
        if (value !== undefined && value !== null) node.setAttribute(key, String(value));
      }
    }
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function svgSearchIcon() {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "16");
    svg.setAttribute("height", "16");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    const circle = document.createElementNS(ns, "circle");
    circle.setAttribute("cx", "11");
    circle.setAttribute("cy", "11");
    circle.setAttribute("r", "7");
    const line = document.createElementNS(ns, "line");
    line.setAttribute("x1", "21");
    line.setAttribute("y1", "21");
    line.setAttribute("x2", "16.65");
    line.setAttribute("y2", "16.65");
    svg.append(circle, line);
    return svg;
  }

  function showNotice(message, kind = "error") {
    if (noticeTimer) {
      clearTimeout(noticeTimer);
      noticeTimer = null;
    }
    notice.className = `notice ${kind}`;
    const text = element("span", {}, message);
    const close = element("button", {
      className: "notice-close",
      attributes: { type: "button", "aria-label": "关闭提示" },
    }, "×");
    close.addEventListener("click", clearNotice);
    notice.replaceChildren(text, close);
    notice.hidden = false;
    if (kind === "success") {
      noticeTimer = setTimeout(clearNotice, 4500);
    }
  }

  function clearNotice() {
    if (noticeTimer) {
      clearTimeout(noticeTimer);
      noticeTimer = null;
    }
    notice.hidden = true;
    notice.replaceChildren();
  }

  function formatTime(milliseconds) {
    if (!Number.isFinite(milliseconds) || milliseconds < 0) return "00:00";
    const total = Math.floor(milliseconds / 1000);
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const seconds = total % 60;
    return hours > 0
      ? `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`
      : `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
  }

  function formatDurationLabel(seconds) {
    if (!Number.isFinite(seconds) || seconds <= 0) return "";
    const totalMins = Math.round(seconds / 60);
    if (totalMins < 1) return `${Math.round(seconds)} 秒`;
    const hours = Math.floor(totalMins / 60);
    const mins = totalMins % 60;
    if (hours > 0) return mins > 0 ? `${hours} 小时 ${mins} 分钟` : `${hours} 小时`;
    return `${mins} 分钟`;
  }

  function formatDate(value) {
    if (!value) return "未设置";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function formatShortDate(value) {
    if (!value) return "日期未知";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleDateString("zh-CN", { year: "numeric", month: "short", day: "numeric" });
  }

  function formatCountdown(isoTime) {
    if (!isoTime) return { label: "未设置倒计时", urgent: false };
    const target = new Date(isoTime).getTime();
    if (Number.isNaN(target)) return { label: `自动审批：${isoTime}`, urgent: false };
    const diffMs = target - Date.now();
    if (diffMs <= 0) return { label: "已到自动审批窗口", urgent: true };
    const totalMinutes = Math.ceil(diffMs / 60000);
    const hours = Math.floor(totalMinutes / 60);
    const minutes = totalMinutes % 60;
    const text = hours > 0 ? `约 ${hours} 小时 ${minutes} 分后自动审批` : `约 ${minutes} 分钟后自动审批`;
    return { label: text, urgent: diffMs < 2 * 3600 * 1000 };
  }

  function parseTimeInputToMs(raw) {
    const text = String(raw || "").trim();
    if (!text) return Number.NaN;
    if (text.includes(":")) {
      const parts = text.split(":").map((part) => Number(part));
      if (parts.some((n) => !Number.isFinite(n) || n < 0)) return Number.NaN;
      if (parts.length === 2) return Math.round((parts[0] * 60 + parts[1]) * 1000);
      if (parts.length === 3) return Math.round((parts[0] * 3600 + parts[1] * 60 + parts[2]) * 1000);
      return Number.NaN;
    }
    const seconds = Number(text);
    return Number.isFinite(seconds) && seconds >= 0 ? Math.round(seconds * 1000) : Number.NaN;
  }

  function hashString(value) {
    let hash = 0;
    const text = String(value || "");
    for (let i = 0; i < text.length; i += 1) {
      hash = (hash * 31 + text.charCodeAt(i)) >>> 0;
    }
    return hash;
  }

  const FEED_WORD_MAP = {
    premierleague: "Premier League",
    skysports: "Sky Sports",
    pl: "PL",
    efl: "EFL",
    fc: "FC",
    bbc: "BBC",
    f1: "F1",
    nba: "NBA",
    nfl: "NFL",
    ufc: "UFC",
    uk: "UK",
    us: "US",
  };

  function formatFeedName(rawFeed) {
    const value = String(rawFeed || "").trim();
    if (!value) return "未分类节目源";
    if (!/^https?:\/\//i.test(value)) return value;
    try {
      const parsed = new URL(value);
      const segments = parsed.pathname.split("/").filter(Boolean);
      let slug = segments.length > 0 ? segments[segments.length - 1] : parsed.hostname;
      slug = slug.replace(/\.(xml|rss|atom|json)$/i, "");
      if (slug === "feed" || slug === "rss" || slug === "podcast") {
        slug = segments.length > 1 ? segments[segments.length - 2] : parsed.hostname;
      }
      const words = decodeURIComponent(slug)
        .split(/[-_\s]+/)
        .filter(Boolean)
        .map((word) => {
          const lower = word.toLowerCase();
          if (FEED_WORD_MAP[lower]) return FEED_WORD_MAP[lower];
          return word.charAt(0).toUpperCase() + word.slice(1);
        });
      return words.join(" ") || parsed.hostname;
    } catch (_) {
      return value;
    }
  }

  function createFeedEmblem(feedName) {
    const name = formatFeedName(feedName);
    const [c1, c2] = FEED_PALETTES[hashString(name) % FEED_PALETTES.length];
    const words = name.replace(/[^A-Za-z0-9\u4e00-\u9fa5\s]/g, " ").trim().split(/\s+/).filter(Boolean);
    let monogram = "播";
    if (words.length >= 2 && /^[A-Za-z0-9]/.test(words[0])) {
      monogram = (words[0][0] + words[1][0]).toUpperCase();
    } else if (words.length >= 1) {
      monogram = words[0].slice(0, 2).toUpperCase();
    }
    const node = element("div", { className: "feed-emblem", attributes: { "aria-hidden": "true" } }, monogram);
    node.style.background = `linear-gradient(140deg, ${c1}, ${c2})`;
    return node;
  }

  function splitSpeakerPrefix(text) {
    const value = String(text || "");
    const bracket = /^\[([^\]]{1,24})\]\s*/.exec(value);
    if (bracket) return { speaker: bracket[1], body: value.slice(bracket[0].length) };
    const colon = /^((?:Speaker|SPEAKER|说话人|主持人|嘉宾)\s*[A-Za-z0-9_-]{0,8})[:：]\s*/.exec(value);
    if (colon) return { speaker: colon[1], body: value.slice(colon[0].length) };
    return { speaker: "", body: value };
  }

  function appendHighlightedText(parent, text, query) {
    const content = String(text || "");
    if (!query) {
      parent.append(document.createTextNode(content));
      return;
    }
    const lower = content.toLowerCase();
    const needle = query.toLowerCase();
    let offset = 0;
    while (offset < content.length) {
      const idx = lower.indexOf(needle, offset);
      if (idx < 0) {
        parent.append(document.createTextNode(content.slice(offset)));
        break;
      }
      if (idx > offset) parent.append(document.createTextNode(content.slice(offset, idx)));
      parent.append(element("mark", { className: "hl-match" }, content.slice(idx, idx + query.length)));
      offset = idx + query.length;
    }
  }

  function renderCueText(paragraph, text, query) {
    paragraph.replaceChildren();
    const { speaker, body } = splitSpeakerPrefix(text);
    if (speaker) {
      paragraph.append(element("span", { className: "speaker-tag" }, speaker));
    }
    appendHighlightedText(paragraph, body, query);
  }

  function setPageTitle(title) {
    document.title = `${title} · 播客译听`;
  }

  function updateActiveNav(section) {
    document.querySelectorAll(".nav-link[data-nav]").forEach((link) => {
      const active = link.dataset.nav === section;
      link.classList.toggle("active", active);
      if (active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
  }

  /* ---------- Theme & Shortcuts Modal ---------- */

  themeToggle?.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    writePref("podcast_theme", next);
  });

  function closeShortcutsModal() {
    if (shortcutsModal) shortcutsModal.hidden = true;
  }

  shortcutsToggle?.addEventListener("click", () => {
    if (shortcutsModal) shortcutsModal.hidden = !shortcutsModal.hidden;
  });
  shortcutsClose?.addEventListener("click", closeShortcutsModal);
  shortcutsModal?.addEventListener("click", (event) => {
    if (event.target === shortcutsModal) closeShortcutsModal();
  });

  /* ---------- Playback Dock Controller ---------- */

  function currentRate() {
    const saved = Number(readPref("podcast_rate", "1"));
    return RATES.includes(saved) ? saved : 1;
  }

  function applyRate(rate) {
    playbackAudio.playbackRate = rate;
    playbackRate.textContent = `${rate % 1 === 0 ? rate.toFixed(1) : rate}×`;
    writePref("podcast_rate", rate);
  }

  function renderDockMarkers() {
    playbackMarkers.replaceChildren();
    const duration = playbackAudio.duration;
    if (!Number.isFinite(duration) || duration <= 0 || playbackHighlights.length === 0) return;
    for (const item of playbackHighlights) {
      const pct = Math.max(0, Math.min(100, (item.timestampMs / 1000 / duration) * 100));
      const dot = element("span", { className: "dock-marker" });
      dot.style.left = `${pct}%`;
      playbackMarkers.append(dot);
    }
  }

  function updateDockUI() {
    const playing = !playbackAudio.paused && !playbackAudio.ended;
    playbackDock.classList.toggle("is-playing", playing);
    playbackDock.classList.toggle("is-muted", playbackAudio.muted || playbackAudio.volume === 0);
    playbackPlay.setAttribute("aria-label", playing ? "暂停" : "播放");
    playbackCurrent.textContent = formatTime(playbackAudio.currentTime * 1000);
    const duration = playbackAudio.duration;
    playbackDuration.textContent = Number.isFinite(duration) && duration > 0 ? formatTime(duration * 1000) : "--:--";
    if (!isScrubbing && Number.isFinite(duration) && duration > 0) {
      playbackSeek.value = String(Math.round((playbackAudio.currentTime / duration) * 1000));
    }
  }

  function seekToSeconds(seconds, autoplay = true) {
    const target = Math.max(0, seconds);
    const apply = () => {
      const max = Number.isFinite(playbackAudio.duration) ? playbackAudio.duration : target;
      playbackAudio.currentTime = Math.min(target, max);
      updateDockUI();
      if (autoplay) playbackAudio.play().catch(() => {});
    };
    if (playbackAudio.readyState >= 1) {
      apply();
    } else {
      const onLoaded = () => {
        playbackAudio.removeEventListener("loadedmetadata", onLoaded);
        apply();
      };
      playbackAudio.addEventListener("loadedmetadata", onLoaded);
      if (autoplay) playbackAudio.play().catch(() => {});
    }
  }

  function mountPlayback(source, title, options = {}) {
    const isNewSource = playbackSource !== source;
    playbackHighlights = Array.isArray(options.highlights) ? options.highlights : [];
    playbackRoute = options.route || playbackRoute;
    playbackFeed.textContent = options.feed || "正在播放";
    playbackTitle.textContent = title;
    playbackDock.hidden = false;

    if (isNewSource) {
      playbackSource = source;
      playbackAudio.src = source;
      playbackAudio.load();
      applyRate(currentRate());
      if (Number.isFinite(options.startAt) && options.startAt > 0) {
        seekToSeconds(options.startAt, Boolean(options.autoplay));
      } else {
        playbackAudio.currentTime = 0;
        if (options.autoplay) playbackAudio.play().catch(() => {});
      }
    } else {
      renderDockMarkers();
      if (Number.isFinite(options.startAt) && options.forceSeek) {
        seekToSeconds(options.startAt, Boolean(options.autoplay));
      }
    }
    updateDockUI();
    return playbackAudio;
  }

  applyRate(currentRate());

  playbackPlay.addEventListener("click", () => {
    if (playbackAudio.paused) playbackAudio.play().catch(() => {});
    else playbackAudio.pause();
  });

  playbackRew.addEventListener("click", () => {
    playbackAudio.currentTime = Math.max(0, playbackAudio.currentTime - 15);
    updateDockUI();
  });

  playbackFwd.addEventListener("click", () => {
    const max = Number.isFinite(playbackAudio.duration) ? playbackAudio.duration : playbackAudio.currentTime + 30;
    playbackAudio.currentTime = Math.min(max, playbackAudio.currentTime + 30);
    updateDockUI();
  });

  playbackRate.addEventListener("click", () => {
    const idx = RATES.indexOf(currentRate());
    applyRate(RATES[(idx + 1) % RATES.length]);
  });

  playbackMute.addEventListener("click", () => {
    playbackAudio.muted = !playbackAudio.muted;
    updateDockUI();
  });

  playbackJump.addEventListener("click", () => {
    if (playbackRoute && location.hash !== playbackRoute) {
      location.hash = playbackRoute;
    }
  });

  playbackSeek.addEventListener("input", () => {
    isScrubbing = true;
    const duration = playbackAudio.duration;
    if (Number.isFinite(duration) && duration > 0) {
      const target = (Number(playbackSeek.value) / 1000) * duration;
      playbackCurrent.textContent = formatTime(target * 1000);
    }
  });

  playbackSeek.addEventListener("change", () => {
    const duration = playbackAudio.duration;
    if (Number.isFinite(duration) && duration > 0) {
      playbackAudio.currentTime = (Number(playbackSeek.value) / 1000) * duration;
    }
    isScrubbing = false;
    updateDockUI();
  });

  playbackAudio.addEventListener("loadedmetadata", () => {
    applyRate(currentRate());
    renderDockMarkers();
    updateDockUI();
  });
  playbackAudio.addEventListener("timeupdate", updateDockUI);
  playbackAudio.addEventListener("play", updateDockUI);
  playbackAudio.addEventListener("pause", updateDockUI);
  playbackAudio.addEventListener("ended", updateDockUI);
  playbackAudio.addEventListener("volumechange", updateDockUI);

  playbackClose.addEventListener("click", () => {
    playbackAudio.pause();
    playbackAudio.removeAttribute("src");
    playbackAudio.load();
    playbackSource = null;
    playbackRoute = null;
    playbackHighlights = [];
    playbackDock.hidden = true;
    if (playerCleanup) playerCleanup();
    playerCleanup = null;
  });

  /* ---------- Global Keyboard Shortcuts ---------- */

  function isEditableTarget(target) {
    if (!target) return false;
    const tag = target.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
  }

  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      if (shortcutsModal && !shortcutsModal.hidden) {
        closeShortcutsModal();
        return;
      }
      if (editing && typeof editing.cancel === "function") {
        editing.cancel();
      }
      return;
    }

    if (isEditableTarget(event.target)) return;

    if (event.key === "/" && !event.metaKey && !event.ctrlKey) {
      const searchInput = document.querySelector("[data-shortcut-search]");
      if (searchInput) {
        event.preventDefault();
        searchInput.focus();
        searchInput.select();
      }
      return;
    }

    if (playbackDock.hidden) return;

    if (event.code === "Space") {
      event.preventDefault();
      if (playbackAudio.paused) playbackAudio.play().catch(() => {});
      else playbackAudio.pause();
    } else if (event.key === "ArrowLeft" || event.key === "j" || event.key === "J") {
      event.preventDefault();
      playbackAudio.currentTime = Math.max(0, playbackAudio.currentTime - 15);
      updateDockUI();
    } else if (event.key === "ArrowRight" || event.key === "l" || event.key === "L") {
      event.preventDefault();
      const max = Number.isFinite(playbackAudio.duration) ? playbackAudio.duration : playbackAudio.currentTime + 30;
      playbackAudio.currentTime = Math.min(max, playbackAudio.currentTime + 30);
      updateDockUI();
    } else if (event.key === "[") {
      const idx = RATES.indexOf(currentRate());
      if (idx > 0) applyRate(RATES[idx - 1]);
    } else if (event.key === "]") {
      const idx = RATES.indexOf(currentRate());
      if (idx >= 0 && idx < RATES.length - 1) applyRate(RATES[idx + 1]);
    }
  });

  /* ---------- API Layer ---------- */

  async function api(path, options = {}) {
    const headers = { Accept: "application/json" };
    if (options.body !== undefined) headers["Content-Type"] = "application/json";
    if (options.key) headers["Idempotency-Key"] = options.key;
    const response = await fetch(path, {
      method: options.method || "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      credentials: "same-origin",
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      const error = new Error(payload?.error?.message || `请求失败 (${response.status})`);
      error.status = response.status;
      error.code = payload?.error?.code;
      error.details = payload?.error?.details;
      throw error;
    }
    return payload;
  }

  function keyFor(scope) {
    if (!operationKeys.has(scope)) operationKeys.set(scope, crypto.randomUUID());
    return operationKeys.get(scope);
  }

  function mutation(path, scope, body) {
    return api(path, { method: "POST", body, key: keyFor(scope) });
  }

  function succeeded(scope) {
    operationKeys.delete(scope);
  }

  function handleError(error) {
    if (error.code === "override_conflict") {
      showNotice("修改已保存，但存在映射冲突；请查看冲突提示并处理后再审批。", "warning");
      editing = null;
      if (currentDetail) loadEpisode(currentDetail.episode_id);
      return;
    }
    showNotice(error.message || "操作失败");
    if (error.code === "stale_revision" && currentDetail) {
      editing = null;
      loadEpisode(currentDetail.episode_id);
    }
  }

  function renderLoading(message = "正在加载…") {
    const wrap = element("div", { className: "loading-state" });
    wrap.append(element("span", { className: "spinner", attributes: { "aria-hidden": "true" } }), element("p", { className: "muted" }, message));
    root.replaceChildren(wrap);
  }

  function actionButton(label, className, handler) {
    const button = element("button", { className: className || "secondary", attributes: { type: "button" } }, label);
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await handler();
      } catch (error) {
        handleError(error);
      } finally {
        button.disabled = false;
      }
    });
    return button;
  }

  async function refreshReviewBadge() {
    if (!reviewCountBadge) return;
    try {
      const result = await api("/api/review/episodes");
      const count = Number(result.count) || 0;
      reviewCountBadge.textContent = String(count);
      reviewCountBadge.hidden = count <= 0;
    } catch (_) {
      reviewCountBadge.hidden = true;
    }
  }

  /* ---------- Search Box Helper ---------- */

  function createSearchBox(placeholder, initialValue, onChange) {
    const box = element("div", { className: "search-box" });
    const input = element("input", {
      attributes: {
        type: "search",
        placeholder,
        value: initialValue || "",
        "data-shortcut-search": "1",
      },
    });
    const clear = element("button", {
      className: "search-clear",
      attributes: { type: "button", "aria-label": "清空搜索" },
    }, "×");
    clear.hidden = !initialValue;
    input.addEventListener("input", () => {
      clear.hidden = !input.value;
      onChange(input.value);
    });
    clear.addEventListener("click", () => {
      input.value = "";
      clear.hidden = true;
      onChange("");
      input.focus();
    });
    box.append(svgSearchIcon(), input, clear);
    return { box, input };
  }

  /* ---------- Library List View (#/library) ---------- */

  async function renderLibrary() {
    if (playerCleanup) playerCleanup();
    playerCleanup = null;
    currentDetail = null;
    currentLibraryDetail = null;
    editing = null;
    updateActiveNav("library");
    setPageTitle("私人播客库");
    renderLoading("正在打开节目库…");

    try {
      const result = await api("/api/library/episodes");
      const allItems = result.items || [];
      const totalSeconds = allItems.reduce((sum, item) => sum + (Number(item.duration_secs) || 0), 0);

      const feedCounts = new Map();
      for (const item of allItems) {
        const key = formatFeedName(item.feed);
        feedCounts.set(key, (feedCounts.get(key) || 0) + 1);
      }

      const hero = element("section", { className: "page-hero" });
      const heroCopy = element("div", {});
      heroCopy.append(
        element("span", { className: "hero-kicker" }, "Podcast Library · 译听与看点"),
        element("h1", {}, "私人播客库"),
        element("p", { className: "hero-subtitle" }, "按节目源与看点摘要快速挑期收听，内置时间轴导览与中英同步字幕。"),
      );
      const stats = element("div", { className: "hero-stats" });
      const countPill = element("span", { className: "stat-pill" });
      countPill.append(element("strong", {}, String(result.count)), element("span", {}, "期已发布"));
      stats.append(countPill);
      if (totalSeconds > 0) {
        const durPill = element("span", { className: "stat-pill" });
        durPill.append(element("strong", {}, formatDurationLabel(totalSeconds)), element("span", {}, "音频库"));
        stats.append(durPill);
      }
      hero.append(heroCopy, stats);

      const filterBar = element("div", { className: "filter-bar" });
      const { box: searchBox } = createSearchBox("搜索标题、节目源或看点摘要… (按 / 聚焦)", libraryState.query, (value) => {
        libraryState.query = value;
        paintGrid();
      });

      const sortSelect = element("select", { attributes: { "aria-label": "排序方式" } });
      for (const [value, label] of [
        ["newest", "最新发布"],
        ["oldest", "最早发布"],
        ["longest", "时长最长"],
      ]) {
        const option = element("option", { attributes: { value } }, label);
        option.selected = libraryState.sort === value;
        sortSelect.append(option);
      }
      sortSelect.addEventListener("change", () => {
        libraryState.sort = sortSelect.value;
        paintGrid();
      });
      filterBar.append(searchBox, sortSelect);

      const feedChips = element("div", { className: "chip-group" });
      feedChips.style.marginBottom = "18px";
      function renderFeedChips() {
        feedChips.replaceChildren();
        if (feedCounts.size <= 1) {
          feedChips.hidden = true;
          return;
        }
        feedChips.hidden = false;
        const allChip = element("button", {
          className: `filter-chip${libraryState.feed === "" ? " active" : ""}`,
          attributes: { type: "button" },
        }, `全部节目源 (${allItems.length})`);
        allChip.addEventListener("click", () => {
          libraryState.feed = "";
          renderFeedChips();
          paintGrid();
        });
        feedChips.append(allChip);
        for (const [feedName, count] of feedCounts.entries()) {
          const chip = element("button", {
            className: `filter-chip${libraryState.feed === feedName ? " active" : ""}`,
            attributes: { type: "button" },
          }, `${feedName} (${count})`);
          chip.addEventListener("click", () => {
            libraryState.feed = feedName;
            renderFeedChips();
            paintGrid();
          });
          feedChips.append(chip);
        }
      }
      renderFeedChips();

      const gridWrap = element("div", {});

      function paintGrid() {
        const q = libraryState.query.trim().toLowerCase();
        const filtered = allItems.filter((item) => {
          const feed = formatFeedName(item.feed);
          if (libraryState.feed && feed !== libraryState.feed) return false;
          if (!q) return true;
          const haystack = `${item.title || ""} ${feed} ${item.feed || ""} ${item.summary || ""}`.toLowerCase();
          return haystack.includes(q);
        });

        filtered.sort((a, b) => {
          if (libraryState.sort === "longest") {
            return (Number(b.duration_secs) || 0) - (Number(a.duration_secs) || 0);
          }
          const ta = a.published_at ? new Date(a.published_at).getTime() : 0;
          const tb = b.published_at ? new Date(b.published_at).getTime() : 0;
          return libraryState.sort === "oldest" ? ta - tb : tb - ta;
        });

        if (filtered.length === 0) {
          const empty = element("div", { className: "empty" });
          empty.append(
            element("strong", {}, allItems.length === 0 ? "节目库还没有已发布节目" : "没有匹配的节目"),
            element("p", { className: "muted" }, allItems.length === 0
              ? "新节目完成翻译并通过审核后，会自动出现在这里。"
              : "试试更换关键词或切换回「全部节目源」。"),
          );
          gridWrap.replaceChildren(empty);
          return;
        }

        const grid = element("div", { className: "library-grid" });
        for (const episode of filtered) {
          const card = element("a", {
            className: "lib-card",
            attributes: { href: `#/library/episodes/${episode.id}` },
          });

          const top = element("div", { className: "lib-card-top" });
          const heading = element("div", { className: "lib-card-heading" });
          const meta = element("div", { className: "lib-card-meta" });
          meta.append(
            element("span", { className: "lib-feed-name", attributes: { title: episode.feed || "" } }, formatFeedName(episode.feed)),
            element("span", {}, "·"),
            element("span", { attributes: { title: formatDate(episode.published_at) } }, formatShortDate(episode.published_at)),
          );
          const durationText = formatDurationLabel(episode.duration_secs);
          if (durationText) {
            meta.append(element("span", {}, "·"), element("span", {}, durationText));
          }
          heading.append(meta, element("h2", {}, episode.title || episode.guid));
          top.append(createFeedEmblem(episode.feed), heading);

          const summary = element("p", { className: "lib-summary" }, episode.summary || "本期看点摘要生成中，进入单期页即可收听与浏览同步字幕。");

          const progress = window.PodcastPlayer.loadProgress(`lib:${episode.id}`);
          const footer = element("div", { className: "lib-card-footer" });
          const leftBadges = element("div", { className: "badges" });
          if (episode.episode_status === "reviewing") {
            leftBadges.append(element("span", { className: "badge gold" }, "有修订待审核"));
          }
          if (progress) {
            leftBadges.append(element("span", { className: "badge mono" }, `已听 ${formatTime(progress.time * 1000)}`));
          } else {
            leftBadges.append(element("span", { className: "badge neutral" }, "含看点导览"));
          }
          footer.append(leftBadges, element("span", { className: "lib-cta" }, "看点与收听 →"));

          card.append(top, summary);
          if (progress && Number.isFinite(episode.duration_secs) && episode.duration_secs > 0) {
            const pct = Math.max(3, Math.min(100, (progress.time / episode.duration_secs) * 100));
            const bar = element("div", { className: "lib-progress-bar" });
            const fill = element("div", { className: "lib-progress-fill" });
            fill.style.width = `${pct}%`;
            bar.append(fill);
            card.append(bar);
          }
          card.append(footer);
          grid.append(card);
        }
        gridWrap.replaceChildren(grid);
      }

      paintGrid();
      root.replaceChildren(hero, filterBar, feedChips, gridWrap);
    } catch (error) {
      handleError(error);
      root.replaceChildren(element("div", { className: "empty" }, "节目库加载失败，请稍后刷新重试。"));
    }
  }

  /* ---------- Published Episode & Highlights View (#/library/episodes/:id) ---------- */

  function renderPublishedEpisode(detail, options = {}) {
    currentLibraryDetail = detail;
    updateActiveNav("library");
    const episodeTitle = detail.episode.title || detail.episode.guid;
    setPageTitle(`${episodeTitle} · 看点与字幕`);

    const storageKey = `lib:${detail.episode.id}`;
    const savedProgress = window.PodcastPlayer.loadProgress(storageKey);
    const initialSeek = Number.isFinite(options.startAt)
      ? options.startAt
      : savedProgress ? savedProgress.time : 0;

    const feedLabel = formatFeedName(detail.episode.feed);
    const audio = mountPlayback(detail.audio_url, episodeTitle, {
      feed: feedLabel,
      route: `#/library/episodes/${detail.episode.id}`,
      highlights: detail.highlights?.items || [],
      startAt: initialSeek,
      autoplay: Boolean(options.autoplay),
      forceSeek: Boolean(options.forceSeek),
    });

    const breadcrumb = element("a", { className: "breadcrumb", attributes: { href: "#/library" } }, "← 返回私人播客库");

    const hero = element("section", { className: "episode-hero-card" });
    const heroTop = element("div", { className: "episode-hero-top" });
    const heroMain = element("div", { className: "episode-hero-main" });
    const heroInfo = element("div", {});
    const metaRow = element("div", { className: "episode-meta-row" });
    metaRow.append(
      element("span", { className: "badge", attributes: { title: detail.episode.feed || "" } }, feedLabel),
      element("span", { attributes: { title: formatDate(detail.episode.published_at) } }, formatShortDate(detail.episode.published_at)),
    );
    const durLabel = formatDurationLabel(detail.episode.duration_secs);
    if (durLabel) metaRow.append(element("span", {}, "·"), element("span", {}, durLabel));
    metaRow.append(
      element("span", {}, "·"),
      element("span", {}, `${(detail.highlights?.items || []).length} 条看点`),
      element("span", {}, "·"),
      element("span", {}, `${detail.cues.length} 条字幕`),
    );
    heroInfo.append(metaRow, element("h1", {}, episodeTitle));
    heroMain.append(createFeedEmblem(detail.episode.feed), heroInfo);

    const statusBadges = element("div", { className: "badges" });
    statusBadges.append(element("span", { className: "badge" }, "已发布"));
    if (detail.current_revision_status === "reviewing") {
      statusBadges.append(element("span", { className: "badge gold" }, "新修订待审中"));
    }
    heroTop.append(heroMain, statusBadges);

    const heroActions = element("div", { className: "episode-hero-actions" });
    const playLabel = () => {
      if (playbackSource === detail.audio_url && !audio.paused) return "暂停收听";
      if (savedProgress && audio.currentTime < 2) return `继续收听 (${formatTime(savedProgress.time * 1000)})`;
      return "播放本期";
    };
    const playHeroBtn = element("button", { className: "primary", attributes: { type: "button" } }, playLabel());
    playHeroBtn.addEventListener("click", () => {
      if (audio.paused) {
        if (savedProgress && audio.currentTime < 2) seekToSeconds(savedProgress.time, true);
        else audio.play().catch(() => {});
      } else {
        audio.pause();
      }
    });
    const syncHeroPlayBtn = () => { playHeroBtn.textContent = playLabel(); };

    const downloadBtn = element("a", {
      className: "download-link",
      attributes: { href: detail.subtitle_url, download: "" },
    }, "下载中文 SRT");
    heroActions.append(playHeroBtn, downloadBtn);

    if (detail.highlights_url) {
      heroActions.append(element("a", {
        className: "download-link",
        attributes: { href: detail.highlights_url, target: "_blank", rel: "noopener" },
      }, "独立看点页 ↗"));
    }
    if (detail.current_revision_status === "reviewing") {
      heroActions.append(element("a", {
        className: "download-link",
        attributes: { href: `#/episodes/${detail.episode.id}` },
      }, "查看待审修订"));
    } else if (["approved", "delivered"].includes(detail.current_revision_status)) {
      heroActions.append(actionButton("再次编辑", "secondary", async () => {
        const scope = `revise:${detail.current_revision_id}`;
        await mutation(`/api/episodes/${detail.episode.id}/revisions`, scope, {
          baseRevisionId: detail.current_revision_id,
        });
        succeeded(scope);
        refreshReviewBadge();
        location.hash = `#/episodes/${detail.episode.id}`;
      }));
    }

    hero.append(heroTop, heroActions);

    const parts = [breadcrumb, hero];
    if (detail.current_revision_status === "reviewing") {
      parts.push(element("div", { className: "notice warning" }, "当前播放的是已发布旧版；新修订审核并交付完成后会自动无缝替换。"));
    }

    /* Mobile Tabs */
    const workspace = element("div", { className: "listen-workspace", attributes: { "data-mobile-tab": "highlights" } });
    const mobileTabs = element("div", { className: "mobile-tabs", attributes: { role: "tablist" } });
    const tabHighlights = element("button", {
      className: "mobile-tab active",
      attributes: { type: "button", role: "tab", "aria-selected": "true" },
    }, `本期看点 (${(detail.highlights?.items || []).length})`);
    const tabTranscript = element("button", {
      className: "mobile-tab",
      attributes: { type: "button", role: "tab", "aria-selected": "false" },
    }, `同步字幕 (${detail.cues.length})`);

    function setMobileTab(tab) {
      workspace.setAttribute("data-mobile-tab", tab);
      tabHighlights.classList.toggle("active", tab === "highlights");
      tabHighlights.setAttribute("aria-selected", String(tab === "highlights"));
      tabTranscript.classList.toggle("active", tab === "transcript");
      tabTranscript.setAttribute("aria-selected", String(tab === "transcript"));
    }
    tabHighlights.addEventListener("click", () => setMobileTab("highlights"));
    tabTranscript.addEventListener("click", () => setMobileTab("transcript"));
    mobileTabs.append(tabHighlights, tabTranscript);
    parts.push(mobileTabs);

    /* Left Column: Editorial Highlights Timeline */
    const highlightsCol = element("aside", { className: "highlights-column", attributes: { "aria-label": "本期看点导览" } });
    const highlightsCard = element("section", { className: "highlights-editorial" });
    const hlHeader = element("div", { className: "highlights-header" });
    const hlTitleWrap = element("div", { className: "highlights-title-wrap" });
    hlTitleWrap.append(element("span", { className: "editorial-dot" }), element("h2", {}, "本期看点"));

    const copyBtn = element("button", { className: "ghost-btn", attributes: { type: "button" } }, "复制看点");
    copyBtn.addEventListener("click", async () => {
      const lines = [
        `# ${episodeTitle}`,
        detail.episode.feed ? `节目源：${formatFeedName(detail.episode.feed)}` : "",
        "",
        detail.highlights?.summary || "",
        "",
        ...(detail.highlights?.items || []).map((item) => `- [${formatTime(item.timestampMs)}] ${item.text}`),
      ].filter((line, idx, arr) => !(line === "" && arr[idx - 1] === ""));
      try {
        await navigator.clipboard.writeText(lines.join("\n"));
        showNotice("看点摘要与时间轴已复制到剪贴板。", "success");
      } catch (_) {
        showNotice("当前环境不支持一键复制，请手动选择文本。", "warning");
      }
    });
    hlHeader.append(hlTitleWrap, copyBtn);
    highlightsCard.append(hlHeader);

    if (detail.highlights?.summary) {
      highlightsCard.append(element("blockquote", { className: "summary-quote" }, detail.highlights.summary));
    }

    const highlightItems = detail.highlights?.items || [];
    const timelineList = element("ul", { className: "timeline-list" });
    const highlightElements = [];

    if (highlightItems.length === 0) {
      timelineList.append(element("li", { className: "muted" }, "本期暂无结构化看点条目。"));
    }

    let playerController = null;
    for (const item of highlightItems) {
      const li = element("li", { className: "timeline-item" });
      const cardBtn = element("button", { className: "timeline-card", attributes: { type: "button" } });
      const head = element("div", { className: "timeline-card-head" });
      head.append(
        element("span", { className: "timeline-time" }, formatTime(item.timestampMs)),
        element("span", { className: "timeline-playing-tag" }, "当前章节"),
      );
      cardBtn.append(head, element("span", { className: "timeline-text" }, item.text));
      cardBtn.addEventListener("click", () => {
        seekToSeconds(item.timestampMs / 1000, true);
        if (playerController) {
          setTimeout(() => playerController.scrollToActive(), 80);
        }
      });
      li.append(cardBtn);
      timelineList.append(li);
      highlightElements.push(li);
    }
    highlightsCard.append(timelineList);

    const signedNote = element("div", { className: "signed-note" });
    signedNote.append(element("span", {}, `签名资源有效期约 ${Math.round(detail.expires_seconds / 60)} 分钟`));
    const refreshLinkBtn = actionButton("刷新链接", "link-button", async () => {
      const resumeAt = audio.currentTime;
      const wasPlaying = !audio.paused;
      const refreshed = await api(`/api/library/episodes/${detail.episode.id}`);
      renderPublishedEpisode(refreshed, { startAt: resumeAt, autoplay: wasPlaying, forceSeek: true });
      showNotice("已重新签发音频与字幕链接。", "success");
    });
    signedNote.append(refreshLinkBtn);
    highlightsCard.append(signedNote);
    highlightsCol.append(highlightsCard);

    /* Right Column: Synchronized Transcript */
    const transcriptCol = element("section", { className: "transcript-column", attributes: { "aria-label": "同步字幕" } });
    const toolbar = element("div", { className: "transcript-toolbar" });

    const showSourceInit = readPref("podcast_lib_show_source", "0") === "1";
    const autoFollowInit = readPref("podcast_auto_follow", "1") !== "0";

    const cueList = element("div", {
      className: `cue-list${showSourceInit ? "" : " hide-source"}`,
      attributes: { "aria-label": "字幕列表" },
    });

    const searchMeta = element("span", { className: "search-meta" });
    const cueNodes = [];
    const cueElements = [];

    for (const cue of detail.cues) {
      const card = element("article", { className: "cue", attributes: { "data-entry": String(cue.entry_number) } });
      const timeBtn = element("button", { className: "time-button", attributes: { type: "button" } }, formatTime(cue.start_ms));
      const jumpAndPlay = () => seekToSeconds(cue.start_ms / 1000, true);
      timeBtn.addEventListener("click", jumpAndPlay);

      const body = element("div", { className: "cue-body" });
      body.addEventListener("click", jumpAndPlay);
      const targetP = element("p", { className: "target-text" });
      const sourceP = element("p", { className: "source-text" });
      renderCueText(targetP, cue.text, "");
      renderCueText(sourceP, cue.source_text, "");
      body.append(targetP, sourceP);

      card.append(timeBtn, body);
      cueList.append(card);
      cueElements.push(card);
      cueNodes.push({ cue, card, targetP, sourceP });
    }

    function applyCueSearch(rawQuery) {
      const q = rawQuery.trim();
      const needle = q.toLowerCase();
      let matched = 0;
      for (const item of cueNodes) {
        const hit = !needle
          || item.cue.text.toLowerCase().includes(needle)
          || item.cue.source_text.toLowerCase().includes(needle);
        item.card.classList.toggle("is-search-hidden", !hit);
        if (hit) {
          matched += 1;
          renderCueText(item.targetP, item.cue.text, q);
          renderCueText(item.sourceP, item.cue.source_text, q);
        }
      }
      searchMeta.textContent = q ? `命中 ${matched} / ${cueNodes.length} 条` : "";
    }

    const { box: cueSearchBox } = createSearchBox("搜索字幕内容… (/)", "", applyCueSearch);

    const controls = element("div", { className: "transcript-controls" });
    const sourceLabel = element("label", { className: "toggle-switch" });
    const sourceCheckbox = element("input", { attributes: { type: "checkbox" } });
    sourceCheckbox.checked = showSourceInit;
    sourceCheckbox.addEventListener("change", () => {
      cueList.classList.toggle("hide-source", !sourceCheckbox.checked);
      writePref("podcast_lib_show_source", sourceCheckbox.checked ? "1" : "0");
    });
    sourceLabel.append(sourceCheckbox, element("span", {}, "英文原文"));

    const followLabel = element("label", { className: "toggle-switch" });
    const followCheckbox = element("input", { attributes: { type: "checkbox" } });
    followCheckbox.checked = autoFollowInit;
    followLabel.append(followCheckbox, element("span", {}, "自动跟随"));

    const jumpActiveBtn = element("button", {
      className: "jump-active-btn",
      attributes: { type: "button", hidden: "" },
    }, "回到当前播放");
    jumpActiveBtn.addEventListener("click", () => {
      if (playerController) playerController.scrollToActive();
    });

    controls.append(searchMeta, sourceLabel, followLabel, jumpActiveBtn);
    toolbar.append(cueSearchBox, controls);
    transcriptCol.append(toolbar, cueList);

    workspace.append(highlightsCol, transcriptCol);
    parts.push(workspace);

    if (playerCleanup) playerCleanup();
    playerController = window.PodcastPlayer.mount(audio, detail.cues, cueElements, {
      autoFollow: autoFollowInit,
      highlights: highlightItems,
      highlightElements,
      highlightsContainer: highlightsCol,
      storageKey,
      onFollowPauseChange(paused) {
        jumpActiveBtn.hidden = !paused;
      },
    });
    followCheckbox.addEventListener("change", () => {
      writePref("podcast_auto_follow", followCheckbox.checked ? "1" : "0");
      playerController.setAutoFollow(followCheckbox.checked);
    });
    audio.addEventListener("play", syncHeroPlayBtn);
    audio.addEventListener("pause", syncHeroPlayBtn);
    playerCleanup = () => {
      audio.removeEventListener("play", syncHeroPlayBtn);
      audio.removeEventListener("pause", syncHeroPlayBtn);
      playerController.destroy();
    };

    root.replaceChildren(...parts);
  }

  async function loadLibraryEpisode(episodeId, seekSeconds) {
    renderLoading("正在加载看点与同步字幕…");
    try {
      const detail = await api(`/api/library/episodes/${episodeId}`);
      renderPublishedEpisode(detail, {
        startAt: Number.isFinite(seekSeconds) ? seekSeconds : undefined,
        autoplay: Number.isFinite(seekSeconds),
        forceSeek: Number.isFinite(seekSeconds),
      });
    } catch (error) {
      handleError(error);
      root.replaceChildren(element("div", { className: "empty" }, "已发布节目加载失败。"));
    }
  }

  /* ---------- Review Inbox (#/review) ---------- */

  async function renderInbox() {
    if (playerCleanup) playerCleanup();
    playerCleanup = null;
    currentDetail = null;
    currentLibraryDetail = null;
    editing = null;
    updateActiveNav("review");
    setPageTitle("待审核节目");
    renderLoading("正在加载审核箱…");

    try {
      const result = await api("/api/review/episodes");
      const allItems = result.items || [];
      if (reviewCountBadge) {
        reviewCountBadge.textContent = String(result.count || 0);
        reviewCountBadge.hidden = !result.count;
      }

      const hero = element("section", { className: "page-hero" });
      const heroCopy = element("div", {});
      heroCopy.append(
        element("span", { className: "hero-kicker" }, "Review Inbox · 校对与审批"),
        element("h1", {}, "审核箱"),
        element("p", { className: "hero-subtitle" }, "抽检译文、定点修改或按范围驳回；窗口到期未处理将自动审批发布。"),
      );
      const stats = element("div", { className: "hero-stats" });
      const countPill = element("span", { className: "stat-pill" });
      countPill.append(element("strong", {}, String(result.count)), element("span", {}, "期待处理"));
      stats.append(countPill);
      const conflictTotal = allItems.filter((ep) => ep.has_conflicts).length;
      if (conflictTotal > 0) {
        const confPill = element("span", { className: "stat-pill" });
        confPill.append(element("strong", {}, String(conflictTotal)), element("span", {}, "期有冲突"));
        stats.append(confPill);
      }
      const deliveryFailedTotal = allItems.filter((ep) => ep.delivery_status === "failed").length;
      if (deliveryFailedTotal > 0) {
        const failPill = element("span", { className: "stat-pill" });
        failPill.append(element("strong", {}, String(deliveryFailedTotal)), element("span", {}, "期交付失败"));
        stats.append(failPill);
      }
      hero.append(heroCopy, stats);

      const filterBar = element("div", { className: "filter-bar" });
      const { box: searchBox } = createSearchBox("搜索待审节目标题或节目源…", inboxState.query, (value) => {
        inboxState.query = value;
        paintList();
      });

      const chips = element("div", { className: "chip-group" });
      const filterDefs = [
        ["all", "全部"],
        ["reviewing", "待审核"],
        ["conflicts", "有冲突"],
        ["delivery_failed", "交付失败"],
        ["rejected", "已驳回"],
        ["approved", "待交付"],
      ];
      function renderFilterChips() {
        chips.replaceChildren();
        for (const [key, label] of filterDefs) {
          const btn = element("button", {
            className: `filter-chip${inboxState.filter === key ? " active" : ""}`,
            attributes: { type: "button" },
          }, label);
          btn.addEventListener("click", () => {
            inboxState.filter = key;
            renderFilterChips();
            paintList();
          });
          chips.append(btn);
        }
      }
      renderFilterChips();
      filterBar.append(searchBox, chips);

      const listWrap = element("div", {});

      function paintList() {
        const q = inboxState.query.trim().toLowerCase();
        const filtered = allItems.filter((ep) => {
          if (inboxState.filter === "conflicts" && !ep.has_conflicts) return false;
          if (inboxState.filter === "delivery_failed" && ep.delivery_status !== "failed") return false;
          if (["reviewing", "rejected", "approved"].includes(inboxState.filter) && ep.status !== inboxState.filter) return false;
          if (!q) return true;
          return `${ep.title || ""} ${formatFeedName(ep.feed)} ${ep.feed || ""}`.toLowerCase().includes(q);
        });

        if (filtered.length === 0) {
          const empty = element("div", { className: "empty" });
          empty.append(
            element("strong", {}, allItems.length === 0 ? "审核箱已清空" : "没有符合条件的节目"),
            element("p", { className: "muted" }, allItems.length === 0
              ? "当前没有待审核或待交付节目，去节目库听听已发布的播客吧。"
              : "尝试切换筛选状态或清空搜索关键词。"),
          );
          listWrap.replaceChildren(empty);
          return;
        }

        const list = element("div", { className: "episode-list" });
        for (const episode of filtered) {
          const link = element("a", {
            className: "episode-card",
            attributes: { href: `#/episodes/${episode.id}` },
          });
          const body = element("div", { className: "episode-card-body" });
          body.append(
            element("h2", {}, episode.title || episode.guid),
            element("p", { className: "muted", attributes: { title: episode.feed || "" } }, `${formatFeedName(episode.feed)} · 发布于 ${formatDate(episode.published_at)}`),
          );
          if (episode.delivery_status === "failed" && episode.delivery_error) {
            body.append(element("p", {
              className: "muted",
              attributes: { style: "margin-top:6px;color:var(--danger-text);font-size:12.5px;" },
            }, `交付失败原因：${episode.delivery_error}`));
          }

          const meta = element("div", { className: "badges" });
          const statusClass = episode.status === "rejected" ? "badge gold" : "badge";
          meta.append(element("span", { className: statusClass }, STATUS_LABELS[episode.status] || episode.status));
          if (episode.delivery_status === "failed") {
            meta.append(element("span", {
              className: "badge danger",
              attributes: { title: episode.delivery_error || "交付阶段出错，未自动重试" },
            }, "交付失败"));
          }
          if (episode.has_conflicts) {
            meta.append(element("span", { className: "badge danger" }, "存在冲突"));
          }
          if (episode.auto_approve_paused) {
            meta.append(element("span", { className: "badge neutral" }, "已保留待审"));
          } else if (episode.auto_approve_at && episode.status === "reviewing") {
            const cd = formatCountdown(episode.auto_approve_at);
            meta.append(element("span", {
              className: cd.urgent ? "badge gold" : "badge neutral",
              attributes: { title: `预计自动审批时间：${formatDate(episode.auto_approve_at)}` },
            }, cd.label));
          }
          link.append(body, meta);
          list.append(link);
        }
        listWrap.replaceChildren(list);
      }

      paintList();
      root.replaceChildren(hero, filterBar, listWrap);
    } catch (error) {
      handleError(error);
      root.replaceChildren(element("div", { className: "empty" }, "审核箱加载失败。"));
    }
  }

  /* ---------- Review Detail (#/episodes/:id) ---------- */

  function renderConflictPanel(detail, audio, scrollToTime) {
    if (!detail.has_conflicts) return null;
    const panel = element("section", { className: "panel conflict-panel" });
    panel.append(
      element("h2", {}, `需要处理的映射冲突 (${detail.conflicts.length})`),
      element("p", { className: "muted" }, "存在未解决冲突时，人工与自动审批都会被安全阻止。点击时间点可定位排查。"),
    );
    for (const conflict of detail.conflicts) {
      const row = element("div", { className: "conflict-item" });
      row.append(element("span", {}, `修改 #${conflict.override_id}：${conflict.reason}`));
      const jumpBtn = element("button", { className: "time-button", attributes: { type: "button" } },
        `${formatTime(conflict.target_start_ms)} – ${formatTime(conflict.target_end_ms)}`);
      jumpBtn.addEventListener("click", () => {
        seekToSeconds((conflict.target_start_ms || 0) / 1000, true);
        scrollToTime(conflict.target_start_ms || 0);
      });
      row.append(jumpBtn);
      panel.append(row);
    }
    return panel;
  }

  function renderEpisode(detail, focusEntry) {
    currentDetail = detail;
    updateActiveNav("review");
    const episodeTitle = detail.episode.title || detail.episode.guid;
    setPageTitle(`审核 · ${episodeTitle}`);

    const reviewFeedLabel = formatFeedName(detail.episode.feed);
    const audio = mountPlayback(`/api/episodes/${detail.episode_id}/audio`, episodeTitle, {
      feed: `审核校对 · ${reviewFeedLabel}`,
      route: `#/episodes/${detail.episode_id}`,
    });

    const breadcrumb = element("a", { className: "breadcrumb", attributes: { href: "#/review" } }, "← 返回审核箱");

    const hero = element("section", { className: "episode-hero-card" });
    const heroTop = element("div", { className: "episode-hero-top" });
    const heroInfo = element("div", {});
    const metaRow = element("div", { className: "episode-meta-row" });
    metaRow.append(
      element("span", { className: "badge neutral", attributes: { title: detail.episode.feed || "" } }, reviewFeedLabel),
      element("span", {}, formatDate(detail.episode.published_at)),
      element("span", {}, "·"),
      element("span", {}, `${detail.cues.length} 条字幕`),
    );
    heroInfo.append(metaRow, element("h1", {}, episodeTitle));

    const statusBadges = element("div", { className: "badges" });
    statusBadges.append(element("span", { className: detail.status === "rejected" ? "badge gold" : "badge" }, STATUS_LABELS[detail.status] || detail.status));
    if (detail.has_conflicts) {
      statusBadges.append(element("span", { className: "badge danger" }, "存在冲突"));
    }
    heroTop.append(heroInfo, statusBadges);

    const controlRow = element("div", { className: "episode-hero-actions" });
    if (detail.status === "reviewing") {
      const approveBtn = actionButton("通过并交付", "primary", async () => {
        if (editing?.dirty && !window.confirm("当前有未保存的字幕编辑，确定直接审批吗？")) return;
        const scope = `approve:${detail.revision_id}`;
        await mutation(`/api/episodes/${detail.episode_id}/approve`, scope, { baseRevisionId: detail.revision_id });
        succeeded(scope);
        editing = null;
        showNotice("审批已通过，系统将在交付队列中生成看点并发布。", "success");
        refreshReviewBadge();
        await loadEpisode(detail.episode_id);
      });
      if (detail.has_conflicts) {
        approveBtn.title = "请先解决映射冲突后再审批";
      }
      controlRow.append(
        approveBtn,
        detail.auto_approve_paused
          ? actionButton("恢复 12 小时倒计时", "secondary", async () => {
              const scope = `resume:${detail.revision_id}`;
              await mutation(`/api/episodes/${detail.episode_id}/resume`, scope, { baseRevisionId: detail.revision_id });
              succeeded(scope);
              showNotice("已恢复自动审批倒计时。", "success");
              await loadEpisode(detail.episode_id);
            })
          : actionButton("保留待审", "secondary", async () => {
              const scope = `hold:${detail.revision_id}`;
              await mutation(`/api/episodes/${detail.episode_id}/hold`, scope, { baseRevisionId: detail.revision_id });
              succeeded(scope);
              showNotice("已暂停自动审批，可随时慢慢校对。", "success");
              await loadEpisode(detail.episode_id);
            }),
      );
    }
    if (["approved", "delivered"].includes(detail.status)) {
      controlRow.append(actionButton("再次编辑", "secondary", async () => {
        const scope = `revise:${detail.revision_id}`;
        await mutation(`/api/episodes/${detail.episode_id}/revisions`, scope, { baseRevisionId: detail.revision_id });
        succeeded(scope);
        refreshReviewBadge();
        await loadEpisode(detail.episode_id);
      }));
    }
    if (detail.current_delivery) {
      controlRow.append(element("a", {
        className: "download-link",
        attributes: { href: `#/library/episodes/${detail.episode_id}` },
      }, "查看已发布版本"));
    }

    const countdownText = detail.auto_approve_paused
      ? "已保留待审 · 自动审批已暂停"
      : detail.auto_approve_at && detail.status === "reviewing"
        ? `${formatCountdown(detail.auto_approve_at).label}（${formatDate(detail.auto_approve_at)}）`
        : `当前状态：${STATUS_LABELS[detail.status] || detail.status}`;

    const variantGroup = element("div", { className: "segmented", attributes: { role: "group", "aria-label": "字幕分条版本" } });
    for (const [variant, label] of [["review", "复核版"], ["split", "重切分版"]]) {
      const available = detail.candidates.some((candidate) => candidate.step === variant);
      const btn = element("button", {
        className: detail.variant === variant ? "active" : "",
        attributes: { type: "button" },
      }, label);
      btn.disabled = !available || detail.status !== "reviewing" || detail.variant === variant;
      btn.addEventListener("click", async () => {
        if (editing?.dirty && !window.confirm("切换版本会放弃当前未保存的编辑，是否继续？")) return;
        const scope = `variant:${detail.revision_id}:${variant}`;
        try {
          await mutation(`/api/episodes/${detail.episode_id}/variant`, scope, {
            baseRevisionId: detail.revision_id,
            variant,
          });
          succeeded(scope);
          editing = null;
          showNotice(`已切换到「${label}」。`, "success");
          await loadEpisode(detail.episode_id);
        } catch (error) {
          handleError(error);
        }
      });
      variantGroup.append(btn);
    }

    const metaControlBar = element("div", { className: "panel review-control-grid" });
    metaControlBar.append(element("div", { className: "muted" }, countdownText), variantGroup);

    hero.append(heroTop, controlRow);

    /* Reject & Rerun Panel with Visual Range Selection */
    let rejectStartInput = null;
    let rejectEndInput = null;
    let rejectPanel = null;
    const cueCardsMap = new Map();

    function highlightSelectedRange() {
      const startMs = rejectStartInput ? parseTimeInputToMs(rejectStartInput.value) : Number.NaN;
      const endMs = rejectEndInput ? parseTimeInputToMs(rejectEndInput.value) : Number.NaN;
      const valid = rejectPanel?.open && Number.isFinite(startMs) && Number.isFinite(endMs) && endMs > startMs;
      for (const { cue, card } of cueCardsMap.values()) {
        const inside = valid && cue.end_ms > startMs && cue.start_ms < endMs;
        card.classList.toggle("is-range-selected", inside);
      }
    }

    if (detail.status === "reviewing") {
      rejectPanel = element("details", { className: "panel reject-details" });
      const summary = element("summary", {});
      summary.append(
        element("span", {}, "按时间范围驳回重跑"),
        element("span", { className: "muted" }, "展开后可从播放器或字幕行点选范围"),
      );
      const body = element("div", { className: "reject-body" });
      const reasonInput = element("input", {
        attributes: { type: "text", maxlength: "2000", placeholder: "请填写驳回原因（例如：专名译错、某段漏翻或语序生硬）" },
      });

      const defaultStart = detail.cues[0] ? formatTime(detail.cues[0].start_ms) : "00:00";
      const defaultEnd = detail.cues[Math.min(5, Math.max(0, detail.cues.length - 1))]
        ? formatTime(detail.cues[Math.min(5, Math.max(0, detail.cues.length - 1))].end_ms)
        : "00:30";

      rejectStartInput = element("input", { attributes: { type: "text", value: defaultStart, placeholder: "MM:SS 或秒数" } });
      rejectEndInput = element("input", { attributes: { type: "text", value: defaultEnd, placeholder: "MM:SS 或秒数" } });
      rejectStartInput.addEventListener("input", highlightSelectedRange);
      rejectEndInput.addEventListener("input", highlightSelectedRange);

      const startNowBtn = element("button", { className: "secondary", attributes: { type: "button" } }, "取当前播放");
      startNowBtn.addEventListener("click", () => {
        rejectStartInput.value = formatTime(audio.currentTime * 1000);
        highlightSelectedRange();
      });
      const endNowBtn = element("button", { className: "secondary", attributes: { type: "button" } }, "取当前播放");
      endNowBtn.addEventListener("click", () => {
        rejectEndInput.value = formatTime(audio.currentTime * 1000);
        highlightSelectedRange();
      });

      const rangeGrid = element("div", { className: "range-grid" });
      const f1 = element("div", { className: "range-field" });
      const r1 = element("div", { className: "range-input-row" });
      r1.append(rejectStartInput, startNowBtn);
      f1.append(element("label", {}, "开始时间 (MM:SS 或秒)"), r1);

      const f2 = element("div", { className: "range-field" });
      const r2 = element("div", { className: "range-input-row" });
      r2.append(rejectEndInput, endNowBtn);
      f2.append(element("label", {}, "结束时间 (MM:SS 或秒)"), r2);

      rangeGrid.append(f1, f2);

      const submitReject = actionButton("提交驳回重跑", "danger-button", async () => {
        const reason = reasonInput.value.trim();
        const startMs = parseTimeInputToMs(rejectStartInput.value);
        const endMs = parseTimeInputToMs(rejectEndInput.value);
        if (!reason) {
          showNotice("请先填写驳回原因。", "warning");
          reasonInput.focus();
          return;
        }
        if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs <= startMs) {
          showNotice("请填写有效的起止时间，且结束时间需晚于开始时间。", "warning");
          return;
        }
        const scope = `reject:${detail.revision_id}`;
        await mutation(`/api/episodes/${detail.episode_id}/reject`, scope, {
          baseRevisionId: detail.revision_id,
          reason,
          ranges: [{ startMs, endMs }],
        });
        succeeded(scope);
        showNotice("驳回请求已提交，等待执行层局部重跑。", "success");
        refreshReviewBadge();
        await loadEpisode(detail.episode_id);
      });

      const rejectFooter = element("div", { className: "actions" });
      rejectFooter.append(submitReject, element("span", { className: "muted" }, "局部重跑后，已保存的人工修改会自动保留。"));

      body.append(reasonInput, rangeGrid, rejectFooter);
      rejectPanel.append(summary, body);
      rejectPanel.addEventListener("toggle", () => {
        cueList.classList.toggle("range-picking", rejectPanel.open);
        highlightSelectedRange();
      });
    }

    /* Subtitle Toolbar + Cue List with Inline Editor */
    const showSourceInit = readPref("podcast_rev_show_source", "1") !== "0";
    const autoFollowInit = readPref("podcast_auto_follow", "1") !== "0";

    const toolbar = element("div", { className: "transcript-toolbar" });
    const searchMeta = element("span", { className: "search-meta" });

    const cueList = element("section", {
      className: `cue-list${showSourceInit ? "" : " hide-source"}`,
      attributes: { "aria-label": "双语字幕校对列表" },
    });
    const cueElements = [];
    const cueNodes = [];

    function closeInlineEditor(force = false) {
      if (!editing) return true;
      if (!force && editing.dirty && !window.confirm("放弃当前未保存的修改吗？")) return false;
      if (editing.editorEl) editing.editorEl.remove();
      if (editing.card) editing.card.classList.remove("is-editing");
      editing = null;
      return true;
    }

    function openInlineEditor(cue, card) {
      if (editing?.cue?.entry_number === cue.entry_number) return;
      if (!closeInlineEditor(false)) return;

      card.classList.add("is-editing");
      const editor = element("div", { className: "inline-editor" });
      const meta = element("div", { className: "inline-editor-meta" });
      const charCount = element("span", {}, `${cue.text.length} / 5000`);
      const replayBtn = element("button", { className: "link-button", attributes: { type: "button" } }, "试听本句");
      replayBtn.addEventListener("click", () => seekToSeconds(cue.start_ms / 1000, true));
      meta.append(
        element("span", {}, `编辑第 ${cue.entry_number} 条（${formatTime(cue.start_ms)} – ${formatTime(cue.end_ms)}）`),
        replayBtn,
        charCount,
      );

      const textarea = element("textarea", { attributes: { rows: "3", maxlength: "5000" } });
      textarea.value = cue.text;
      textarea.addEventListener("input", () => {
        if (editing) editing.dirty = textarea.value !== cue.text;
        charCount.textContent = `${textarea.value.length} / 5000`;
      });

      const saveFn = async () => {
        const afterText = textarea.value;
        const scope = `override:${detail.revision_id}:${cue.entry_number}`;
        await mutation(`/api/episodes/${detail.episode_id}/overrides`, scope, {
          baseRevisionId: detail.revision_id,
          baseEntryNumber: cue.entry_number,
          sourceArtifactId: cue.source_artifact_id,
          startMs: cue.start_ms,
          endMs: cue.end_ms,
          sourceText: cue.source_text,
          afterText,
        });
        succeeded(scope);
        closeInlineEditor(true);
        showNotice(`第 ${cue.entry_number} 条译文已保存。`, "success");
        await loadEpisode(detail.episode_id, { scrollToEntry: cue.entry_number });
      };

      const saveBtn = actionButton("保存修改 (⌘/Ctrl+Enter)", "primary", saveFn);
      const cancelBtn = element("button", { className: "secondary", attributes: { type: "button" } }, "取消 (Esc)");
      cancelBtn.addEventListener("click", () => closeInlineEditor(false));

      textarea.addEventListener("keydown", (event) => {
        if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
          event.preventDefault();
          saveBtn.click();
        }
      });

      const actionsRow = element("div", { className: "actions" });
      actionsRow.append(saveBtn, cancelBtn);
      editor.append(meta, textarea, actionsRow);
      card.append(editor);

      editing = {
        cue,
        card,
        editorEl: editor,
        dirty: false,
        cancel: () => closeInlineEditor(false),
      };
      textarea.focus();
      textarea.setSelectionRange(textarea.value.length, textarea.value.length);
    }

    for (const cue of detail.cues) {
      const card = element("article", { className: "cue", attributes: { "data-entry": String(cue.entry_number) } });
      const timeBtn = element("button", { className: "time-button", attributes: { type: "button" } }, formatTime(cue.start_ms));
      const jumpAndPlay = () => seekToSeconds(cue.start_ms / 1000, true);
      timeBtn.addEventListener("click", jumpAndPlay);

      const body = element("div", { className: "cue-body" });
      body.addEventListener("click", jumpAndPlay);
      const targetP = element("p", { className: "target-text" });
      const sourceP = element("p", { className: "source-text" });
      renderCueText(targetP, cue.text, "");
      renderCueText(sourceP, cue.source_text, "");
      body.append(targetP, sourceP);

      card.append(timeBtn, body);

      if (detail.status === "reviewing") {
        const actionsCol = element("div", { className: "cue-actions" });
        const editBtn = element("button", { className: "link-button", attributes: { type: "button" } }, "修改");
        editBtn.addEventListener("click", () => openInlineEditor(cue, card));
        actionsCol.append(editBtn);

        const setStartBtn = element("button", { className: "ghost-btn cue-range-btn", attributes: { type: "button", title: "设为驳回起点" } }, "设为起点");
        setStartBtn.addEventListener("click", () => {
          if (rejectPanel) rejectPanel.open = true;
          if (rejectStartInput) rejectStartInput.value = formatTime(cue.start_ms);
          highlightSelectedRange();
          showNotice(`已将 ${formatTime(cue.start_ms)} 设为驳回起点。`, "success");
        });
        const setEndBtn = element("button", { className: "ghost-btn cue-range-btn", attributes: { type: "button", title: "设为驳回终点" } }, "设为终点");
        setEndBtn.addEventListener("click", () => {
          if (rejectPanel) rejectPanel.open = true;
          if (rejectEndInput) rejectEndInput.value = formatTime(cue.end_ms);
          highlightSelectedRange();
          showNotice(`已将 ${formatTime(cue.end_ms)} 设为驳回终点。`, "success");
        });
        actionsCol.append(setStartBtn, setEndBtn);
        card.append(actionsCol);
      }

      cueList.append(card);
      cueElements.push(card);
      cueNodes.push({ cue, card, targetP, sourceP });
      cueCardsMap.set(cue.entry_number, { cue, card });
    }

    function scrollToTime(ms) {
      const idx = window.PodcastPlayer.findCue(detail.cues, ms);
      const target = idx >= 0 ? cueElements[idx] : cueElements.find((_, i) => detail.cues[i].start_ms >= ms);
      target?.scrollIntoView({ behavior: "smooth", block: "center" });
    }

    function applyReviewSearch(rawQuery) {
      const q = rawQuery.trim();
      const needle = q.toLowerCase();
      let matched = 0;
      for (const item of cueNodes) {
        const hit = !needle
          || item.cue.text.toLowerCase().includes(needle)
          || item.cue.source_text.toLowerCase().includes(needle);
        item.card.classList.toggle("is-search-hidden", !hit);
        if (hit) {
          matched += 1;
          renderCueText(item.targetP, item.cue.text, q);
          renderCueText(item.sourceP, item.cue.source_text, q);
        }
      }
      searchMeta.textContent = q ? `命中 ${matched} / ${cueNodes.length} 条` : "";
    }

    const { box: cueSearchBox } = createSearchBox("搜索原文或译文… (/)", "", applyReviewSearch);
    const controls = element("div", { className: "transcript-controls" });
    const sourceLabel = element("label", { className: "toggle-switch" });
    const sourceCheckbox = element("input", { attributes: { type: "checkbox" } });
    sourceCheckbox.checked = showSourceInit;
    sourceCheckbox.addEventListener("change", () => {
      cueList.classList.toggle("hide-source", !sourceCheckbox.checked);
      writePref("podcast_rev_show_source", sourceCheckbox.checked ? "1" : "0");
    });
    sourceLabel.append(sourceCheckbox, element("span", {}, "显示原文"));

    const followLabel = element("label", { className: "toggle-switch" });
    const followCheckbox = element("input", { attributes: { type: "checkbox" } });
    followCheckbox.checked = autoFollowInit;
    followLabel.append(followCheckbox, element("span", {}, "自动跟随"));

    const jumpActiveBtn = element("button", {
      className: "jump-active-btn",
      attributes: { type: "button", hidden: "" },
    }, "回到当前播放");

    controls.append(searchMeta, sourceLabel, followLabel, jumpActiveBtn);
    toolbar.append(cueSearchBox, controls);

    if (playerCleanup) playerCleanup();
    const player = window.PodcastPlayer.mount(audio, detail.cues, cueElements, {
      autoFollow: autoFollowInit,
      storageKey: `rev:${detail.episode_id}`,
      onFollowPauseChange(paused) {
        jumpActiveBtn.hidden = !paused;
      },
    });
    jumpActiveBtn.addEventListener("click", () => player.scrollToActive());
    followCheckbox.addEventListener("change", () => {
      writePref("podcast_auto_follow", followCheckbox.checked ? "1" : "0");
      player.setAutoFollow(followCheckbox.checked);
    });
    playerCleanup = player.destroy;

    const conflictPanel = renderConflictPanel(detail, audio, scrollToTime);
    const parts = [breadcrumb, hero, metaControlBar];
    if (detail.latest_delivery?.status === "failed") {
      const failPanel = element("section", { className: "panel conflict-panel" });
      failPanel.append(
        element("h2", {}, "最近一次交付失败"),
        element("p", { style: "margin:8px 0 0;" }, detail.latest_delivery.error || "交付过程出现错误，未自动重试，请排查后重新触发交付。"),
      );
      parts.push(failPanel);
    }
    if (conflictPanel) parts.push(conflictPanel);
    if (rejectPanel) parts.push(rejectPanel);
    parts.push(toolbar, cueList);
    root.replaceChildren(...parts);

    if (focusEntry && cueCardsMap.has(focusEntry)) {
      const target = cueCardsMap.get(focusEntry).card;
      target.scrollIntoView({ behavior: "auto", block: "center" });
    }
  }

  async function loadEpisode(episodeId, options = {}) {
    if (!options.scrollToEntry) renderLoading("正在加载审核字幕…");
    try {
      const detail = await api(`/api/episodes/${episodeId}/review`);
      editing = null;
      renderEpisode(detail, options.scrollToEntry);
    } catch (error) {
      handleError(error);
      root.replaceChildren(element("div", { className: "empty" }, "节目详情加载失败。"));
    }
  }

  /* ---------- Usage & Cost View (#/usage) ---------- */

  function usageQuery(params) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== "" && value !== undefined && value !== null) query.set(key, String(value));
    }
    const text = query.toString();
    return text ? `?${text}` : "";
  }

  function formatUsd(amount) {
    const value = Number(amount);
    if (!Number.isFinite(value)) return "$0.00";
    if (value === 0) return "$0.00";
    if (value < 0.01) return `$${value.toFixed(4)}`;
    return `$${value.toFixed(3)}`;
  }

  async function loadUsage(params = {}) {
    if (playerCleanup) playerCleanup();
    playerCleanup = null;
    currentDetail = null;
    currentLibraryDetail = null;
    editing = null;
    updateActiveNav("usage");
    setPageTitle("用量与费用");
    renderLoading("正在汇总调用账本…");

    try {
      const result = await api(`/api/usage${usageQuery(params)}`);
      const hero = element("section", { className: "page-hero" });
      const heroCopy = element("div", {});
      heroCopy.append(
        element("span", { className: "hero-kicker" }, "Cost Ledger · 透明账本"),
        element("h1", {}, "用量与费用"),
        element("p", { className: "hero-subtitle" }, "按期数、环节与供应商查看转写和翻译调用成本估算与对账状态。"),
      );
      hero.append(heroCopy);

      const cards = element("div", { className: "usage-cards" });
      const cardData = [
        ["估算总额", formatUsd(result.summary.total_amount), `$${Number(result.summary.total_amount).toFixed(6)}`, false],
        ["覆盖期数", String(result.summary.episode_count), "", false],
        ["调用次数", String(result.summary.call_count), "", false],
        ["待对账", String(result.summary.unknown_count), "", Number(result.summary.unknown_count) > 0],
        ["失败调用", String(result.summary.failed_count), "", Number(result.summary.failed_count) > 0],
        ["无金额记录", String(result.summary.unpriced_count), "", false],
      ];
      for (const [label, value, tooltip, alert] of cardData) {
        const card = element("div", { className: `usage-card${alert ? " alert" : ""}` });
        const strong = element("strong", { attributes: tooltip ? { title: tooltip } : {} }, value);
        card.append(element("span", {}, label), strong);
        cards.append(card);
      }

      const filter = element("form", { className: "panel usage-filter" });
      const episodeSelect = element("select", { attributes: { name: "episodeId", "aria-label": "按节目筛选" } });
      episodeSelect.append(element("option", { attributes: { value: "" } }, "全部节目"));
      for (const episode of result.filters.episodes) {
        const option = element("option", { attributes: { value: String(episode.id) } }, episode.title || episode.guid);
        option.selected = String(params.episodeId || "") === String(episode.id);
        episodeSelect.append(option);
      }

      const purposeSelect = element("select", { attributes: { name: "purpose", "aria-label": "按用途筛选" } });
      purposeSelect.append(element("option", { attributes: { value: "" } }, "全部用途"));
      for (const purpose of result.filters.purposes) {
        const option = element("option", { attributes: { value: purpose } }, PURPOSE_LABELS[purpose] || purpose);
        option.selected = params.purpose === purpose;
        purposeSelect.append(option);
      }

      const statusSelect = element("select", { attributes: { name: "status", "aria-label": "按状态筛选" } });
      statusSelect.append(element("option", { attributes: { value: "" } }, "全部状态"));
      for (const status of result.filters.statuses) {
        const option = element("option", { attributes: { value: status } }, USAGE_STATUS_LABELS[status] || status);
        option.selected = params.status === status;
        statusSelect.append(option);
      }

      const providerSelect = element("select", { attributes: { name: "provider", "aria-label": "按供应商筛选" } });
      providerSelect.append(element("option", { attributes: { value: "" } }, "全部供应商"));
      for (const provider of result.filters.providers) {
        const option = element("option", { attributes: { value: provider } }, provider);
        option.selected = params.provider === provider;
        providerSelect.append(option);
      }

      const submitFilter = () => loadUsage({
        episodeId: episodeSelect.value,
        purpose: purposeSelect.value,
        status: statusSelect.value,
        provider: providerSelect.value,
      });

      for (const sel of [episodeSelect, purposeSelect, statusSelect, providerSelect]) {
        sel.addEventListener("change", submitFilter);
      }
      const reset = element("button", { className: "secondary", attributes: { type: "button" } }, "重置筛选");
      reset.addEventListener("click", () => loadUsage());
      filter.append(episodeSelect, purposeSelect, statusSelect, providerSelect, reset);
      filter.addEventListener("submit", (event) => {
        event.preventDefault();
        submitFilter();
      });

      const tableWrap = element("div", { className: "usage-table-wrap" });
      const table = element("table", { className: "usage-table" });
      const thead = element("thead", {});
      const header = element("tr", {});
      for (const label of ["触发时间", "所属节目", "用途 / 模型", "用量依据", "费用", "状态", "调用标识"]) {
        header.append(element("th", {}, label));
      }
      thead.append(header);

      const tbody = element("tbody", {});
      for (const item of result.items) {
        const isAlert = item.status === "unknown" || item.status === "failed";
        const row = element("tr", { className: isAlert ? "usage-alert" : "" });
        row.append(element("td", {}, formatDate(item.triggered_at)));

        const episodeCell = element("td", {});
        if (item.episode_id) {
          episodeCell.append(element("a", { attributes: { href: `#/episodes/${item.episode_id}` } }, item.title || item.guid));
        } else {
          episodeCell.append(element("span", { className: "muted" }, "不绑期数"));
        }
        row.append(episodeCell);

        const modelCell = element("td", {});
        modelCell.append(
          element("div", {}, `${PURPOSE_LABELS[item.purpose] || item.purpose} · ${item.provider || "未知"}`),
          element("div", { className: "muted" }, item.model || "未知模型"),
        );
        row.append(modelCell);

        row.append(element("td", { className: "usage-basis" }, item.usage_basis || "未记录"));

        const costCell = element("td", { className: "cost-cell" });
        if (item.cost_amount === null) {
          costCell.append(element("span", { className: "badge gold" }, "未对账"));
        } else {
          const sourceLabel = item.cost_source === "ledger_estimate" ? "账本估算" : "模型返回";
          costCell.append(
            element("strong", { attributes: { title: `$${Number(item.cost_amount).toFixed(6)}` } }, formatUsd(item.cost_amount)),
            element("div", { className: "muted" }, sourceLabel),
          );
        }
        row.append(costCell);

        const statusCell = element("td", {});
        const badgeCls = item.status === "success" ? "badge" : isAlert ? "badge danger" : "badge neutral";
        statusCell.append(element("span", { className: badgeCls }, USAGE_STATUS_LABELS[item.status] || item.status));
        row.append(statusCell);

        row.append(element("td", { className: "call-ref" }, item.call_ref));
        tbody.append(row);
      }

      if (result.items.length === 0) {
        const empty = element("tr", {});
        empty.append(element("td", { attributes: { colspan: "7" } }, "没有符合条件的消费记录。"));
        tbody.append(empty);
      }
      table.append(thead, tbody);
      tableWrap.append(table);

      const r2 = element("div", { className: "r2-banner" });
      r2.append(
        element("span", {}, result.r2_note),
        element("a", { attributes: { href: "https://dash.cloudflare.com/", target: "_blank", rel: "noopener" } }, "前往 Cloudflare 控制台 ↗"),
      );

      const parts = [hero, cards, filter, tableWrap, r2];
      if (result.truncated) {
        parts.push(element("p", { className: "muted" }, "明细仅显示前 500 条，上方统计仍覆盖全部筛选结果。"));
      }
      root.replaceChildren(...parts);
    } catch (error) {
      handleError(error);
      root.replaceChildren(element("div", { className: "empty" }, "消费记录加载失败。"));
    }
  }

  /* ---------- Hash Router ---------- */

  function parseHash() {
    const raw = location.hash || "";
    const [path, queryString] = raw.split("?");
    const query = new URLSearchParams(queryString || "");
    return { path, query };
  }

  function route() {
    clearNotice();
    const { path, query } = parseHash();
    const reviewMatch = /^#\/episodes\/(\d+)$/.exec(path);
    const libraryMatch = /^#\/library\/episodes\/(\d+)$/.exec(path);

    if (reviewMatch) {
      loadEpisode(Number(reviewMatch[1]));
    } else if (libraryMatch) {
      const tParam = query.get("t");
      const seekSeconds = tParam !== null && tParam !== "" && Number.isFinite(Number(tParam)) ? Number(tParam) : undefined;
      loadLibraryEpisode(Number(libraryMatch[1]), seekSeconds);
    } else if (path === "#/library") {
      renderLibrary();
    } else if (path === "#/usage") {
      loadUsage();
    } else if (path === "#/review") {
      renderInbox();
    } else {
      location.hash = "#/library";
    }
  }

  window.addEventListener("hashchange", route);
  window.addEventListener("beforeunload", (event) => {
    if (editing?.dirty) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  refreshReviewBadge();
  route();
})();
