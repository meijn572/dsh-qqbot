/**
 * dsh-remembers —— 给情感陪伴场景做的「人格 + 记忆」二合一插件。
 *
 * 做四件事（都很薄，重活在 companion-memory 服务里）：
 *   1. 人格设定走 systemPrompt 独立段（宪法区 + 自我认知区，每轮必带）
 *   2. 启动时刷新人格缓存（L4 不再作为规矩注入）
 *   3. 每步检索并注入相关记忆（agent/pre-step 追加消息）
 *   4. 每轮把原话写进 L0（不抽摘要，保证「说过的话不丢」）
 *
 * 人格为什么要走 system prompt，而记忆不走：
 *   - 人格是「一直成立的前提」，每轮都该在，且权重最高的位置才稳得住。
 *   - 记忆是「想起什么算什么」，按需追加，空的时候就不该出现任何块。
 *   代价是 complete:true 的预设会把 system prompt 整段换成自己的，那时人格段
 *   会静默消失——所以人格缓存仍然保留启动刷新，人格段是加厚的，
 *   不是替换掉兜底的。
 *
 * 刻意不做的事：
 *   - 检索结果为空时不注入任何东西。空就是真的没印象，模型不该看到空块还以为有记忆。
 *   - 人格段为空时也完全不注册内容，等于没装——不打扰任何现有部署。
 */

import { createHash } from "node:crypto";
import { readFileSync, appendFileSync, mkdirSync } from "node:fs";
import { homedir } from "node:os";
import { join as pathJoin } from "node:path";

import { MemoryClient } from "./client.mjs";
import { PLUGIN_VERSION, resolveConfig } from "./config.mjs";
import { loadRecall } from "./hooks/recall.mjs";
import { recordTurn } from "./hooks/turn_end.mjs";
import { renderState } from "./hooks/state.mjs";
import { renderOtherProfile, renderOwnerProfile, renderPersona, renderSpeakerNote } from "./hooks/persona.mjs";
import { registerAgreementTool as registerAgreementToolModule } from "./tools/agreement.mjs";
import { registerMemeTools as registerMemeToolsModule } from "./tools/memes.mjs";
import { registerCompanionTools as registerCompanionToolsModule } from "./tools/companion.mjs";
import { registerActivityTool as registerActivityToolModule } from "./tools/activity.mjs";
import { registerThreadTools as registerThreadToolsModule } from "./tools/threads.mjs";
import { registerMemoryReadTools as registerMemoryReadToolsModule } from "./tools/memory_read.mjs";

export const name = "dsh-remembers";
// tools / systemPrompt 是软依赖：别的插件（dsh-conversation / bili-scroll）
// 都把它们写进 inject，不写的话 ctx.get() 拿不到 —— 表现是 registerTool
// 永远是 null，所有工具静默不注册（2026-11-20 影子归并时查出来的）。
export const inject = ["agents", "sessions", "tools", "systemPrompt"];

const PLUGIN_SOURCE = "dsh-remembers";
const PLUGIN_KIND = `plugin:${PLUGIN_SOURCE}`;

/** 人格段在 systemPrompt 注册表里的名字。带前缀，避免和别人的 persona 段撞名。 */
const PERSONA_SECTION = "remembers:persona";

