/** 归并用的读工具：搜已有事件、按时间读原话和便签。
 *
 * 给「影子归并」那类一次性会话用 —— 让它自己决定查什么，
 * 而不是等调用方把材料塞进提示词。
 */
export async function registerMemoryReadTools({ registerTool, log, endpoint, toolBudget, asOf }) {
  if (!registerTool) return;

  // 工具预算：0 = 不限。跑太长就逼它收尾 ——
  // 2026-11-20 有一轮反复自我核对（算时间戳、核对 id 类型），
  // 工具调了 13 次还没输出，整轮白跑。
  const budget = Math.max(0, Number(toolBudget) || 0);
  // 定格：注入到每个请求上，模型不需要知道这件事
  const frozen = Math.max(0, Number(asOf) || 0);
  const asOfQuery = frozen ? "&as_of=" + frozen : "";
  const softAt = budget ? Math.max(1, Math.floor(budget * 0.6)) : 0;
  let used = 0;

  /** 每次工具调用先过这里。返回 null 表示放行，否则返回要直接抛给模型的回应。 */
  const spend = () => {
    if (!budget) return null;
    used += 1;
    if (used > budget) {
      return {
        ok: false,
        error: "tool_budget_exhausted",
        used,
        budget,
        hint: "工具预算已经用完。不要再查了 —— 用已经读到的证据立刻输出最终 JSON。"
          + "证据不够的候选直接舍弃，不要编引用。",
      };
    }
    return null;
  };

  /** 预算快用完时附一句提醒。 */
  const note = (payload) => {
    if (!budget || used < softAt) return payload;
    if (!payload || typeof payload !== "object") return payload;
    return { ...payload, _budget: { used, budget, hint: "还剩不多，优先把已有候选写完，别再扩展搜索。" } };
  };
  let defineTool;
  try {
    ({ defineTool } = await import("@deepseek-ai/dsh-tools"));
  } catch (error) {
    log("memory_read_tool_skipped", { reason: "dsh-tools 不可用", error: String(error?.message ?? error) });
    return;
  }

  registerTool(defineTool({
    name: "search_events",
    description:
      "按意思搜已经记下的事件（L3），用来判断「这件事是不是记过了」。"
      + "支持自然语言，不要求和原话一字不差：问「两点催睡」也能召回「凌晨两点提醒睡觉」。"
      + "返回按相关性排序的结果，带 score（0–1，越高越相关）和标题、状态、正文。"
      + "没有足够相关的结果时返回空数组 —— 空数组是有用信息，说明这件事没记过。"
      + "返回了几条不代表它们都属于同一件事，看正文判断。",
    parameters: {
      query: { type: "string", required: true, description: "关键词，例如「体测」「论文」" },
      limit: { type: "number", description: "最多几条，默认 6" },
    },
    output: { schema: { type: "json" }, render: (_a, v) => [{ type: "text", text: JSON.stringify(v) }] },
    execute: async (args) => {
      const over = spend();
      if (over) return over;
      const q = String(args.query || "").trim();
      if (!q) return { ok: false, error: "query is required" };
      const limit = Math.max(1, Math.min(12, Number(args.limit) || 6));
      try {
        const url = endpoint + "/search?top_k=" + limit + asOfQuery
        + "&q=" + encodeURIComponent(q);
        const resp = await fetch(url, { signal: AbortSignal.timeout(8000) });
        const data = await resp.json();
        const items = (data.items || []).slice(0, limit).map((r) => ({
          id: r.id,
          title: r.title || "",
          status: r.status || "",
          score: r.score,
          text: String(r.text || "").slice(0, 400),
        }));
        return note({ ok: true, query: q, count: items.length, items });
      } catch (error) {
        return { ok: false, error: String(error?.message ?? error) };
      }
    },
  }));

  registerTool(defineTool({
    name: "search_segments",
    description:
      "按话题搜一段过去的对话：返回几条便签，每条带它对应的整段原话。"
      + "判断「他变了没有」时优先用这个 —— 只有整段才能看出前后差别，"
      + "搜单句容易只捞到一半。"
      + "便签上有关键词，所以问法可以很随意，不要求和原话一致。"
      + "返回每段的时间、便签正文、以及整段原话（按时间顺序，标了说话人）。"
      + "说话人很重要：判断「他变了」只能用主人的话。",
    parameters: {
      query: { type: "string", required: true, description: "找哪段经历，几个关键词就行" },
      limit: { type: "number", description: "返回几段，默认 2，最多 4" },
    },
    output: { schema: { type: "json" }, render: (_a, v) => [{ type: "text", text: JSON.stringify(v) }] },
    execute: async (args) => {
      const over = spend();
      if (over) return over;
      const q = String(args.query || "").trim();
      if (!q) return { ok: false, error: "query is required" };
      const limit = Math.max(1, Math.min(4, Number(args.limit) || 2));
      const url = endpoint + "/segments?limit=" + limit + asOfQuery
        + "&q=" + encodeURIComponent(q);
      try {
        const resp = await fetch(url, { signal: AbortSignal.timeout(15000) });
        return note(await resp.json());
      } catch (error) {
        return { ok: false, error: String(error?.message ?? error) };
      }
    },
  }));

  registerTool(defineTool({
    name: "search_quotes",
    description:
      "搜历史原话（他和我说过的原句）。用来找「当时那句话」，比如判断某件事是不是变了、"
      + "以前是怎么说的。和 search_events 不同：那个搜的是整理过的事件，这个搜的是原句。"
      + "原话从入库起一直留着，不会过期。"
      + "返回 id、时间、说话人（主人 / 我）、原句、score。"
      + "说话人很重要：判断「他变了」只能用主人的话，不能拿我说过的话当证据。",
    parameters: {
      query: { type: "string", required: true, description: "要找什么样的说法，例如「负罪感」「愿意不愿意」" },
      days: { type: "number", description: "往回看多少天，默认 30" },
      speaker: { type: "string", description: "只要谁说的：主人 / 我；不填就是都有" },
      limit: { type: "number", description: "最多几条，默认 6" },
    },
    output: { schema: { type: "json" }, render: (_a, v) => [{ type: "text", text: JSON.stringify(v) }] },
    execute: async (args) => {
      const over = spend();
      if (over) return over;
      const q = String(args.query || "").trim();
      if (!q) return { ok: false, error: "query is required" };
      const limit = Math.max(1, Math.min(12, Number(args.limit) || 6));
      const days = Math.max(1, Math.min(180, Number(args.days) || 30));
      let url = endpoint + "/quotes?top_k=" + limit + "&days=" + days
        + "&q=" + encodeURIComponent(q);
      if (args.speaker) url += "&speaker=" + encodeURIComponent(String(args.speaker));
      try {
        const resp = await fetch(url, { signal: AbortSignal.timeout(10000) });
        const data = await resp.json();
        const items = (data.items || []).slice(0, limit).map((r) => ({
          id: r.id,
          ts: r.ts,
          speaker: r.speaker || "",
          score: r.score,
          text: String(r.text || "").slice(0, 500),
        }));
        return note({ ok: true, query: q, count: items.length, items });
      } catch (error) {
        return { ok: false, error: String(error?.message ?? error) };
      }
    },
  }));

  registerTool(defineTool({
    name: "read_window",
    description:
      "读某段时间里的便签（L1）和原话（L0），按时间正序返回。"
      + "参数是小时数：hours=24 表示最近 24 小时。"
      + "原话可能很长，一次别读太多。",
    parameters: {
      hours: { type: "number", description: "往回读多少小时，默认 24" },
      until: { type: "number", description: "截止时间（unix 秒），不填就是现在" },
      with_l0: { type: "boolean", description: "要不要带原话 L0，默认带" },
    },
    output: { schema: { type: "json" }, render: (_a, v) => [{ type: "text", text: JSON.stringify(v) }] },
    execute: async (args) => {
      const over = spend();
      if (over) return over;
      const hours = Math.max(1, Math.min(72, Number(args.hours) || 24));
      const withL0 = args.with_l0 === undefined ? true : Boolean(args.with_l0);
      const until = Number(args.until) > 0 ? Number(args.until) : Date.now() / 1000;
      const since = until - hours * 3600;
      const tiers = withL0 ? "L1,L0" : "L1";
      try {
        const url = endpoint + "/window?since=" + Math.floor(since)
          + "&until=" + Math.floor(until) + "&tiers=" + tiers + "&limit=400"
          + asOfQuery;
        const resp = await fetch(url, { signal: AbortSignal.timeout(15000) });
        const data = await resp.json();
        return note({ ok: true, hours, count: data.count, rows: data.rows || [] });
      } catch (error) {
        return { ok: false, error: String(error?.message ?? error) };
      }
    },
  }));
}
