// 前端播放同步与进度持久化逻辑测试；使用 vm 沙箱与伪造 DOM/localStorage，无浏览器依赖。
//
// 模拟场景：
// - findCue 在字幕区间内命中、间隙返回 -1 与越界处理
// - findHighlight 按时间推进匹配当前所属看点章节（含乱序与空列表）
// - saveProgress / loadProgress 正常读写、极短进度忽略与临近播完自动清除
// - mount 同步切换字幕与看点 active 类名，并支持 destroy 清理监听
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import vm from "node:vm";

function loadPlayerSandbox() {
  const storage = new Map<string, string>();
  const windowListeners = new Map<string, Set<(...args: any[]) => void>>();
  const sandbox: Record<string, any> = {
    Date,
    Math,
    Number,
    Array,
    JSON,
    Boolean,
    localStorage: {
      getItem: (key: string) => (storage.has(key) ? storage.get(key)! : null),
      setItem: (key: string, value: string) => { storage.set(key, String(value)); },
      removeItem: (key: string) => { storage.delete(key); },
    },
    window: {
      addEventListener(type: string, fn: (...args: any[]) => void) {
        if (!windowListeners.has(type)) windowListeners.set(type, new Set());
        windowListeners.get(type)!.add(fn);
      },
      removeEventListener(type: string, fn: (...args: any[]) => void) {
        windowListeners.get(type)?.delete(fn);
      },
    },
  };
  const code = readFileSync(resolve(import.meta.dirname, "../public/player.js"), "utf8");
  vm.runInNewContext(code, sandbox, { filename: "player.js" });
  return { player: sandbox.window.PodcastPlayer, storage, windowListeners };
}

function fakeClassList() {
  const classes = new Set<string>();
  return {
    add: (name: string) => classes.add(name),
    remove: (name: string) => classes.delete(name),
    contains: (name: string) => classes.has(name),
    toggle: (name: string, force?: boolean) => {
      if (force === undefined) {
        if (classes.has(name)) classes.delete(name);
        else classes.add(name);
      } else if (force) {
        classes.add(name);
      } else {
        classes.delete(name);
      }
    },
  };
}

function fakeElement() {
  return {
    classList: fakeClassList(),
    offsetParent: {},
    scrollIntoView() {},
    getBoundingClientRect: () => ({ top: 0, bottom: 20 }),
  };
}

function fakeAudio() {
  const listeners = new Map<string, Set<() => void>>();
  return {
    currentTime: 0,
    duration: 300,
    paused: true,
    addEventListener(type: string, fn: () => void) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type)!.add(fn);
    },
    removeEventListener(type: string, fn: () => void) {
      listeners.get(type)?.delete(fn);
    },
    emit(type: string) {
      for (const fn of listeners.get(type) ?? []) fn();
    },
    listenerCount(type: string) {
      return listeners.get(type)?.size ?? 0;
    },
  };
}

test("findCue 准确匹配字幕区间并在间隙返回 -1", () => {
  const { player } = loadPlayerSandbox();
  const cues = [
    { start_ms: 1000, end_ms: 3000 },
    { start_ms: 5000, end_ms: 8000 },
  ];
  assert.equal(player.findCue(cues, 500), -1);
  assert.equal(player.findCue(cues, 1000), 0);
  assert.equal(player.findCue(cues, 2999), 0);
  assert.equal(player.findCue(cues, 3500), -1);
  assert.equal(player.findCue(cues, 6200), 1);
  assert.equal(player.findCue(cues, 9000), -1);
});

test("findHighlight 按时间推进匹配当前看点章节", () => {
  const { player } = loadPlayerSandbox();
  const items = [
    { timestampMs: 10000, text: "开场" },
    { timestampMs: 60000, text: "中段讨论" },
    { timestampMs: 120000, text: "总结" },
  ];
  assert.equal(player.findHighlight([], 5000), -1);
  assert.equal(player.findHighlight(items, 5000), -1);
  assert.equal(player.findHighlight(items, 10000), 0);
  assert.equal(player.findHighlight(items, 75000), 1);
  assert.equal(player.findHighlight(items, 180000), 2);
});

test("saveProgress 与 loadProgress 支持断点续听并在播完时清理", () => {
  const { player } = loadPlayerSandbox();
  player.saveProgress("lib:7", 1, 600);
  assert.equal(player.loadProgress("lib:7"), null);

  player.saveProgress("lib:7", 125.8, 600);
  const saved = player.loadProgress("lib:7");
  assert.equal(saved.time, 125);
  assert.equal(saved.duration, 600);

  player.saveProgress("lib:7", 597, 600);
  assert.equal(player.loadProgress("lib:7"), null);
});

test("mount 联动高亮字幕与看点并在 destroy 时解除绑定", () => {
  const { player } = loadPlayerSandbox();
  const audio = fakeAudio();
  const cues = [
    { start_ms: 0, end_ms: 5000 },
    { start_ms: 5000, end_ms: 12000 },
  ];
  const cueEls = [fakeElement(), fakeElement()];
  const highlights = [
    { timestampMs: 0, text: "开场" },
    { timestampMs: 6000, text: "重点" },
  ];
  const hlEls = [fakeElement(), fakeElement()];

  const controller = player.mount(audio, cues, cueEls, {
    highlights,
    highlightElements: hlEls,
    storageKey: "lib:1",
  });

  assert.equal(cueEls[0].classList.contains("active"), true);
  assert.equal(hlEls[0].classList.contains("active"), true);

  audio.currentTime = 7;
  audio.emit("timeupdate");
  assert.equal(cueEls[0].classList.contains("active"), false);
  assert.equal(cueEls[1].classList.contains("active"), true);
  assert.equal(hlEls[0].classList.contains("active"), false);
  assert.equal(hlEls[1].classList.contains("active"), true);

  controller.destroy();
  assert.equal(audio.listenerCount("timeupdate"), 0);
  assert.equal(audio.listenerCount("seeked"), 0);
  assert.equal(audio.listenerCount("pause"), 0);
});