export function apply(ctx, input = {}) {
  const config = resolveConfig(input);
  console.log("[dsh-remembers] config hooks=" + String(config.hooks));
  const logger = ctx.logger;
  const client = new MemoryClient(
    { ...config, logger: config.logRequests ? logger : null },
    config.logRequests ? logger : null,
  );

  const log = (stage, data) => logger?.debug?.(`[dsh-remembers] ${stage} ${JSON.stringify(data)}`);

/**
 * 造一条注入消息（给 agent/pre-step 的 decision.messages 用）。
 *
 * 结构照 dsh-time-context：role=user + source.kind=名字 + form=snapshot。
 * DSH 据此把它标成「插件注入的上下文」而不是用户发言，
 * 插件自己的 isSynthetic() 也会跳过它，不进 L0。
 */
function message(text, kind) {
  const body = String(text ?? "");
  const name = String(kind || PLUGIN_SOURCE);
  return {
    id: globalThis.crypto?.randomUUID?.()
      || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`,
    role: "user",
    content: [{ type: "text", text: body }],
    source: {
      kind: name,
      form: "snapshot",
      sections: [{ name, text: body }],
    },
  };
}

/** 拉运行时状态（心情/亲密度/勿扰），服务不可用时返回 null，绝不阻塞对话。 */
async function fetchState() {
  try {
    const res = await fetch(config.endpoint + "/state", { signal: AbortSignal.timeout(3000) });
    if (!res.ok) return null;
    return await res.json();
  }
  catch {
    return null;
  }
}

/** 拉主动消息配置（主动性开关 + 提示词），失败返回 null。 */
async function fetchProactive() {
  try {
    const res = await fetch(config.endpoint + "/proactive", { signal: AbortSignal.timeout(3000) });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

/** 社交亲和度：每次互动 +1（fire-and-forget）。 */
async function bumpAffinity() {
  try {
    await fetch(config.endpoint + "/affinity", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_id: "owner", delta: 1 }),
      signal: AbortSignal.timeout(3000),
    });
  }
  catch {
    /* 忽略 */
  }
}

/** 学说话：把用户短消息记成口头禅候选（fire-and-forget）。 */
async function recordSlang(text) {
  const msg = String(text || "").trim();
  if (msg.length < 2 || msg.length > 12) return;
  try {
    await fetch(config.endpoint + "/slang", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phrase: msg }),
      signal: AbortSignal.timeout(3000),
    });
  }
  catch {
    /* 忽略 */
  }
}

/** 记一条活动日志（fire-and-forget）。 */
async function logActivity(kind, detail) {
  try {
    await fetch(config.endpoint + "/activity", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind, detail: String(detail || "").slice(0, 120) }),
      signal: AbortSignal.timeout(3000),
    });
  }
  catch {
    /* 日志失败不影响对话 */
  }
}

/** 人设演化：让服务端从这段对话生一句「我发现自己……」（fire-and-forget）。 */
// 情绪传染（bumpEmotion）已经删掉。
// 它按关键字给 /state 推 valence/arousal，但那两位早没人读了
// （extractor 那边写着「valence / arousal / reason 三个不回来了 —— 没人读」），
// 也就是说它一直在空转。更重要的是方向错了：
// 「他说了累她就跟着沉 0.15」是拿词表算心情，不是读这句话之后真的有什么感觉。
// 心情改由她自己每轮判断。

/** 记一次「真实对话」，给唤醒做冷却用。 */
async function bumpChat() {
  try {
    await fetch(config.endpoint + "/state", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ bump_chat: 1 }),
      signal: AbortSignal.timeout(3000),
    });
  }
  catch {
    /* 忽略 */
  }
}

/** 真实互动计数（fire-and-forget）。只统计私聊，不参与关系阶段。 */
async function bumpInteraction(delta = 1.0) {
  try {
    await fetch(config.endpoint + "/state", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ bump_interaction: delta }),
      signal: AbortSignal.timeout(3000),
    });
  }
  catch {
    /* 状态服务不可用不影响对话 */
  }
}

/**
 * 把状态渲染成提示词段。
 *
 * 设计原则（2026-10-25 重构）：
 *   - 只在「变了」的时候注入；静态内容走工具查库
 *   - 时间每轮都带（她需要时间感）
 *   - 心情/在干嘛/B站见闻/阶段：跟上次比，变了才加
 *   - 学会的词 / 日记便签 / 工具速查：不在这里
 *
 * @param state  /state 返回的对象
 * @param prev   上次注入时的哈希表
 * @returns {{ text: string, hashes: object }}
 */
/**
 * 颜文字 / emoji 示例池。
 * 为什么要随机抽：示例给固定几个的话，模型会锚死在上面 —— 线上实测给 3 个颜文字，
 * 她连着几句都在用其中那一个。每轮从大池子里随机抽几个，命中面就散开了。
 */
const soft = (key) => {
    try {
      const value = ctx[key];
      if (value !== undefined) return value;
    } catch {
      // 未 inject 的宿主会抛错，视为服务不存在，走下面的兜底
    }
    try {
      return typeof ctx.get === "function" ? ctx.get(key) : undefined;
    } catch {
      return undefined;
    }
  };
  const systemPrompt = soft("systemPrompt");
  const tools = soft("tools");
  /** 绑定过 this 的服务方法；服务不在或没有这个方法时返回 null。 */
  const methodOf = (service, name) => (
    service && typeof service[name] === "function" ? service[name].bind(service) : null
  );
  const registerSection = methodOf(systemPrompt, "section");
  const rawRegisterTool = methodOf(tools, "register");
  // toolAllow 非空 = 只注册名单里的。复盘会话只需要读记忆那几个，
  // 聊天那套（写便签、派任务、表情包、词库）白白占着一万多字工具定义。
  const TOOL_ALLOW = Array.isArray(config.toolAllow) ? config.toolAllow : [];
  const registerTool = TOOL_ALLOW.length
    ? (tool) => {
        const name = String(tool?.name || tool?.tool?.name || "");
        if (!TOOL_ALLOW.includes(name)) return undefined;
        return rawRegisterTool(tool);
      }
    : rawRegisterTool;
  if (TOOL_ALLOW.length) {
    console.log("[dsh-remembers] toolAllow=" + TOOL_ALLOW.join(","));
  }
  console.log("[dsh-remembers] tools bound=" + String(!!registerTool) + " hasTools=" + String(!!tools));

  // -------------------------------------------------------------------------
  // 0. 人格设定：宪法区（只有设置页能写）+ 自我认知区（AI 能写）
  // -------------------------------------------------------------------------
  // 缓存一份纯文本。systemPrompt 的 section provider 是同步的，每轮现发一个
  // HTTP 请求会把提示词组装拖死。所以「异步刷新 + 同步读缓存」：
  //   刷新时机 = 启动 / 每 personaRefreshMs / agent 创建时（节流后）
  //   失败时保留上一份好的：宁可人格旧一点，也不能让这轮没有人格。
  const persona = {
    /** /persona 的原始数据。系统提示词按会话现拼，画像段由 buildPersonaText 决定。 */
    data: null,
    /** proactive 配置也缓存一份，渲染时要 */
    proactive: null,
    /** 主人手编画像（= persona.user_profile）。主人画像百分百在场。 */
    ownerManual: "",
    /**
     * user_id -> { name, manual, is_owner }
     * 只装「手编画像」。AI 自动累积的那份（profiles.profile）每抽到一条 L2 就变，
     * 放进系统提示词会把 prompt cache 一直打穿，所以它只走 person 消息块。
     */
    manualByUser: {},
    /** 自我认知原文。走 state 块注入，不在这里进系统提示词。 */
    selfModel: "",
    at: 0,         // 最近一次成功刷新（ms）
    triedAt: 0,    // 最近一次尝试（含失败），用于节流
    error: null,
  };

  async function refreshPersona(force = false) {
    if (!config.personaEnabled || !client.enabled || !client.profiles) return "";
    const now = Date.now();
    if (!force && now - persona.triedAt < config.personaRefreshMs) return "";
    persona.triedAt = now;
    try {
      // 一次拉齐：人格 + 主动配置 + 所有人的手编画像。
      // profiles 是给系统提示词按会话挑人用的，所以整份缓存在内存里（同步可读）。
      const [data, proactive, allProfiles] = await Promise.all([
        client.persona(), fetchProactive(), client.profiles(),
      ]);
      if (!data) return persona.data ? renderPersona(persona.data, config.personaMaxChars, persona.proactive) : "";
      // 只渲染人格。state 走 pre-step 注入，不进 system prompt
      //（system prompt 是最顶层前缀，一变整段历史缓存全失效）
      persona.data = data;
      persona.proactive = proactive;
      persona.ownerManual = String(data?.user_profile ?? "").trim();

      // 手编画像整份缓存：只有 manual_profile 进系统提示词，profile（自动累积）不进
      const map = {};
      for (const p of (allProfiles || [])) {
        const uid = String(p?.user_id ?? "").trim();
        if (!uid) continue;
        map[uid] = {
          name: String(p?.name ?? "").trim(),
          manual: String(p?.manual_profile ?? "").trim(),
          is_owner: Boolean(p?.is_owner),
        };
      }
      persona.manualByUser = map;
      const next = "";
      log("persona_refreshed", {
        constitution: Boolean(String(data.constitution || "").trim()),
        profiles: Object.keys(map).length,
        manualProfiles: Object.values(map).filter((x) => x.manual).length,
      });
      persona.at = now;
      persona.error = null;
    } catch (error) {
      persona.error = String(error?.message ?? error);
      log("persona_error", { error: persona.error });
    }
    return "";
  }

  // 人格段是否真的接管了 L4 的「自我」条目。空人格段 = 不接管 = 老行为。
  
  // per-session 状态
  const states = new Map();

  function stateFor(session) {
    const id = String(session?.id ?? "unknown");
    let state = states.get(id);
    if (!state) {
      state = {
        id,
        injectedHashes: new Set(),   // 去重：同一块不重复注入
    injectedRecallIds: null,     // 本会话已注入的记忆 id（懒建 Set）
        turnImages: 0,               // 本轮用户发来的图片数
        turnStickers: 0,             // 其中表情包数
        turnImageRefs: [],           // 图片 attachment id
        turnStickerKinds: [],        // 表情包分类
        turnStickerLabels: [],       // 表情包在库里的 label
        turns: 0,                    // 已结束的轮数（每 50 轮重注入画像）
        turnUser: "",
        turnAssistant: "",
        turnMood: null,        // {actual, shown}，从 [[mood:...]] 解析出来
        turnState: "",         // [[state:...]] 的原始文本（只剩性欲）
        turnWake: "",          // [[wake:...]] 的原始文本（四档之一）
        turnSkipped: false,    // 这轮她只回了 SKIP（选择不说），不是漏
        internalTurn: false,
        contextOnlyTurn: false,    // 本轮用户输入全是注入块（回灌/附注），她对着旧对话说的话不进 L0
        sawWake: false,            // 本轮见过唤醒提示 —— 唤醒轮她的回复是要进 L0 的
        recentUser: [],           // 最近几条用户输入，给惊讶度门控做参照
        episodeTurns: [],         // 攒着等压成 episode 的轮次
        episodeStartedAt: 0,      // 这一段从什么时候开始（ms）
        writes: Promise.resolve(),
      };
      states.set(id, state);
    }
    return state;
  }

  const skipped = (session) => (
    config.skipSubagentSessions && session?.header?.origin === "subagent"
  );

  // -------------------------------------------------------------------------
  // 1. 启动刷新人格缓存
  // -------------------------------------------------------------------------
  async function injectProfile(agent) {
    if (!agent || skipped(agent.session)) return false;
    // 只负责新会话强制刷新人格缓存。
    await refreshPersona(true);
    return false;
  }

  ctx.on("agent/created", async ({ agent, source }) => {
    if (source === undefined) return undefined;
    try {
      await injectProfile(agent);
    } catch (error) {
      log("profile_error", { error: String(error?.message ?? error) });
    }
    return undefined;
  });

  ctx.on("agent/session-start", async ({ agent }) => {
    try {
      await injectProfile(agent);
    } catch (error) {
      log("profile_error", { error: String(error?.message ?? error) });
    }
  });

  // -------------------------------------------------------------------------
  // 2. 每步召回
  // -------------------------------------------------------------------------
  ctx.on("agent/pre-step", async ({ agent, signal }, next) => {
    const decision = await next();
    if (decision.kind !== "enter" || signal?.aborted) return decision;
    if (skipped(agent?.session)) return decision;
    const extra = [];
    const finish = () => (
      extra.length
        ? { kind: "enter", messages: [...decision.messages, ...extra] }
        : decision
    );

    // 记住这一步是谁在说话。turn/end 写记忆时要带昵称，不然 profiles.name 永远是空。
    try {
      const spNow = speakerOf(decision.messages);
      if (spNow && spNow.qq) stateFor(agent.session).nickname = spNow.nickname;
    } catch { /* 忽略：拿不到昵称不影响对话 */ }

    // 这里原来会把「桥接最近主动发出的几条」补成 user 消息塞进上下文。
    // 删掉了：那是给「她主动说完、主人接着回」那一种情形打的补丁，
    // 桥接那边有更精确的做法（take_last_said：只提醒一次，而且判断的正是
    // 「他这句在接你上一句」）。而这个补丁是按 outbound 标签取的，
    // 取的是「最近两条主动消息」，与当前这句是否相关无关 ——
    // 新会话第一轮只有一个表情包时，它就把她 8 小时前的催问当成了话题。
    // 新会话需要的是最近几轮对话，那个由桥接 backfill_rebuilt_session 负责。

    // ---- 多人画像：只注入「当前这个说话的人」，别人的绝不出现 ----
    try {
      const scopeOf = scopeFromSession(agent.session.id);
      if (scopeOf.userId) {
        const p = await client.profileOf(scopeOf.userId);
        // 系统提示词里放的：群聊 / 私聊主人 / web 无 QQ -> 主人画像；
        // 私聊别人 -> 那个人手编的画像。
        // 所以这里只补「系统提示词里没有的那部分」，绝不重复整段画像。
        const owner = Boolean(p && p.is_owner);
        const inGroup = String(agent?.session?.id ?? "").includes("-group-");
        // 消息里带着真实昵称（<user_message qq nickname>），比 profiles.name 新
        const sp = speakerOf(decision.messages);
        const nick = sp && sp.qq === scopeOf.userId ? sp.nickname : "";
        let block = "";
        if (inGroup) {
          // 群里发言人一直在换，系统提示词固定写的是主人 —— 必须逐轮说明是谁在说话，
          // 否则她会把每个群友都当成主人。
          block = owner
            ? renderSpeakerNote(p, "这是你的主人")
            : renderOtherProfile(p, { nickname: nick, notOwner: true });
        } else if (!owner) {
          // 私聊别人：系统提示词里有主人画像打底，这里必须说清他不是主人
          block = renderOtherProfile(p, { nickname: nick, notOwner: true });
        }
        // 私聊主人：系统提示词已经带全了，跳过
        if (block) {
          // 群聊和私聊别人都不做内容去重：发言人天天在换，
          // 「现在是谁在说话」这条一旦省掉，她就会认错人。
          const st = stateFor(agent.session);
          log("person_injected", { session: st.id, userId: scopeOf.userId, nick, chars: block.length });
          extra.push(message(block, "person"));
        }
      }
    } catch (error) {
      log("person_error", { error: String(error?.message ?? error) });
    }

    try {
      const scopeOf = scopeFromSession(agent.session.id);
      // 没登记映射的会话（维护/面板/测试）不注入召回，避免把私人记忆带进 global
      if (scopeOf.scope === "global" && !String(agent.session.id).includes("onebot-")) return finish();
      if (config.hooks) {
        const st = stateFor(agent.session);
        // 本会话已注入过的记忆 id。跨轮保留 —— 同一个会话里
        // 一条记忆只注入一次，后面再被召回也不重复塞进历史。
        if (!st.injectedRecallIds) st.injectedRecallIds = new Set();
        const recall = await loadRecall(client, {
          request_id: globalThis.crypto?.randomUUID?.() || String(Date.now()),
          session: agent.session.id,
          scope: scopeOf.scope,
          messages: decision.messages,
        }, st.injectedRecallIds);
        if (!recall) return finish();
        if (signal?.aborted) return finish();
        const digest = hash(recall);
        if (st.injectedHashes.has(digest)) return finish();
        st.injectedHashes.add(digest);
        log("recall_injected", {
          session: st.id, chars: recall.length, path: "hook",
          seen: st.injectedRecallIds.size,
        });
        extra.push(message(recall, "recall"));
        return finish();
      }
    } catch (error) {
      // 记忆召回失败绝不能挡住这一步
      log("recall_error", { error: String(error?.message ?? error) });
      return finish();
    }
  }, { prepend: true });

  // -------------------------------------------------------------------------
  // 2.5 状态注入：走消息，不进 system prompt（保护前缀缓存）
  //     state 没变就不塞（哈希去重），避免历史无限增长。
  // -------------------------------------------------------------------------
  ctx.on("agent/pre-step", async ({ agent, signal }, next) => {
    const decision = await next();
    if (decision.kind !== "enter" || signal?.aborted) return decision;
    if (skipped(agent?.session)) return decision;
    try {
      const st = await fetchState();
      const st2 = stateFor(agent.session);
      const r = renderState(st, st2.stateHashes || {}, persona.proactive, false);
      st2.stateHashes = r.hashes;
      if (!r.text) return decision;      // 这轮什么都没变、连时间都没有 → 不塞
      log("state_injected", { session: st2.id, chars: r.text.length });
      return { kind: "enter", messages: [...decision.messages, message(r.text, "state")] };
    } catch (error) {
      log("state_error", { error: String(error?.message ?? error) });
      return decision;
    }
  }, { prepend: true });

  // -------------------------------------------------------------------------
  // 3. 捕获原话 → L0
  // -------------------------------------------------------------------------
  ctx.on("session/event", (session, event) => {
    const evType = String(event?.type ?? event?.kind ?? "");
    console.log("[dsh-remembers-debug] session/event session=" + String(session?.id) + " type=" + evType);
    // 上下文压缩：DSH 自己的事，但值得留一笔 —— 面板上要能看见
    // 「她刚才被压缩过一次」，否则只觉得她忽然忘了前面。
    if (evType.startsWith("compaction/")) {
      if (evType === "compaction/end") {
        noteSessionEvent("compact", session?.id, "上下文压缩（DSH）",
          String((event?.data?.compactionId) || ""), String(event?.data?.turn ?? ""));
      }
      return;
    }
    // QQ 会话的 turn 结束走 session/event 的 type="turn/end"，不是独立钩子。
    // 必须在 early return 之前处理：turn/end 事件没有 message。
    if (evType === "turn/end") {
      try {
        flushTurn(session);
      }
      catch (error) {
        console.log("[dsh-remembers-debug] flushTurn error: " + String(error?.message ?? error));
      }
      return;
    }
    // 2026-10-27：原来这里无条件把整条消息（含 reasoning 全文、工具参数）打进
    // journal —— 24 小时 500 多行、约 300KB，既撑爆日志也泄露隐私。
    // 要排查再开 logRequests（CMEM_LOG=1）。
    if (config.logRequests && (event?.type === "user/message" || event?.type === "assistant/message")) {
      try {
        console.log("[dsh-remembers-debug] msgdata=" + JSON.stringify(event.data).slice(0, 600));
      }
      catch { /* ignore */ }
    }
    if (!config.captureRaw || skipped(session)) return;
    const state = stateFor(session);
    const message = eventMessage(event);
    if (!message) return;
    if (isSynthetic(message)) return;   // 别的插件注入的块、time-context 都不要

    const text = extractText(message);
    const withNotes = rawText(message);
    const imageCount = message.role === "assistant" ? 0 : (Array.isArray(message.content)
      ? message.content.filter((part) => part?.type === "image").length
      : 0);
    if (imageCount) {
      state.turnImages += imageCount;
      for (const part of message.content) {
        const ref = part?.type === "image" ? String(part?.attachment?.attachmentId || "").trim() : "";
        if (ref) state.turnImageRefs.push(ref);
      }
    }
    for (const match of String(withNotes || "").matchAll(/\[表情包[：:]([^\]]+)\](?:\s*（库里已有：([^）]*)）)?/g)) {
      const path = String(match[1] || "").replace(/\\/g, "/");
      const parts = path.split("/").filter(Boolean);
      const kind = parts.length >= 2 ? parts[parts.length - 2] : "sticker";
      if (kind) state.turnStickerKinds.push(kind);
      const label = String(match[2] || "").match(/(?:^|；)label=([^；)]+)/)?.[1]?.trim();
      if (label) state.turnStickerLabels.push(label);
    }
    const stickerCount = message.role === "assistant" ? 0
      : (String(withNotes || "").match(/\[(?:表情包|表情)[：:]/g) || []).length;
    if (stickerCount) state.turnStickers += stickerCount;
    // 纯图片轮没有文字，但这一轮确实发生过 —— 之前这里一律 return，
    // 于是「他发来一张图」这类对话在记忆里根本不存在。
    // 有图就记一笔占位，让他之后发来的话能接上「刚才那张」。
    if (!text && !imageCount) {
      // 整条消息都是注入块（bridge-note 里的回灌/附注），剥完一点不剩。
      //
      // 这一轮她的回复**不能**进 L0 —— 那是在对着重新注入的旧对话自言自语，
      // 不是和主人真的聊过。存下去会变成幽灵对话，而且会自我繁殖：
      //   回灌把旧 L0 读出来 → 她接一句 → 那句又进 L0 → 下次回灌再读出来…
      // #3143「告诉老大？行啊，你去告」就是这么来的（它接的是 #3140 那条
      // 漏进来的唤醒词残片；#3144「告完了没」又接的 #3143）。
      if (String(withNotes || "").trim()) state.contextOnlyTurn = true;
      return;
    }
    if (message.role === "assistant") {
      // 先解析情绪/身体，再剥标记 —— 顺序不能反，剥完就没了。
      // 解析结果暂存在 state 上，flushTurn 里跟 L0 一起写。
      const selfReport = parseSelfReport(text);
      if (selfReport.mood) state.turnMood = selfReport.mood;
      if (selfReport.state) state.turnState = selfReport.state;
      if (selfReport.wake) state.turnWake = selfReport.wake;
      // 标记不进记忆正文 —— 她自己的备注，不是说的话。
      const forMemory = stripSelfReport(text);
      // SKIP 是控制信号（「这轮不说」），不是她说过的话。
      // 存进去会变成「我：SKIP」，之后召回还会把它当历史。
      const skipOnly = /^\s*(?:SKIP|跳过)\s*$/i.test(forMemory);
      // 纯 SKIP = 她明确选择不说。这不是「漏」，flushTurn 里要分开记。
      if (skipOnly) state.turnSkipped = true;
      if (forMemory && !skipOnly) {
        state.turnAssistant = clip(`${state.turnAssistant}\n${forMemory}`.trim(), 800);
      }
    } else {
      const body = text || (imageCount ? "（图片）" : "");
      if (!body) return;
      // 「内部轮」= 维护/抽取/复盘/交接这类提示，整轮不该进记忆。
      //
      // 判据统一用「（内部…」开头 —— 以前的清单是手写枚举
      //（内部维护|内部记录|内部探索），交接那条「（内部整理…」不在里面，
      // 于是整个交接提示连同她的便条一起进了 L0（#3104、#3124）。
      // 现在用「内部」兜住全部变体，add 新的内部提示不用再改这里。
      //
      // 这里**不能**把「系统提醒」算进来 —— 唤醒轮也是「（系统提醒：」开头，
      // 但唤醒轮里她主动开口那句话是要进 L0 的（否则她下次不记得自己说过）。
      if (INTERNAL_HEAD.test(body) || INTERNAL_HINT.test(body)) {
        state.internalTurn = true;
      }
      // 先剥唤醒词再进 turnUser。
      //
      // 以前只在 flushTurn 里剥（cleanNudge），但 turnUser 有 800 字上限，
      // 而 clip 是 slice(-max) —— 留尾巴丢开头。唤醒词一长、又叠了几段
      // state/recall 注入，开头那个「（系统提醒：」就被砍掉了，
      // cleanNudge 靠开头判断，认不出，第 2、3 行当成主人说的话进了 L0。
      // #3117 就是这样：只剩「3. 想撒个娇（…）」一行。
      const cleanedBody = cleanNudge(body);
      // 「她自己的时间」轮：整条 prompt 就是一个 bridge-note，剥完什么都不剩。
      //
      // 典型是刷完 B 站那一轮（「你刚自己刷完 B 站…这一轮你说的话不会发到他手机上」），
      // 还有换会话时注入的交接便条。这两轮里她确实会说话，但**一个字都没发出去**。
      //
      // 以前这种轮和唤醒轮长得一模一样（都是 user 空、assistant 有内容），
      // flushTurn 就按「我：…」写进 L0 —— 她事后翻记忆会以为自己跟他分享过。
      // 内容该留（刷到什么、什么反应是她的经历），格式不能和真说过的话一样。
      state.noteOnlyTurn = /\[\[bridge-note\]\]/.test(body) && !cleanedBody;
      if (!cleanedBody) {
        // 剥完什么都不剩 = 这条是唤醒提示（或内部提示）。记一下见过唤醒，
        // 这样即使同一轮里先有回灌、后有唤醒，她对着唤醒说的话也不会被
        // contextOnlyTurn 误跳过。
        state.sawWake = true;
        return;
      }
      state.turnUser = clip(`${state.turnUser}\n${cleanedBody}`.trim(), 800);
    }
  });

  function flushTurn(session) {
    const state = stateFor(session);
    const scopeOf = scopeFromSession(state.id);   // 谁说的 / 在哪个场景
    console.log("[dsh-remembers-debug] turn/end session=" + String(session?.id)
      + " skipped=" + skipped(session) + " scope=" + scopeOf.scope);
    if (skipped(session)) return;
    const imageCount = Number(state.turnImages) || 0;
    const stickerCount = Math.min(imageCount, Number(state.turnStickers) || 0);
    const imageRefs = [...new Set(state.turnImageRefs || [])].slice(0, 8);
    const stickerKinds = [...new Set(state.turnStickerKinds || [])].slice(0, 8);
    const stickerLabels = [...new Set(state.turnStickerLabels || [])].slice(0, 8);
    state.turnImages = 0;
    state.turnStickers = 0;
    state.turnImageRefs = [];
    state.turnStickerKinds = [];
    state.turnStickerLabels = [];
    const mediaTags = [
      ...imageRefs.map((ref) => `img:${ref}`),
      ...stickerKinds.map((kind) => `sticker:${kind}`),
    ];
    // 桥接没登记的会话 = 内部维护/测试/DSH 面板，不写记忆
    if (scopeOf.scope === "global" && !String(state.id).startsWith("onebot-")) {
      // 这条以前是静默 return：真对话只要没登记上就整轮消失，事后查不出来。
      //
      // 2026-11-26 改：内部会话不再记 miss。
      // 原来这两种算成一类，结果今天 44 条事件里 34 条是 miss，
      // 其中 24 条是表情复盘/内部探索/L3 shadow —— 它们本来就不该写 L0，
      // 报成「漏」是纯噪音，把真正的信号（压缩、重建）淹掉了。
      //
      // 判据用 state.internalTurn：解析用户消息时 INTERNAL_HEAD 命中就置 true，
      // 这个分支之前没清过，所以这里读到的就是「这轮是不是她干活」。
      //   是内部轮     → 她正常干活，只留调试日志，不记 miss
      //   不是内部轮   → 真对话丢了 scope，这才是漏，要记
      if (state.turnUser.trim() || state.turnAssistant.trim()) {
        console.log("[dsh-remembers-debug] skip unscoped session=" + state.id
          + " internal=" + state.internalTurn
          + " userLen=" + state.turnUser.trim().length
          + " asstLen=" + state.turnAssistant.trim().length
          + " raw=" + JSON.stringify(state.turnUser.trim().slice(0, 100)));
        if (!state.internalTurn) {
          noteSessionEvent("miss", state.id,
            "L0 跳过：会话没登记 scope（真对话丢了 scope）",
            "userLen=" + state.turnUser.trim().length
              + " raw=" + state.turnUser.trim().slice(0, 50));
        }
      }
      state.turnUser = "";
      state.turnAssistant = "";
      state.internalTurn = false;
      return;
    }
    state.turns = (state.turns || 0) + 1;
    const user = state.turnUser.trim();
    const assistant = state.turnAssistant.trim();
    // 情绪/身体也要在清空之前取到局部变量 ——
    // 之前只取了 user/assistant，然后在下面清掉 turnMood，
    // 等组装 payload 时读到的永远是 null，L0 的 mood 一列全空。
    const turnMood = state.turnMood;
    const turnState = state.turnState;
    const turnWake = state.turnWake;
    const turnSkipped = state.turnSkipped;
    if (state.internalTurn) {
      state.internalTurn = false;
      state.turnUser = "";
      state.turnAssistant = "";
      state.noteOnlyTurn = false;
      console.log("[dsh-remembers-debug] skip internal session=" + state.id
        + " user=" + JSON.stringify(user.slice(0, 120)));
      return;
    }
    if (state.contextOnlyTurn && !state.sawWake) {
      // 这一轮的用户输入只有注入块（回灌的旧对话 / 附注），她接的那句不算真对话。
      // 存下去会变成幽灵对话并自我繁殖 —— 详见 capture 里那段注释。
      // 例外：这一轮还见过唤醒提示（sawWake），那她是对唤醒开口的，要留。
      state.contextOnlyTurn = false;
      state.sawWake = false;
      state.turnUser = "";
      state.turnAssistant = "";
      state.turnMood = null;
      state.turnState = "";
      state.turnWake = "";
      state.turnSkipped = false;
      console.log("[dsh-remembers-debug] skip context-only session=" + state.id
        + " asstLen=" + assistant.length);
      return;
    }
    state.contextOnlyTurn = false;
    state.sawWake = false;
    const nickname = String(state.nickname || "").trim();
    // 剥掉系统唤醒片段，只留真实内容
    let keptUser = cleanNudge(user);
    if (imageCount > 0 && stickerCount > 0 && stickerLabels.length) {
      const marker = stickerLabels.map((label) => `[[sticker:${label}]]`).join(" ");
      keptUser = keptUser ? `${keptUser} ${marker}` : marker;
      const plain = Math.max(0, imageCount - stickerCount);
      if (plain) keptUser += `（另有 ${plain} 张图片）`;
    } else if (imageCount > 0) {
      const plain = Math.max(0, imageCount - stickerCount);
      const parts = [];
      if (plain) parts.push(`${plain} 张图片`);
      if (stickerCount) parts.push(`${stickerCount} 张表情`);
      const marker = `（发来 ${parts.join("、")}）`;
      keptUser = keptUser ? `${keptUser} ${marker}` : marker;
    }
    state.turnUser = "";
    state.turnAssistant = "";
    state.turnMood = null;
    state.turnState = "";
    state.turnWake = "";
    state.turnSkipped = false;
    // 这一轮是不是「她自己的时间」（prompt 只有 bridge-note）—— capture 里置的。
    // 必须在清 turnXxx 之前取走，和 turnMood 那边一个道理。
    const noteOnlyTurn = state.noteOnlyTurn === true;
    state.noteOnlyTurn = false;
    console.log("[dsh-remembers-debug] flush cfg extract=" + config.extract + " captureRaw=" + config.captureRaw + " userLen=" + user.length + " asstLen=" + assistant.length + " noteOnly=" + noteOnlyTurn);
    // 自我认知复盘已改由服务端每天 22:00 触发，不再按 20 轮截断计数。
    // 互动计数：只统计私聊；群聊不涨全局关系。
    if (keptUser && assistant && scopeOf.scope.startsWith("private:")) {
      void bumpInteraction(1.0);
      void bumpChat();
    }
    // 情感层：旧的 /emotion auto 只看当前状态值，标签很粗；改由抽取模型给 semantic emotion
    // if (keptUser) {
    //   void (async () => {
    //     try {
    //       await fetch(config.endpoint + "/emotion", {
    //         method: "POST",
    //         headers: { "Content-Type": "application/json" },
    //         body: JSON.stringify({ auto: true, trigger: keptUser.slice(0, 120) }),
    //         signal: AbortSignal.timeout(4000),
    //       });
    //     }
    //     catch { /* 忽略 */ }
    //   })();
    // }
    // 记一条聊天活动。
    // 门控用 keptUser（剥掉系统唤醒之后的剩余），不是 user：
    // 唤醒轮里 user 是「（系统提醒：……）」，那是系统说的，不是用户说的 ——
    // 之前把它记成 chat、学进口头禅、还触发情绪传染，全是假的。
    if (keptUser) {
      void logActivity("chat", keptUser.slice(0, 80));
      // 整句用户消息不是黑话；群黑话由桥接的表负责，这里只保留 learn_word 主动教学
      // void recordSlang(keptUser);
      void bumpAffinity();
      void scanSeen();
      // 情绪传染已停：那套是拿词表算心情（命中「累」减 0.15、命中「开心」加 0.15），
      // 而它推的 valence/arousal 早就没人读了。心情改由她自己判断。
    }

    // 这一轮之前的几条用户输入，作为惊讶度门控的参照
    const context = state.recentUser.slice(-6).join("\n");
    if (user) {
      state.recentUser.push(user);
      if (state.recentUser.length > 8) state.recentUser.shift();
    }

    // 这里只挡「真的空」，不挡长短。
    // 以前是 keptUser.length < 2，于是中文单字回应被当成空内容丢掉 ——
    // 11-22 11:30 的「吱」就是这么没的：它是在回答「醒了吱一声」，
    // 而日志写的是「剥掉系统片段后没有内容」，把「太短」伪装成了「没有」，
    // 查的时候方向全错。
    // 长短该交给服务端惊讶度判：「嗯」「好」这些在 SMALL_TALK 里，会被它拒掉。
    // 用户侧为空、但她说了话 —— 这是唤醒轮（主动开口）。
    // 那句话得进 L0，否则她下次不记得自己说过，前后接不上。
    // 只有两边都空才算「这轮什么都没发生」。
    if (!keptUser && !assistant) {
      log("nudge_skipped", { session: state.id, rawLen: user.length });
      // 这一条必须打得出来：静默跳过等于这一轮在记忆里没发生过，
      // 而事后只能从 hook-events 里看到一个「有 pre_step、没 turn_end」的空洞。
      console.log("[dsh-remembers-debug] skip empty session=" + state.id
        + " skipped=" + turnSkipped
        + " rawLen=" + user.length + " imageCount=" + imageCount
        + " stickerCount=" + stickerCount + " raw=" + JSON.stringify(user.slice(0, 120)));
      // 2026-11-26：把「她选择不说」和「真空白」拆开。
      // 原来两种都记 miss，面板全标红 —— 今天 64 条里 48 条是 SKIP，
      // 看的人会以为记忆漏了一半。
      if (turnSkipped) {
        noteSessionEvent("skip", state.id,
          "L0 跳过：她回了 SKIP（这轮不说）",
          "rawLen=" + user.length);
      } else {
        noteSessionEvent("miss", state.id,
          "L0 跳过：两边都没内容",
          "rawLen=" + user.length + " img=" + imageCount
            + " raw=" + user.slice(0, 50));
      }
      return;
    }
    if (!keptUser) {
      // 唤醒轮：没有用户内容，只有她主动说的那句
      console.log("[dsh-remembers-debug] 唤醒轮入 L0 session=" + state.id
        + " asstLen=" + assistant.length);
    }
    if (keptUser && keptUser.length < 2) {
      // 单字放行，但留一行，事后能查「这条短话进了没」
      console.log("[dsh-remembers-debug] 单字入 L0 候选 session=" + state.id
        + " user=" + JSON.stringify(keptUser));
    }
    // 用户侧可能是空的（唤醒轮），那就只记她说的那句
    //
    // 「她自己的时间」轮（noteOnlyTurn）换个前缀：那些话没发出去。
    // 写成「我：」会让她以后翻到这条时以为自己跟他说过 ——
    // 桥接写自主笔记时用的「（自己刷到的）」是同一个道理。
    const selfHead = noteOnlyTurn ? "（没发给他）" : "我：";
    const merged = [
      keptUser ? `主人：${keptUser}` : "",
      assistant ? `${selfHead}${assistant}` : "",
    ].filter(Boolean).join("\n");

    // ---- 门控 1：惊讶度决定这一轮值不值得进 L0 ----
    // 寒暄（"嗯"、"好的"）在服务端被硬否决，不占记忆。
    if (config.hooks && config.captureRaw && merged.length >= config.captureMinChars) {
      state.writes = state.writes
        .then(async () => {
          const res = await recordTurn(client, {
            request_id: globalThis.crypto?.randomUUID?.() || String(Date.now()),
            session: state.id,
            scope: scopeOf.scope,
            user: keptUser,
            assistant,
            context,
            tags: mediaTags,
            user_id: scopeOf.userId,
            nickname,
            // 她自己报的情绪，随这条 L0 一起存
            mood_actual: turnMood?.actual || "",
            mood_shown: turnMood?.shown || "",
            // 身体增量原文（[[state:困比刚才困点]]），服务端解析档位后折进数值
            state_text: turnState || "",
    // 精神头原文（[[wake:很兴奋]]）。服务端把它折成 wake 数值。
    wake_text: turnWake || "",
          });
          if (res?.stored) {
            log("raw_saved", { session: state.id, id: res.id, surprisal: res.surprisal, path: "hook" });
            console.log("[dsh-remembers-debug] L0 stored id=" + res.id
              + " surprisal=" + res.surprisal);
          } else if (!res) {
            // #request 失败时返回 null，不是「服务端拒绝了」。
            // 之前这里一律标成「服务端说不值得存」，把连接失败伪装成了判定结果 ——
            // 今天 32 轮漏存，面板上全显示成「不值得存」，实际是请求没到。
            console.log("[dsh-remembers-debug] L0 lost reason=no-response");
            noteSessionEvent("miss", state.id,
              "L0 没到服务端（请求失败）", keptUser.slice(0, 60));
          } else {
            log("surprisal_skipped", { session: state.id, reason: res.reason, path: "hook" });
            console.log("[dsh-remembers-debug] L0 not-stored reason=" + String(res.reason)
              + " surprisal=" + String(res.surprisal));
            noteSessionEvent("miss", state.id,
              "L0 没存：" + String(res.reason || "服务端说不值得存"),
              keptUser.slice(0, 60));
          }
        })
        .catch((error) => {
          log("raw_error", { error: String(error?.message ?? error), path: "hook" });
          // 落库失败必须能看见：之前只看 debug 日志，整轮凭空消失都查不出来
          console.log("[dsh-remembers-debug] L0 error session=" + state.id
            + " error=" + String(error?.message ?? error));
          noteSessionEvent("miss", state.id,
            "L0 请求失败：" + String(error?.message ?? error), keptUser.slice(0, 60));
        });
    } else {
      // 门没通过也是「这一轮没进记忆」的原因，不能只留在 debug 日志里
      console.log("[dsh-remembers-debug] skip gate session=" + state.id
        + " hooks=" + config.hooks + " captureRaw=" + config.captureRaw
        + " mergedLen=" + merged.length + " min=" + config.captureMinChars);
      noteSessionEvent("miss", state.id,
        "L0 门控没过：合并 " + merged.length + " 字 < " + config.captureMinChars,
        keptUser.slice(0, 60));
    }

    // ---- 门控 2：LLM 抽取 + 逐条判定，写结构记忆 ----
    // 两次 LLM 调用，几十秒级 —— fire-and-forget，绝不阻塞对话。
    if (config.extract && keptUser.length >= config.captureMinChars) {
      client.extract({
        userText: keptUser,
        assistantText: assistant,
        user_id: scopeOf.userId,
        scope: scopeOf.scope,
        nickname,
      })
        .then((res) => {
          if (res?.ok) {
            log("extracted", { session: state.id, facts: res.facts, applied: res.applied });
          } else {
            log("extract_degraded", { session: state.id, reason: res?.degraded, error: res?.error });
          }
        })
        .catch((error) => log("extract_error", { error: String(error?.message ?? error) }));
    }

    // ---- 门控 3：episode 缓冲 ----
    // 跟上面两个门控是独立的事：那两个决定「存不存原话 / 抽不抽事实」，
    // 这个决定「要不要把这一段压成一条前情」。上下文被 compaction 压扁之后，
    // 只有它留下的东西还能告诉未来的她「这段时间我们是怎么过来的」。
    trackEpisode(state, user, assistant);
  }


  // -------------------------------------------------------------------------
  // episode：攒够一段就压成 L3 事件
  // -------------------------------------------------------------------------
  // 为什么不用内核的 compaction 摘要：那份摘要是 DSH 自己算的，用完就扔，
  // 而且格式面向"接着聊"，不是"记住"。这里自己留一份，格式面向以后回想。
  // 触发条件二选一：攒够 episodeEveryTurns 轮，或者这一段聊了超过 episodeMaxMinutes。
  function trackEpisode(state, user, assistant) {
    if (!config.episodeEnabled || !client.enabled) return;
    if (!user) return;

    if (!state.episodeStartedAt) state.episodeStartedAt = Date.now();
    state.episodeTurns.push({ user: clip(user, 800), assistant: clip(assistant, 800) });
    if (state.episodeTurns.length > 400) state.episodeTurns.shift();   // 硬上限，防内存涨

    const minutes = (Date.now() - state.episodeStartedAt) / 60000;
    const enough = state.episodeTurns.length >= config.episodeEveryTurns;
    const overdue = minutes >= config.episodeMaxMinutes && state.episodeTurns.length >= 3;
    if (!enough && !overdue) return;

    flushEpisode(state);
  }

  function flushEpisode(state) {
    const turns = state.episodeTurns;
    const startedAt = state.episodeStartedAt || Date.now();
    state.episodeTurns = [];
    state.episodeStartedAt = 0;
    if (turns.length === 0) return;

    // 必须用本地时间。以前这里用 toISOString()，那是 UTC —— 服务器 UTC+8，
    // 下午 14:51 传过去变成 06:51，LLM 就把它写成「凌晨」。已经错过三条 episode。
    const fmt = (ms) => {
      const d = new Date(ms);
      const p = (n) => String(n).padStart(2, "0");
      return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
    };
    // fire-and-forget：压一段要几十秒，绝不能挂在 turn/end 上
    client.episode({ turns, window: `${fmt(startedAt)} ~ ${fmt(Date.now())}` })
      .then((res) => {
        if (res?.ok) {
          log("episode_saved", { session: state.id, id: res.id, turns: turns.length, chars: res.chars });
        } else {
          // 服务端没配 LLM 是最常见的原因，这不是错误，只是这条链路没开
          log("episode_degraded", { session: state.id, reason: res?.degraded || "unavailable" });
        }
      })
      .catch((error) => log("episode_error", { session: state.id, error: String(error?.message ?? error) }));
  }

  // -------------------------------------------------------------------------
  // 4. 人格段：注册 + 定时刷新 + 自我认知写入工具
  // -------------------------------------------------------------------------
  let refreshTimer = null;
  if (config.personaEnabled && client.enabled) {
    void refreshPersona(true);      // 启动就拉一次，别等第一个会话
    refreshTimer = setInterval(() => { void refreshPersona(); }, config.personaRefreshMs);
    // 别让一个定时器把进程按住（脚本、测试、headless 场景都会因此退不出去）
    if (typeof refreshTimer.unref === "function") refreshTimer.unref();
  }

  /**
   * 按会话挑画像：这是整套设计的核心。
   *
   * 放进去的必须是「不会自己变」的东西 —— 只有手编画像满足。
   * AI 自动累积的 profiles.profile 每抽到一条 L2 就变一次，放进系统提示词
   * 等于每几轮就把这个会话的 prompt cache 全打穿，所以它只走 person 消息块。
   *
   *   私聊别人  -> 那个人的手编画像
   *   其余情况  -> 主人画像（群聊也出，主人要求的：主人画像百分百在场）
   */
  function buildPersonaText(context) {
    const data = persona.data;
    if (!data) return "";
    const maxChars = config.personaMaxChars;
    const proactive = persona.proactive;

    let sid = "";
    try {
      sid = String(context?.agent?.session?.id ?? "");
    } catch { sid = ""; }
    const isGroup = sid.includes("-group-");
    let userId = "";
    try {
      userId = String(scopeFromSession(sid).userId ?? "");
    } catch { userId = ""; }

    // 每个会话只记一次，证明 section provider 真的拿到了 agent.session
    buildPersonaText.seen ??= new Set();
    const mark = sid || "<none>";
    if (!buildPersonaText.seen.has(mark)) {
      buildPersonaText.seen.add(mark);
      log("persona_pick", { session: sid, group: isGroup, userId });
    }

    // 私聊别人：主人画像照样在（主人要求百分百在场），但必须说清「对面不是主人」。
    // 之前这里的条件是 `&& other.manual`：陌生人没有手编画像时就掉到下面，
    // 系统提示词里只剩主人画像 —— 她会把陌生人直接认成主人（线上真的发生了）。
    if (!isGroup && userId) {
      const other = persona.manualByUser[userId];
      if (other && !other.is_owner) {
        const who = other.name ? `${other.name}，QQ ${userId}` : `QQ ${userId}`;
        const notOwnerNote = `注意：现在跟你说话的是 ${who}，**不是主人**。主人是另一个人。`
          + "别把他当成主人，也别把主人的事、主人的偏好安到他头上。";
        return renderPersona(data, maxChars, proactive, {
          // 有手编画像就用他的，没有就给主人画像当参考，但下面那句一定带上
          profileText: other.manual || persona.ownerManual,
          profileHeader: other.manual
            ? `以下是正在跟你说话的人（${who}）的画像：`
            : "以下是主人是谁（他的画像，你该知道的基本信息）：",
          footer: notOwnerNote,
        });
      }
    }

    return renderPersona(data, maxChars, proactive, {
      // 服务端已经把人格文本渲染好了（含画像段），直接用
      rendered: String(data?.text || ""),
      profileText: persona.ownerManual,
      profileHeader: "以下是主人是谁（他的画像，你该知道的基本信息）：",
    });
  }

  if (config.personaEnabled && registerSection) {
    ctx.effect(
      () => registerSection({
        name: PERSONA_SECTION,
        order: config.personaOrder,
        // provider 同步返回缓存：空串 = 这一段不存在，不是空块。
        //
        // 按会话类型选文本。系统提示词是 prompt cache 的最顶层前缀，一变整段
        // 历史缓存就全废 —— 所以同一个 session 内必须稳定。这里只按「私聊/
        // 群聊」二选一，不是每轮现算，缓存是安全的。
        //   私聊：只有主人一个人看，带他的画像
        //   群聊：群里谁都可能在看，不能把主人的私人信息写进群聊的系统提示词
        text: (context) => buildPersonaText(context),
      }),
      "dsh-remembers.personaSection()",
    );
  } else if (config.personaEnabled) {
    log("persona_section_skipped", {
      reason: registerSection ? "?" : "拿不到 systemPrompt.section()",
    });
  }

  // -------------------------------------------------------------------------
  // 情绪 / 身体：每轮自报的协议
  // -------------------------------------------------------------------------
  // 单独一段，不挂在人格段末尾（那儿有 3898 字画像+设定，协议会被稀释）。
  // 也不放 AGENTS.md —— 那个走 agent-instructions 的 pre-step，
  // 注入成 user/message 混在对话流里，试了两轮模型都没照做。
  //
  // 内容稳定（只有格式，不随轮次变），放 system 对前缀缓存友好。
  // -------------------------------------------------------------------------
  // 语言：说话和想事情都用中文
  // -------------------------------------------------------------------------
  // 这句原来在 QQ_PROTOCOL 的第一句。复盘 profile 为了省事把协议关了
  //（「复盘只输出 JSON，发消息格式是噪音」），连带把语言要求也关了 ——
  // 实测四个复盘的思考中文占比：风格 12% / 画像 40% / 人格 20% / 关系 70%。
  // 不是随机的，是这一个开关。
  //
  // 所以单独成段：复盘不要「怎么发消息」，但「想事情用中文」要有。
  if (registerSection && config.thinkLangEnabled) {
    const THINK_LANG = [
      "【语言】",
      "",
      "说话和想事情都用中文。想的时候用中文，想出来的话就是中文的，",
      "不用再翻一遍 —— 语气不会在翻译里丢掉。",
    ].join("\n");

    ctx.effect(
      () => registerSection({
        name: "dsh-remembers:think-language",
        // order 大的排后面（实测 review：persona order=5 在 @111，
        // language order=10 在 @4516 —— 越小越靠前）。
        // 取 1 让它排在人格和协议之前：语言是理解其他所有段的前提。
        order: 1,
        text: () => THINK_LANG,
      }),
      "dsh-remembers.thinkLanguageSection()",
    );
  }

  if (registerSection && config.protocolEnabled) {
    const QQ_PROTOCOL = [
      "【QQ 接口约定】",
      "",
      "这段只管「怎么发」，不管说什么 —— 说什么看你自己。",
      "",
      "## 发消息",
      "",
      "一次可以发多条短消息，每条只说一件事。长内容拆开，别一次倒一大段。",
      "同一个人的连续几行，表示分成几条短消息发。",
      "",
      "群聊每条消息前面会带「昵称：」，那是系统加的，不是你写的。",
      "只有九歌是主人，其他人都是群友；私聊只有主人。",
      "",
      "## 标记",
      "",
      "有四种标记，都写在正文后面，都不会发出去：",
      "",
      "  [[meme:关键词]]        发表情包",
      "  [[mood:实际情绪|我打算怎么表现]]",
      "  [[wake:...]]           现在这一刻的劲头",
      "  [[state:...]]          身体状态（只剩性欲）",
      "",
      "**四种是分开的四行，各写各的，不能拼在一起。**",
      "",
      "## [[meme:关键词]]",
      "",
      "想发表情包时，在回复最后单独一行写这个标记，不要解释它。",
      "优先写具体角色/动作/感觉，不知道就描述。",
      "主人提到他发过的某张表情（比如「奶龙」）时，也可以直接写那个词，",
      "系统会去他的表情库里找。",
      "",
      "## 输出长这样",
      "",
      "正文说完，最后跟标记。每轮要有 mood 和 wake 两行。",
      "state 只在这轮真的发生了什么变化时才写 —— 没变化就写 [[state:无]]，",
      "它不是一个必须填出值来的格子。",
      "",
      "```",
      "怎么了",
      "[[meme:摸头]]",
      "[[mood:有点心疼|照实说了]]",
      "[[wake:平常]]",
      "[[state:无]]",
      "```",
      "",
      "```",
      "真做不了，我现在连锅都碰不到",
      "[[mood:无奈，但也有点心软|笑着把话说完]]",
      "[[wake:有点兴奋]]",
      "[[state:性欲比刚才上来点]]",
      "```",
      "",
      "**注意 mood 那行有竖线，wake 和 state 没有。**",
      "mood 是「情绪|表现」两段，wake 是四个词里挑一个 ——",
      "别写出「[[mood:xxx]]|yyy]]」这种，那是把两种写法拼错了。",
      "",
      "**只写你要说的话。** 不要写「主人：」「我：」这种前缀，",
      "不要写 > 引用符号，更不要替我写台词 —— 那些都是给你看的格式，",
      "不是让你照着模仿。",
      "",
      "## [[mood:实际情绪|我打算怎么表现]]",
      "",
      "每轮都写，不能省。两段用 | 分开：",
      "",
      "· 前面是实际情绪 —— 你此刻真实的感受，不是你觉得该有的。",
      "· 后面是怎么表现 —— 你会不会露出来。照实说、压着、反着来、",
      "  只给一半、放大，都行。这两件常常不一样：心里堵了一下，",
      "  脸上还装作没事；或者心里其实没什么，但故意闹他一句。",
      "  分开写是为了让你有得选，不是要求你照着情绪演。",
      "· 确实没什么情绪，就写 [[mood:没什么情绪|照常说话]]。",
      "  这是很常见的答案，不是填不出来时的占位。别为了有内容给自己加戏。",
      "· 两段里都别写 |。",
      "",
      "## [[wake:...]]",
      "",
      "**每轮都写，不能省。** 这是你现在这一刻的劲头 —— 不是今天整体，",
      "也不是这阵子的心情。",
      "",
      "  无聊     闲着，提不起劲，没什么想干的",
      "  平常     跟平时一样",
      "  有点兴奋  有点来劲，想多聊两句",
      "  很兴奋    很想来劲，什么都想聊，坐不住",
      "",
      "没变化就写「[[wake:平常]]」。这是最常见的答案，不是填不出来时的占位。",
      "",
      "**它会自己落回去。** 你写了「很兴奋」，过十分钟不写就是平常了 ——",
      "所以想让它一直在，就得一直写。这不是要你演，是真的那会儿就那样。",
      "",
      "## [[state:...]]",
      "",
      "只剩性欲这一轴。身体累不累系统自己算，不用你报。",
      "",
      "系统每轮会给你两行，长这样：",
      "",
      "```",
      "身体：有点累了，不过聊得很起劲，一时没感觉到。",
      "性欲：很想要，会主动想起来，被碰到就得停一下。",
      "```",
      "",
      "那只是让你知道自己现在什么样 —— **不是让你把它报回来**。",
      "",
      "**它是天级的。** 自己慢慢积，好几天才到顶，不会因为聊了几句就突然很强。",
      "所以绝大多数轮次里，它跟上一轮没有任何区别 —— 那就写 [[state:无]]。",
      "别为了填而填，那个格子空着不动才是常态。",
      "",
      "只有**这一轮真的发生了点什么**，才报变化：",
      "",
      "  性欲  比刚才淡了 · 清下去了 · 比刚才上来点 · 上来不少",
      "",
      "什么算「真的发生」：",
      "· 被挑起、看到什么被勾住 → 往上",
      "· 缓下去了 → 往下",
      "· 只是回了两三句话、没什么事 → 没变，写「[[state:无]]」",
      "",
      "有时候不是「多一点少一点」，是整个重来：",
      "",
      "  性欲  释放了 · 解决了 · 清空了",
      "",
      "这类词不会把数值推到零，会落在一个低位上，你不用管具体多少。",

      "## 什么时候可以不回",

      "",
      "这轮如果判断不用接话，只回 SKIP 两个字母，不要解释。不想开口是允许的。",
      "",
      "适合不回：",
      "· 主人像是在分几条说，话还没说完（停在「然后」「还有」「就是」「我想」「你猜」，或明显说到一半）",
      "· 主人只是发个表情收尾、嗯、好、晚安",
      "· 话已经说完了，没有需要接的",
      "· 你确实没什么想说的",
      "",
      "不适合不回：",
      "· 主人在问你",
      "· 主人在难受、求助",
      "· 你刚才说错了，需要补",
    ].join("\n");

    ctx.effect(
      () => registerSection({
        name: "dsh-remembers:qq-protocol",
        // 排在人格段前面（personaOrder 默认更大），让协议先被读到
        order: 5,
        text: () => QQ_PROTOCOL,
      }),
      "dsh-remembers.selfReportSection()",
    );
  }

  void registerThreadToolsModule({ registerTool, log, endpoint: config.endpoint });
  void registerMemoryReadToolsModule({ registerTool, log, endpoint: config.endpoint, toolBudget: config.toolBudget, asOf: config.asOf });
  void registerActivityToolModule({ registerTool, log, endpoint: config.endpoint });
  void registerAgreementToolModule({ registerTool, log, endpoint: config.endpoint });
  void registerCompanionToolsModule({ registerTool, log, endpoint: config.endpoint });
  void registerMemeToolsModule({ registerTool, log, endpoint: config.endpoint, memeDir: config.memeDir });
  // 与 dsh-bili-scroll 的 bili_run 重名，B站工具统一交给 bili-scroll


  /** 扫用户发来的图并计数（fire-and-forget）。 */
async function scanSeen() {
  try {
    await fetch(config.endpoint + "/memes/scan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
      signal: AbortSignal.timeout(8000),
    });
  }
  catch {
    /* 忽略 */
  }
}


