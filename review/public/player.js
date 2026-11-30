(function () {
  "use strict";

  const PROGRESS_PREFIX = "podcast_progress:";

  function findCue(cues, milliseconds) {
    let low = 0;
    let high = cues.length - 1;
    let found = -1;
    while (low <= high) {
      const middle = Math.floor((low + high) / 2);
      if (cues[middle].start_ms <= milliseconds) {
        found = middle;
        low = middle + 1;
      } else {
        high = middle - 1;
      }
    }
    if (found < 0) return -1;
    const cue = cues[found];
    return milliseconds < cue.end_ms ? found : -1;
  }

  function findHighlight(items, milliseconds) {
    if (!Array.isArray(items) || items.length === 0) return -1;
    let active = -1;
    let bestTs = -1;
    for (let index = 0; index < items.length; index += 1) {
      const ts = Number(items[index]?.timestampMs);
      if (Number.isFinite(ts) && ts <= milliseconds && ts >= bestTs) {
        bestTs = ts;
        active = index;
      }
    }
    return active;
  }

  function loadProgress(key) {
    if (!key) return null;
    try {
      const raw = localStorage.getItem(PROGRESS_PREFIX + key);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || !Number.isFinite(parsed.time) || parsed.time < 2) return null;
      return parsed;
    } catch (_) {
      return null;
    }
  }

  function saveProgress(key, time, duration) {
    if (!key || !Number.isFinite(time)) return;
    try {
      if (Number.isFinite(duration) && duration > 10 && (duration - time < 5 || time / duration > 0.985)) {
        localStorage.removeItem(PROGRESS_PREFIX + key);
        return;
      }
      if (time < 2) return;
      localStorage.setItem(
        PROGRESS_PREFIX + key,
        JSON.stringify({
          time: Math.floor(time),
          duration: Number.isFinite(duration) ? Math.floor(duration) : null,
          updatedAt: Date.now(),
        }),
      );
    } catch (_) {}
  }

  function mount(audio, cues, cueElements, options = {}) {
    let activeCue = -1;
    let activeHighlight = -1;
    let followEnabled = options.autoFollow !== false;
    let followPausedByUser = false;
    let programmaticScrollUntil = 0;
    let lastProgressSaved = 0;

    const highlights = Array.isArray(options.highlights) ? options.highlights : [];
    const highlightElements = Array.isArray(options.highlightElements) ? options.highlightElements : [];

    function scrollCueIntoView(index, instant = false) {
      const target = cueElements[index];
      if (!target || target.classList.contains("is-search-hidden") || target.offsetParent === null) return;
      programmaticScrollUntil = Date.now() + 700;
      target.scrollIntoView({
        behavior: instant ? "auto" : "smooth",
        block: "center",
      });
    }

    function scrollHighlightIntoView(index) {
      const target = highlightElements[index];
      const container = options.highlightsContainer;
      if (!target || !container || target.offsetParent === null) return;
      const cRect = container.getBoundingClientRect();
      const tRect = target.getBoundingClientRect();
      if (tRect.top < cRect.top + 24 || tRect.bottom > cRect.bottom - 24) {
        target.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    }

    function handleUserScroll() {
      if (!followEnabled || followPausedByUser || audio.paused) return;
      if (Date.now() < programmaticScrollUntil) return;
      followPausedByUser = true;
      if (typeof options.onFollowPauseChange === "function") {
        options.onFollowPauseChange(true);
      }
    }

    function sync(forceScroll = false) {
      const ms = audio.currentTime * 1000;
      const nextCue = findCue(cues, ms);
      if (nextCue !== activeCue) {
        if (activeCue >= 0 && cueElements[activeCue]) {
          cueElements[activeCue].classList.remove("active");
        }
        if (nextCue >= 0 && cueElements[nextCue]) {
          cueElements[nextCue].classList.add("active");
          if (followEnabled && (!followPausedByUser || forceScroll) && (!audio.paused || forceScroll)) {
            scrollCueIntoView(nextCue);
          }
        }
        activeCue = nextCue;
        if (typeof options.onActiveChange === "function") {
          options.onActiveChange(activeCue, activeCue >= 0 ? cues[activeCue] : null);
        }
      } else if (forceScroll && activeCue >= 0) {
        scrollCueIntoView(activeCue);
      }

      if (highlights.length > 0 && highlightElements.length > 0) {
        const nextHighlight = findHighlight(highlights, ms);
        if (nextHighlight !== activeHighlight) {
          if (activeHighlight >= 0 && highlightElements[activeHighlight]) {
            highlightElements[activeHighlight].classList.remove("active");
          }
          if (nextHighlight >= 0 && highlightElements[nextHighlight]) {
            highlightElements[nextHighlight].classList.add("active");
            if (!audio.paused) scrollHighlightIntoView(nextHighlight);
          }
          activeHighlight = nextHighlight;
        }
      }

      if (options.storageKey && !audio.paused) {
        const now = Date.now();
        if (now - lastProgressSaved >= 2500) {
          lastProgressSaved = now;
          saveProgress(options.storageKey, audio.currentTime, audio.duration);
        }
      }
    }

    function onPause() {
      if (options.storageKey) {
        saveProgress(options.storageKey, audio.currentTime, audio.duration);
      }
    }

    function onSeeked() {
      sync(followEnabled && !followPausedByUser);
    }

    audio.addEventListener("timeupdate", sync);
    audio.addEventListener("seeked", onSeeked);
    audio.addEventListener("pause", onPause);
    window.addEventListener("wheel", handleUserScroll, { passive: true });
    window.addEventListener("touchmove", handleUserScroll, { passive: true });
    sync(false);

    return {
      sync,
      setAutoFollow(enabled) {
        followEnabled = Boolean(enabled);
        followPausedByUser = false;
        if (typeof options.onFollowPauseChange === "function") {
          options.onFollowPauseChange(false);
        }
        if (followEnabled && activeCue >= 0) scrollCueIntoView(activeCue);
      },
      scrollToActive() {
        followPausedByUser = false;
        if (typeof options.onFollowPauseChange === "function") {
          options.onFollowPauseChange(false);
        }
        const index = activeCue >= 0 ? activeCue : findCue(cues, audio.currentTime * 1000);
        if (index >= 0) {
          scrollCueIntoView(index);
          return true;
        }
        return false;
      },
      destroy() {
        onPause();
        audio.removeEventListener("timeupdate", sync);
        audio.removeEventListener("seeked", onSeeked);
        audio.removeEventListener("pause", onPause);
        window.removeEventListener("wheel", handleUserScroll);
        window.removeEventListener("touchmove", handleUserScroll);
      },
    };
  }

  window.PodcastPlayer = { mount, findCue, findHighlight, loadProgress, saveProgress };
})();
