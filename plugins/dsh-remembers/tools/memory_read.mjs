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

  /**
   * 记一次工具调用。单独一个文件，不和 hook-events 混。
   *
   * 为什么要记：验证她会不会主动用这些工具。没这条记录，
   * 测完只能看她回复猜 —— 猜不出来。
   */
  const noteCall = (tool, args, result) => {
    try {
      const fs = process.getBuiltinModule
        ? process.getBuiltinModule("node:fs")
        : null;
      const pathMod = process.getBuiltinModule
        ? process.getBuiltinModule("node:path")
        : null;
      if (!fs || !pathMod) return;
      const home = process.env.DSH_HOME
        || pathMod.join(process.env.USERPROFILE || ".", ".dsh");
      const dir = pathMod.join(home, "memory");
      fs.mkdirSync(dir, { recursive: true });
      // 哪个 profile 调的：qqbot2 是她聊天，l3-shadow 是每天归并。
      // 不区分的话，「她主动用过工具吗」会被归并的记录淹没。
      const argv = Array.isArray(process.argv) ? process.argv : [];
      let profile = "";
      for (let i = 0; i < argv.length; i += 1) {
        if (argv[i] === "--profile" && i + 1 < argv.length) {
          profile = String(argv[i + 1]);
          break;
        }
      }
      const row = {
        ts: Date.now() / 1000,
        tool: String(tool),
        profile: profile || "unknown",
        args: {
          query: args?.query ? String(args.query).slice(0, 120) : undefined,
          title: args?.title ? String(args.title).slice(0, 80) : undefined,
          id: args?.id || undefined,
          limit: args?.limit || undefined,
        },
        ok: result?.ok !== false,
        count: Array.isArray(result?.items) ? result.items.length : undefined,
        chars: JSON.stringify(result || {}).length,
        error: result?.error ? String(result.error).slice(0, 120) : undefined,
      };
      fs.appendFileSync(pathMod.join(dir, "tool-calls.jsonl"),
        JSON.stringify(row) + "\n");
    } catch { /* 记录失败不影响工具本身 */ }
  };

  registerTool(defineTool({
    name: "search_events",
    description:
      "按意思找旧事。**只负责找到是哪几件，不返回原话。**"
      + "返回每条的 id、标题、正文、score。"
      + "想听当时具体怎么说的，拿着 id 或标题去 read_event。\n"
      + "什么时候用：\n"
      + "· 他说的事你有点印象但想不起是哪件（「上次那个体测」「前几天你说想加什么」）\n"
      + "· 他问「你还记得吗」而你只有模糊感觉\n"
      + "· 拿不准记没记过 —— 空数组说明真没记，这本身是有用信息\n"
      + "自然语言就行，不要求和原话一字不差：问「两点催睡」也能召回「凌晨两点提醒睡觉」。"
      + "不相关的结果会带低 score，看 score 判断，别硬往话题上凑。",
    parameters: {
      query: { type: "string", required: true, description: "关键词，例如「体测」「论文」" },
      limit: { type: "number", description: "最多几条，默认 4" },
    },
    output: { schema: { type: "json" }, render: (_a, v) => [{ type: "text", text: JSON.stringify(v) }] },
    execute: async (args) => {
      const over = spend();
      if (over) return over;
      const q = String(args.query || "").trim();
      if (!q) return { ok: false, error: "query is required" };
      const limit = Math.max(1, Math.min(12, Number(args.limit) || 4));
      try {
        const resp = await fetch(endpoint + "/search", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            query: q,
            top_k: limit,
            tiers: ["L3"],
            // 不在这儿带原话：搜 4 条要带 4 份原话（每份几千字），
            // 其中大部分不是她要的。原话交给 read_event 单独取。
            with_quotes: false,
          }),
          signal: AbortSignal.timeout(20000),
        });
        const data = await resp.json();
        const items = (data.hits || []).slice(0, limit).map((r) => ({
          id: r.id,
          score: r.score,
          // 标题是拿去 read_event 的把手
          title: r.title || r.thread_title || "",
          text: String(r.summary || r.text || "").slice(0, 400),
        }));
        const out = { ok: true, query: q, count: items.length, items };
        noteCall("search_events", args, out);
        return note(out);
      } catch (error) {
        return { ok: false, error: String(error?.message ?? error) };
      }
    },
  }));

  registerTool(defineTool({
    name: "read_event",
    description:
      "取一件事的完整记录：正文 + 当时全部原话。**原话只能从这里拿。**"
      + "和 search_events 的分工：\n"
      + "· 不确定是哪件事 → search_events 先找到 id / 标题\n"
      + "· 想知道当时具体怎么说 → 拿 id 或标题来 read_event\n"
      + "· 召回里已经带了标题（`[记得的事 · 标题 · 时间]`）→ 直接按标题取\n"
      + "标题就是召回里 `[记得的事 · 标题 · 时间]` 中间那一截，比如「恋人这层认了」。"
      + "记不全也没关系，写关键词就行：「恋人」也能找到「恋人这层认了」。"
      + "返回里 quotes 是那段时间的全部原话，按时间排。"
      + "标题是给你自己认路用的，别把它写进回复里念给主人听。",
    parameters: {
      title: { type: "string", description: "事件标题，记不全可以只写关键词" },
      id: { type: "number", description: "也可以直接给编号，二选一" },
    },
    output: { schema: { type: "json" }, render: (_a, v) => [{ type: "text", text: JSON.stringify(v) }] },
    execute: async (args) => {
      const over = spend();
      if (over) return over;
      const title = String(args.title || "").trim();
      const id = Number(args.id) || 0;
      if (!title && !id) return { ok: false, error: "title 或 id 必须给一个" };
      try {
        const resp = await fetch(endpoint + "/event/read", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title, id: id || undefined }),
          signal: AbortSignal.timeout(20000),
        });
        const data = await resp.json();
        noteCall("read_event", args, data);
        return note(data);
      } catch (error) {
        const err = { ok: false, error: String(error?.message ?? error) };
        noteCall("read_event", args, err);
        return err;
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
      with_l3: { type: "boolean", description: "要不要带事件 L3，默认不带（复盘才需要）" },
    },
    output: { schema: { type: "json" }, render: (_a, v) => [{ type: "text", text: JSON.stringify(v) }] },
    execute: async (args) => {
      const over = spend();
      if (over) return over;
      const hours = Math.max(1, Math.min(72, Number(args.hours) || 24));
      const withL0 = args.with_l0 === undefined ? true : Boolean(args.with_l0);
      const until = Number(args.until) > 0 ? Number(args.until) : Date.now() / 1000;
      const since = until - hours * 3600;
      // L3 只在要的时候带：它是提炼过的事件（三天约 2,772 字），
      // 平常对话里用不上，读了纯占上下文。
      const withL3 = Boolean(args.with_l3);
      const tiers = withL3
        ? (withL0 ? "L1,L3,L0" : "L1,L3")
        : (withL0 ? "L1,L0" : "L1");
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