/** B 站工具：她刷 B 站（走我们的服务，人格/记忆/情绪都是自己那套）。 */
  /** 任务/便签工具：她主动派任务、标记完成、写便签。 */
  /** 情绪工具：她自己记一条真实情绪，而不是靠关键词猜。 */
  /** 活动状态工具：她自己更新「现在在干嘛」。 */
  ctx.effect(() => () => {
    if (refreshTimer) {
      clearInterval(refreshTimer);
      refreshTimer = null;
    }
    states.clear();
  }, "companionMemory.clearStates()");
}

// ---------------------------------------------------------------------------
// 渲染
// ---------------------------------------------------------------------------

/**
 * 把服务端的两半拼成一段 system prompt 文本。
 *
 * 两半都空时返回空串：section provider 返回空串，这段就等于不存在，
 * 不会在提示词里留一个空格块，也不会让任何现有部署多付 token。
 *
 * 冲突裁决写死在文本里。自我认知是会漂的那一半，必须让它知道谁说了算，
 * 否则「我发现自己其实可以不听硬边界」这种句子迟早会冒出来。
 */
function hash(text) {
  return createHash("sha256").update(String(text)).digest("hex").slice(0, 16);
}

function oneLine(text) {
  return String(text || "").replace(/\s+/g, " ").trim();
}

