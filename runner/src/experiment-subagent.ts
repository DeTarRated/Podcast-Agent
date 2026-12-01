// 执行层·子代理执行体（真实模型调用，经 pi-ai）
//
// dispatch 创建的子任务在此执行：读规范与上下文文件 → 调模型（DeepSeek 等）→
// 写产物（create-only）→ 回传真实 usage（pi-ai input/output/cacheRead/cost）。
// 翻译/复核角色对应 skill roles.md 约束；调研角色查 gaps.md。
// behaviors 表仅供测试注入模拟行为（崩溃/用量），生产路径为空即真实调用。
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync, existsSync, mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";

import { tagBudgetCall } from "./model-budget.ts";
import { defineTask } from "@earendil-works/pi-durable";
import type { Context as ModelContext, Model } from "@earendil-works/pi-ai";

const REPO_ROOT = resolve(import.meta.dirname, "../..");

export interface SubagentInput {
  role: "translate" | "review" | "research" | "highlights";
  /** 主输入文件（en_fix.srt / en_zh.srt / gaps.md） */
  inputPath: string;
  /** 产物输出路径（en_zh.txt / en_zh_review.patch.json / research/01-gaps.md） */
  outputPath: string;
  /** 幂等键：同 role + inputPath 只允许一个活任务 */
  callRef: string;
  /** 账本元数据（真实模型必需）：dispatch 先预算写 intent，模型包装器一次性claim并回填 outcome */
  ledger?: {
    episodeId: number;
    purpose: "translate" | "review" | "research" | "highlights";
    provider: string;
    model: string;
    dbPath?: string;
  };
  /** 模型路由（deepseek/deepseek-flash 等）；生产必填 */
  model?: { provider: string; modelId: string };
  /** 子代理须先读的规范与上下文文件（绝对路径） */
  contextFiles?: string[];
  /** 复核角色的原文基准与日志（en_fix.srt、en.srt、alias_log.tsv） */
  referenceFiles?: string[];
  targetLang?: string;
}

export interface SubagentCheckpoint {
  phase: "call";
}

export interface SubagentResult {
  role: string;
  outputPath: string;
  /** 真实 token 用量（pi-ai usage） */
  usage: {
    input: number;
    output: number;
    cacheRead: number;
    totalTokens: number;
    costTotal: number;
    costFromProvider: boolean;
  };
}

const ROLE_PROMPTS: Record<string, string> = {
  translate:
    "你是足球播客字幕翻译。把给定 SRT 字幕条目翻译成简体中文。\n" +
    "【输出格式硬性要求】每行一条，严格为「编号<TAB>译文」——编号后紧跟一个制表符(TAB)，再跟译文。" +
    "禁止三段式（编号单独一行、译文另一行、空行分隔）。\n" +
    "示例输入：\n1\t[S01] Hello there.\n\n示例输出：\n1\t[卡拉格] 你好。\n" +
    "一一对应、不合并不拆条、不增删、不写时间轴、译文内不换行不空行。" +
    "说话人前缀按术语表译，专名遵循术语表，语域遵循简报风格基调，长句在语义停顿处加逗号，数字不用千位分隔符。",
  review:
    "你是字幕复核。对照原文基准与待复核译文，检出并修正漏译、错译、术语不一致、说话人前缀丢失或译名不一致、语体错位。\n" +
    "【输出格式硬性要求】你只能提交文字修改补丁，严禁修改、删除、合并、拆分或重排任何条目与时间轴。\n" +
    "只输出一个 JSON object，不要 Markdown 代码块或任何解释文字，结构严格如下：\n" +
    '{"format":"subtitle_review_patch","version":1,"base_sha256":"<与输入提供的base_sha256完全一致>","entry_count":<与输入提供的entry_count完全一致>,"edits":[{"id":12,"text":"修改后的单行中文译文"}],"notes":[{"id":12,"type":"术语","reason":"简短说明"}]}\n' +
    "规则：未列在 edits 中的条目原样保留；若无需修改，输出 edits 为空数组 []；" +
    "每条 edit 只能包含 id（正整数，来自输入条目编号）和 text（非空单行中文译文，不得换行，不得包含时间轴，保留应有的说话人前缀）；" +
    "禁止重复 id、禁止编造或越界 id、禁止空译文、禁止输出时间轴字段或删除操作。",
  research:
    "你是补缺调研。只查 gaps.md 里列出的缺口，每项给出译名建议与来源 URL，不发散。",
  highlights:
    "你是播客看点编辑。根据已批准字幕提炼 3–10 条简洁中文看点。\n" +
    "【输出格式硬性要求】只输出一个 JSON object，不要 Markdown 代码块或任何解释文字，结构严格如下：\n" +
    '{"summary":"本期摘要","items":[{"text":"看点内容","entryId":12}]}\n' +
    "规则：entryId 必须是输入中实际存在的正整数条目编号（1..entry_count），指向该看点开始讨论的字幕条目；" +
    "禁止编造或越界 entryId，禁止自行计算或输出 timestampMs；summary 为非空字符串，items 为按时间先后排列的数组。",
};

