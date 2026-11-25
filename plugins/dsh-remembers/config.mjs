/**
 * 插件配置。
 *
 * 优先级：cordis patch 里写的 config > 环境变量 > 默认值。
 * 所有名字都带 CMEM_ 前缀，避免和别的插件撞车。
 */

export const PLUGIN_VERSION = "1.0.0";

const ENV = {
  endpoint: ["CMEM_URL", "CMEM_ENDPOINT"],
  authToken: ["CMEM_AUTH_TOKEN"],
  recallTopK: ["CMEM_RECALL_TOP_K"],
  recallMinChars: ["CMEM_RECALL_MIN_CHARS"],
  captureRaw: ["CMEM_CAPTURE_RAW"],
  captureMinChars: ["CMEM_CAPTURE_MIN_CHARS"],
  extract: ["CMEM_EXTRACT"],
  skipSubagentSessions: ["CMEM_SKIP_SUBAGENT"],
  injectProfile: ["CMEM_INJECT_PROFILE"],
  profileSubject: ["CMEM_PROFILE_SUBJECT"],
  timeoutMs: ["CMEM_TIMEOUT_MS"],
  logRequests: ["CMEM_LOG"],
  personaEnabled: ["CMEM_PERSONA"],
  protocolEnabled: ["CMEM_PROTOCOL"],
  thinkLangEnabled: ["CMEM_THINK_LANG"],
  personaOrder: ["CMEM_PERSONA_ORDER"],
  personaMaxChars: ["CMEM_PERSONA_MAX_CHARS"],
  personaRefreshMs: ["CMEM_PERSONA_REFRESH_MS"],
  personaAllowWrite: ["CMEM_PERSONA_ALLOW_WRITE"],
  episodeEnabled: ["CMEM_EPISODE"],
  episodeEveryTurns: ["CMEM_EPISODE_TURNS"],
  episodeMaxMinutes: ["CMEM_EPISODE_MINUTES"],
  memeDir: ["CMEM_MEME_DIR"],
  hooks: ["CMEM_HOOKS"],
  // 影子归并那类一次性会话的工具预算：0 = 不限（聊天会话永远用 0）
  toolBudget: ["CMEM_TOOL_BUDGET"],
  toolAllow: ["CMEM_TOOL_ALLOW"],
  // 定格：只看这个时刻之前就存在、且没被之后改过的记忆（0 = 不定格）
  asOf: ["CMEM_AS_OF"],
};

function pick(env, names) {
  for (const name of names) {
    const value = env[name];
    if (value !== undefined && value !== "") return value;
  }
  return undefined;
}

function toBool(value, fallback) {
  if (value === undefined || value === null || value === "") return fallback;
  const s = String(value).trim().toLowerCase();
  if (["1", "true", "yes", "on"].includes(s)) return true;
  if (["0", "false", "no", "off"].includes(s)) return false;
  return fallback;
}

function toInt(value, fallback, min, max) {
  const n = Number.parseInt(String(value ?? ""), 10);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(max, Math.max(min, n));
}

export function resolveConfig(input = {}, env = process.env) {
  const raw = input && typeof input === "object" ? input : {};
  const value = (key) => (raw[key] !== undefined ? raw[key] : pick(env, ENV[key]));

  return {
    version: PLUGIN_VERSION,
    endpoint: String(value("endpoint") ?? "http://127.0.0.1:8080"),
    authToken: String(value("authToken") ?? ""),
    recallTopK: toInt(value("recallTopK"), 6, 1, 20),
    // 太短的输入不查：一句「嗯」查出来也多半是噪声，短句靠 focus 顶
    recallMinChars: toInt(value("recallMinChars"), 1, 1, 200),
    injectProfile: toBool(value("injectProfile"), true),
    profileSubject: value("profileSubject") ? String(value("profileSubject")) : "",
    // 自动把每轮原话写进 L0：不做 LLM 抽取，只保证「说过的话不丢」
    captureRaw: toBool(value("captureRaw"), true),
    captureMinChars: toInt(value("captureMinChars"), 12, 1, 2000),
    // 开关 2：LLM 抽取 + 逐条判定（服务端要配 CMEM_LLM_*）。默认关，因为要花钱
    extract: toBool(value("extract"), false),
    skipSubagentSessions: toBool(value("skipSubagentSessions"), true),
    timeoutMs: toInt(value("timeoutMs"), 2500, 200, 30000),
    logRequests: toBool(value("logRequests"), false),
    // Phase 8：召回/写入走 /hook/*，插件只做 DSH 适配
    hooks: toBool(value("hooks"), false),
    // 一次会话里最多调多少次记忆读工具。0 表示不限。
    // 超过之后工具直接拒绝，只让模型输出结果 —— 2026-11-20 有一轮
    // 因为反复自我核对把预算耗光，最后什么都没输出。
    toolBudget: toInt(value("toolBudget"), 0, 0, 200),
    // 只注册这些工具（逗号分隔）。空 = 全注册。
    // review profile 用它把聊天那套工具摘掉 —— 33 个里 22 个用不上，
    // 光工具定义就一万多字。
    toolAllow: String(value("toolAllow") ?? "")
      .split(",").map((x) => x.trim()).filter(Boolean),
    asOf: toInt(value("asOf"), 0, 0, 4000000000),

    // 人格设定：走 systemPrompt 独立段，每轮必带
    personaEnabled: toBool(value("personaEnabled"), true),
  // QQ 接口约定（mood/state/meme 怎么写、别写前缀）要不要进 system。
  // 只对聊天会话有意义 —— 归并/复盘那些一次性会话只输出 JSON，
  // 给它们这段是纯噪音。默认跟随 personaEnabled。
  protocolEnabled: toBool(
    value("protocolEnabled"), toBool(value("personaEnabled"), true)),
  // 「说话和想事情都用中文」这一段是否注册。
  // 它原来在 QQ_PROTOCOL 里头，复盘关掉协议就一并没了 ——
  // 于是四个复盘里只有一次碰巧用中文思考。单独一个开关。
  thinkLangEnabled: toBool(value("thinkLangEnabled"), true),
    // 排序：0 是官方 persona 段的位置，5 让本插件排在它之后、工具指引之前
    personaOrder: toInt(value("personaOrder"), 5, -10000, 10000),
    personaMaxChars: toInt(value("personaMaxChars"), 4000, 200, 16000),
    // 刷新节流：人格段落只在服务端改过才有意义，60s 足够，别每轮打一次
    personaRefreshMs: toInt(value("personaRefreshMs"), 20000, 1000, 600000),
    // 给不给 AI 写「自我认知区」的权限。宪法区无论如何都写不到（服务端没有那个入口）
    personaAllowWrite: toBool(value("personaAllowWrite"), true),

    // 旧 episode 链路已由 /batch/run 的 L3 事件线程取代，默认关闭。
    episodeEnabled: toBool(value("episodeEnabled"), false),
    // 攒够这么多轮就压一次。20 轮大概是一段完整话题的量
    episodeEveryTurns: toInt(value("episodeEveryTurns"), 20, 3, 200),
    // 或者从这一段开始算起超过这么久也压一次：夜里断断续续聊也能收住
    episodeMaxMinutes: toInt(value("episodeMaxMinutes"), 120, 5, 1440),

    // 表情包目录：find_meme 返回完整路径时拼这个前缀
    memeDir: String(value("memeDir") ?? "/home/ubuntu/.dsh/media/onebot/memes"),
  };
}