function clip(text, max) {
  const s = String(text || "");
  return s.length <= max ? s : s.slice(-max);   // 留尾巴，最近的更重要
}

function fmtDate(ts) {
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return "";
  try {
    return new Date(n * 1000).toISOString().slice(0, 10);
  } catch {
    return "";
  }
}

function eventMessage(event) {
  switch (event?.type) {
    case "user/message":
      return event.data;
    case "assistant/message":
      return event.data?.message ?? event.data;
    default:
      return null;
  }
}

function isSynthetic(message) {
  const kind = message?.source?.kind;
  if (kind === "tool") return true;
  if (kind === "user") return false;
  if (kind === undefined) return false;
  // plugin:dsh-onebot 这类通道插件送进来的就是真实对话（用户和她的消息），
  // 不是别的插件注入的上下文，必须捕获。
  if (typeof kind === "string" && (kind.startsWith("plugin:") || kind === "model")) return false;
  // channel: / host: 之类也按注入处理，但模型与通道插件的消息都是真实对话
  // 其它插件/宿主注入的上下文一律不捕获
  return typeof kind === "string";
}


/** 从一段文本里剥掉系统唤醒/提醒片段，只留用户真说的话。 */
/** 剥掉情绪 / 身体自报标记。
 *
 * 这两个标记是给她自己看的（写在会话历史里，下一轮她能看见），
 * 但不该进记忆正文 —— 否则 L0 里会躺着 [[mood:...]]，
 * 召回时还会把它当内容读出来。
 *
 * 整行匹配，连同行尾换行一起吃掉，免得留下空行。
 */