// ---- 测试注入的模拟行为（生产路径为空）----

export interface SimulatedBehavior {
  /** call 阶段第一次执行时抛错（模拟崩溃/超时），用于验证恢复 */
  crashOnFirstCall?: boolean;
  /** 注入模拟结果（跳过真实模型调用） */
  mockOutput?: string;
  /** 模拟长任务延迟，验证调度层不会把 pending 误判为 unknown */
  delayMs?: number;
  mockUsage?: SubagentResult["usage"];
}

export const behaviors = new Map<string, SimulatedBehavior & { attempts: number }>();

export function buildSubagentContext(input: SubagentInput): ModelContext {
  const contextParts = (input.contextFiles ?? [])
    .map((f) => `=== ${f} ===\n${readFileSync(f, "utf8")}`);
  const sourceBytes = readFileSync(input.inputPath);
  const sourceText = sourceBytes.toString("utf8");
  const baseSha256 = createHash("sha256").update(sourceBytes).digest("hex");
  const references = (input.referenceFiles ?? [])
    .map((f) => `=== 参考 ${f} ===\n${readFileSync(f, "utf8")}`)
    .join("\n\n");

  // 旧的在途任务仍可能持有 .srt 输出路径，保留其产物格式，由 finalize 做对齐校验。
  const legacyReview = input.role === "review" && input.outputPath.endsWith(".srt");
  const rolePrompt = legacyReview
    ? "你是字幕复核。对照原文基准与译文修正漏译、错译、术语与说话人标注。只输出完整 SRT，保留每条编号、顺序和起止时间。"
    : ROLE_PROMPTS[input.role];
  const systemPrompt = rolePrompt + (contextParts.length
    ? "\n\n以下是你必须先读的规范与上下文：\n" + contextParts.join("\n\n")
    : "");

  // 按 SRT 原顺序解析条目并剥离时间轴，赋予在当前输入版本内稳定的 1..N 条目 ID（同时提取 HH:MM:SS / MM:SS 起始时间供看点参考）
  const parseSrtEntries = (srt: string): Array<{ id: number; startLabel: string; text: string }> => {
    const normalized = srt.replace(/^\uFEFF/, "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
    if (!normalized) return [];
    const blocks = normalized.split(/\n[ \t]*\n/);
    const entries: Array<{ id: number; startLabel: string; text: string }> = [];
    const timeLine = /^(\d{1,2}):(\d{2}):(\d{2})[,.]\d{1,3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}$/;
    for (const block of blocks) {
      const rows = block.split("\n");
      const timeIndex = rows.findIndex((row) => timeLine.test(row.trim()));
      if (timeIndex < 0) continue;
      const match = timeLine.exec(rows[timeIndex].trim());
      const hours = match ? Number(match[1]) : 0;
      const startLabel = match
        ? (hours > 0 ? `${String(hours).padStart(2, "0")}:${match[2]}:${match[3]}` : `${match[2]}:${match[3]}`)
        : "00:00";
      const text = rows.slice(timeIndex + 1).map((row) => row.trim()).filter(Boolean).join(" ");
      if (!text) continue;
      entries.push({ id: entries.length + 1, startLabel, text });
    }
    return entries;
  };

  // 翻译角色：把 SRT 转成「编号<TAB>原文」（剥离时间轴），模型只输出译文
  const toTabbed = (srt: string): string => {
    const entries = parseSrtEntries(srt);
    return entries.map((entry) => `${entry.id}\t${entry.text}`).join("\n");
  };

  let userContent: string;
  if (input.role === "translate") {
    userContent = `翻译以下条目为简体中文（输入为「编号<TAB>原文」，输出「编号<TAB>译文」）：\n\n${toTabbed(sourceText)}`;
  } else if (legacyReview) {
    userContent = `原文基准与参考：\n${references}\n\n待复核译文：\n${sourceText}`;
  } else if (input.role === "review") {
    const reviewEntries = parseSrtEntries(sourceText);
    const reviewBody = reviewEntries.length > 0
      ? reviewEntries.map((entry) => `${entry.id}\t${entry.text}`).join("\n")
      : sourceText;
    userContent =
      `原文基准与参考：\n${references}\n\n` +
      `待复核译文版本信息（补丁 JSON 必须原样回填）：\nbase_sha256: ${baseSha256}\nentry_count: ${reviewEntries.length}\n\n` +
      `待复核译文（格式为「条目ID<TAB>当前译文」，只输出需要修改的条目补丁 JSON）：\n${reviewBody}`;
  } else if (input.role === "highlights") {
    const highlightEntries = parseSrtEntries(sourceText);
    const highlightBody = highlightEntries.length > 0
      ? highlightEntries.map((entry) => `${entry.id}\t${entry.startLabel}\t${entry.text}`).join("\n")
      : sourceText;
    userContent =
      `节目元数据与参考：\n${references}\n\n` +
      `entry_count: ${highlightEntries.length}\n\n` +
      `已批准字幕（格式为「条目ID<TAB>时间<TAB>译文」，每条看点请用 entryId 指定对应条目编号）：\n${highlightBody}`;
  } else {
    userContent = `调研以下缺口：\n${sourceText}`;
  }

  return { systemPrompt, messages: [{ role: "user", content: userContent, timestamp: Date.now() }] };
}

async function runSubagent(
  input: SubagentInput,
  models: {
    getModel: (p: string, m: string) => Model<never> | undefined;
    completeSimple: (m: unknown, c: unknown, o?: unknown) => Promise<unknown>;
  },
): Promise<SubagentResult> {
  // 测试注入：mockOutput 直接落盘，跳过真实调用
  const behavior = behaviors.get(input.callRef);
  if (behavior) {
    behavior.attempts += 1;
    if (behavior.crashOnFirstCall && behavior.attempts === 1) {
      throw new Error("simulated crash before output");
    }
    if (behavior.mockOutput !== undefined) {
      if (behavior.delayMs) await new Promise((resolve) => setTimeout(resolve, behavior.delayMs));
      if (!existsSync(input.outputPath)) {
        mkdirSync(dirname(input.outputPath), { recursive: true });
        writeFileSync(input.outputPath, behavior.mockOutput, { flag: "wx" });
      }
      return {
        role: input.role,
        outputPath: input.outputPath,
        usage: behavior.mockUsage ?? { input: 100, output: 50, cacheRead: 0, totalTokens: 150, costTotal: 0, costFromProvider: false },
      };
    }
  }

  if (!input.model) {
    throw new Error("真实子代理须指定 model（provider/modelId）");
  }
  const model = models.getModel(input.model.provider, input.model.modelId);
  if (!model) {
    throw new Error(`模型未配置: ${input.model.provider}/${input.model.modelId}`);
  }

  if (!input.ledger && input.model.provider !== "mock") {
    throw new Error("真实子代理模型调用必须提供费用账本归属");
  }
  if (input.ledger && (input.ledger.provider !== input.model.provider || input.ledger.model !== input.model.modelId ||
      input.ledger.purpose !== input.role)) {
    throw new Error("子代理账本模型/用途与实际调用不匹配");
  }
  const modelContext = buildSubagentContext(input);
  const taggedContext = input.ledger ? tagBudgetCall(modelContext, {
    episodeId: input.ledger.episodeId,
    purpose: input.ledger.purpose,
    provider: input.ledger.provider,
    model: input.ledger.model,
    callRef: input.callRef,
    dbPath: input.ledger.dbPath,
  }) : modelContext;
  const message = (await models.completeSimple(model, taggedContext, {})) as {
    content: Array<{ type: string; text?: string }>;
    usage: { input: number; output: number; cacheRead: number; totalTokens: number; cost: { total: number; totalFromProvider?: boolean } };
  };

  const output = message.content
    .filter((c) => c.type === "text")
    .map((c) => c.text ?? "")
    .join("");

  // 产物落盘：create-only（已存在则校验不覆盖）
  if (!existsSync(input.outputPath)) {
    mkdirSync(dirname(input.outputPath), { recursive: true });
    writeFileSync(input.outputPath, output, { flag: "wx" });
  }

  const u = message.usage;
  return {
    role: input.role,
    outputPath: input.outputPath,
    usage: {
      input: u.input, output: u.output, cacheRead: u.cacheRead,
      totalTokens: u.totalTokens, costTotal: u.cost.total,
      costFromProvider: u.cost.totalFromProvider ?? false,
    },
  };
}

export function defineSubagentTask() {
  return defineTask<SubagentInput, SubagentCheckpoint, SubagentResult>({
    name: "subagent",
    version: 1,
    initial: () => ({ phase: "call" }),
    phases: {
      call: async (task, runtime, ctx) => {
        const result = await runSubagent(task.input, runtime.models as never);
        await runtime.commit(
          () => ({ status: "terminal", outcome: { status: "completed", result } }),
          ctx,
        );
      },
    },
    abort: async (task, runtime, ctx) => {
      await runtime.commit(
        () => ({ status: "terminal", outcome: { status: "aborted", reason: "aborted" } }),
        ctx,
      );
    },
  });
}