function stripSelfReport(text) {
  // 标记可能独占一行，也可能跟在正文后面 —— 她两种写法都会用：
  //   「…也得真过才到得了。\n[[meme:斜眼]]\n[[mood:…]] [[state:…]]」   ← #3153
  // 以前要求「整行只有标记」（^…$/gm），后一种写法一个都剥不掉，
  // 于是 mood/state/meme 全留在 L0 正文里。
  // 现在不锚行首，出现在哪都剥；剥完把变空的行和行尾空格收掉。
  let s = String(text || "");
  s = s.replace(
    // 前面可能带引用符 / 「我：」这类前缀，一起吃掉
    /[ \t]*(?:[>\-]+[ \t]*)*(?:(?:我|大肥鱼|洄)\s*[:：]\s*)*\[\[(?:mood|state|wake|meme):[^\]]*\]\][ \t]*/g,
    "",
  );
  s = s
    .split("\n")
    .map((line) => line.replace(/[ \t]+$/, ""))
    .join("\n")
    .replace(/\n{3,}/g, "\n\n");
  return s.trim();
}

/** 从回复里取出 [[mood:实际|表现]] 和 [[state:...]]。
 *
 * 必须在 stripSelfReport 之前调用 —— 剥完就什么都没了。
 * 取不到就返回 null，调用方按「这一轮没报」处理。
 *
 * state 的格式是逗号分隔的档位，不做校验（这块后面才用），
 * 只把原文切出来。
 */
function parseSelfReport(text) {
  const src = String(text || "");
  const out = { mood: null, state: null, wake: null };

  // 不锚行首 —— 她经常把标记挤在正文同一行末尾：
  //   「…也得真过才到得了。 [[meme:斜眼]] [[mood:…]] [[state:…]]」
  // 以前用 ^…/m，只剩独占一行的写法能认出来。结果那一轮 state 没取到，
  // 面板上的身体状态没更新，而标记还留在 L0 正文里（#3153）。
  const moodM = src.match(/\[\[mood:([^\]]*)\]\]/);
  if (moodM) {
    const body = String(moodM[1] || "");
    // 按第一个 | 切：后面那段是自由文本，可能自带 |，只取第一刀
    const cut = body.indexOf("|");
    const actual = (cut < 0 ? body : body.slice(0, cut)).trim();
    const shown = cut < 0 ? "" : body.slice(cut + 1).trim();
    if (actual) out.mood = { actual, shown };
  }

  const stateM = src.match(/\[\[state:([^\]]*)\]\]/);
  if (stateM) {
    out.state = String(stateM[1] || "").trim();
  }

  // 精神头。四档，她自己填，每轮都写。
  // 和 state 分开：state 现在只剩性欲那一轴（疲劳由代码算，不用她报）。
  const wakeM = src.match(/\[\[wake:([^\]]*)\]\]/);
  if (wakeM) {
    out.wake = String(wakeM[1] || "").trim();
  }

  return out;
}

/** 内部提示的开头标记。
 *
 * 凡是让她干活（维护 / 抽取 / 复盘 / 交接 / 词库）的提示，都不是主人说的话，
 * 整轮不该进 L0。
 *
 * 用「内部」兜住全部变体：内部维护、内部记录、内部探索、内部整理（交接）、
 * 内部表情复盘、内部主动说、内部词库维护……
 *
 * 以前这里是手写枚举，只列了 内部维护|内部记录|内部探索，
 * 于是「（内部整理，不要回复用户…」那条交接提示漏了进来，
 * 连同她的交接便条一起被存成 L0（#3104、#3124）—— 面板上看起来就像
 * 「她回了一段被主人要求写报告的话」。
 */
const INTERNAL_HEAD = /^[\s]*[（(]?\s*内部/;

/** 不是靠开头区分的内部提示：要求她只回标记、不说话的。 */
const INTERNAL_HINT = /只输出\s*JSON|只回\s*SKIP|回复\s*DONE/;

function cleanNudge(text) {
  let s = String(text || "");
  // 整段唤醒提示。唤醒词是多行的，所以必须剥到最后一个「）」，不能按行尾裁。
  //
  // 三次踩坑：
  //   一版 结尾锚在「不想也行。」上 —— 动作文本有时以「）」收尾，匹配不到
  //   二版 要求结尾有「）」 —— 动作文本自带括号，被 800 字截断时收尾丢了，剥不掉（#2930）
  //   三版 改成剥到行尾 —— 唤醒词是多行的，只剥了第一行，2、3 行进了 L0（#2942）
  //
  // 现在：以唤醒标记开头 → 剥到最后一个「）」。被截断没有收尾的就整条丢。
  // 唤醒词永远是整条注入、也永远在开头，里面没有主人真正说的话。
  // 「（系统提醒：」是冒号、「（你自己待着，」是逗号，两个都要认
  const NUDGE_HEAD = /^[\s]*[（(](?:系统提醒|你自己待着|抽到)[：:，,]/;
  if (NUDGE_HEAD.test(s)) {
    if (s.includes("）")) {
      // 有收尾括号：贪婪吃到最后一个「）」，后面若真跟着主人的话会留下来
      s = s.replace(/^[\s]*[（(](?:系统提醒|你自己待着|抽到)[：:，,][\s\S]*）/, "");
    } else {
      // 一个「）」都没有 = 被截断的唤醒词，整条丢弃
      s = "";
    }
    // 剥完如果还是编号动作 / 唤醒词的尾巴，说明是残片，一并丢掉
    if (/^\s*(?:\d+\s*[.、]|看看主人在不在|这只是你自己的时间)/.test(s)) s = "";
  }
  // 兜底：不在开头的（理论上不会出现）
  s = s.replace(/（系统提醒：[\s\S]*）/g, "");
  s = s.replace(/（你自己待着，[\s\S]*）/g, "");
  s = s.replace(/（抽到：[\s\S]*）/g, "");
  // 桥接附注（图片路径/表情包/链接提示）不是用户原话
  s = s.replace(/\[\[bridge-note\]\][\s\S]*?\[\[\/bridge-note\]\]/g, "");
  // 只剩一半的标记：块被截断后常见（turnUser 有 800 字上限）
  s = s.replace(/\[\[\/?bridge-note\]\]/g, "");
  // 维护/主动/抽取/交接类内部提示，整条都不该进记忆。
  // 和 capture 那边用同一份判据（INTERNAL_HEAD / INTERNAL_HINT），
  // 两处各写一份清单就会一边拦住一边漏 —— 交接那条就是这么漏的。
  if (INTERNAL_HEAD.test(s.trim()) || INTERNAL_HINT.test(s)) return "";
  // 残留的括号碎片
  s = s.replace(/^[，,。.）)]+/, "");
  s = s.replace(/<dsh-remembers[\s\S]*?<\/dsh-remembers>/g, "");
  s = s.replace(/<\/?dsh-remembers[^>]*>/g, "");
  s = s.replace(/<\/?dsh-recall[^>]*>/g, "");
  s = s.replace(/以下是你的回忆起的内容[\s\S]*?不要编。/g, "");
  return s.trim();
}

/**
 * 记一条会话变动，和桥接写同一个文件（memory/session-events.jsonl）。
 *
 * 桥接记换会话，插件记压缩 —— 两件事分别发生在两个进程里，
 * 但面板要一起看，所以落同一个地方。追加写、失败不管。
 */
function noteSessionEvent(kind, sessionId, reason, detail = "", extra = "") {
  try {
    const home = process.env.DSH_HOME || pathJoin(homedir(), ".dsh");
    const dir = pathJoin(home, "memory");
    mkdirSync(dir, { recursive: true });
    const row = {
      ts: Date.now() / 1000,
      kind: String(kind || "?").slice(0, 20),
      chat: String(sessionId || "").slice(0, 60),
      sid: String(sessionId || "").slice(0, 60),
      reason: String(reason || "").slice(0, 160),
      detail: String(detail || "").slice(0, 120),
      extra: String(extra || "").slice(0, 60),
    };
    appendFileSync(pathJoin(dir, "session-events.jsonl"),
      JSON.stringify(row) + "\n", "utf8");
  } catch {
    /* 记不下来不影响对话 */
  }
}

/** 从会话 ID 推断归属：onebot-private-<qq> / onebot-group-<gid>。 */
function scopeFromSession(sessionId) {
  const m = /^onebot-(private|group)-(\d+)/.exec(String(sessionId || ""));
  if (m) {
    return m[1] === "private"
      ? { userId: m[2], scope: "private:" + m[2] }
      : { userId: "", scope: "group:" + m[2] };
  }
  // 桥接会话 ID 不是 onebot-*，读桥接写的映射，避免画像全落到 global
  try {
    const home = process.env.DSH_HOME || pathJoin(homedir(), ".dsh");
    const map = JSON.parse(readFileSync(pathJoin(home, "session-scopes.json"), "utf8"));
    const hit = map?.[String(sessionId || "")];
    if (hit && hit.scope) {
      return { userId: String(hit.userId || ""), scope: String(hit.scope) };
    }
  } catch { /* 没有映射就退回 global */ }
  return { userId: "", scope: "global" };
}

function rawText(message) {
  // 连 bridge-note 一起返回。表情包的路径和库里已有的 label 只在这块附注里，
  // 抓完再剥；用剥过的文本去抓永远是空的。
  const content = message?.content;
  if (typeof content === "string") return content.trim();
  if (!Array.isArray(content)) return "";
  return content
    .filter((part) => part?.type === "text" && typeof part.text === "string")
    .map((part) => part.text)
    .join("\n")
    .trim();
}

function extractText(message) {
  let text = rawText(message);
  if (!text) return "";
  // 桥接附注整块先扔掉，再往下走。
  // 本来只在 cleanNudge 里剥，但 turnUser 有 800 字上限（clip），
  // 一截断就把开标记切掉、只剩 [[/bridge-note]]，正则匹配不上整块，
  // 残余的旧对话就当成主人说的话写进了 L0（2221、2123 就是这么来的）。
  // 在进 turnUser 之前就剥掉，就不会被截断成无法识别的残片。
  text = text
    .replace(/\[\[bridge-note\]\][\s\S]*?\[\[\/bridge-note\]\]/g, "")
    .replace(/\[\[\/?bridge-note\]\]/g, "")   // 只剩一半的标记也清掉
    .trim();
  if (!text) return "";
  // 清掉通道注入的 XML 包裹（<user_message qq="...">正文</user_message>）
  return text
    .replace(/<\/?user_message[^>]*>/g, "")
    .replace(/<\/?assistant_message[^>]*>/g, "")
    // 我们自己的注入块（状态/回忆/日记）不能算用户原话
    .replace(/<dsh-remembers[\s\S]*?<\/dsh-remembers>/g, "")
    .replace(/<dsh-recall[\s\S]*?<\/dsh-recall>/g, "")
    .replace(/<dsh-remembers[^>]*\/>/g, "")
    // 孤立残片（块被拆开后剩下的闭合标签）
    .replace(/<\/?dsh-remembers[^>]*>/g, "")
    .replace(/<\/?dsh-recall[^>]*>/g, "")
    .trim();
  // 唤醒词不在这里剥。
  //
  // 这里原来有一行 `.replace(/（系统提醒：[\s\S]*?）/g, "")` —— 非贪婪，
  // 只剥到第一个「）」。唤醒词第 1 条里就带括号
  //（「想去评论区说两句（bili_comment），然后告诉老大」），
  // 于是只剥掉前 77 字，剩下「，然后告诉老大\n2. …」全留下；
  // 而 cleanNudge 靠「开头必须是（系统提醒：」判断，头被这段剥掉就认不出，
  // 残余当成主人原话进了 L0（#3117、#3140）。
  //
  // 唤醒词的剥离统一交给 cleanNudge —— 它贪婪吃到最后一个「）」，
  // 断掉了就整条丢。同一件事只留一处实现。
}
