/** 归并用的读工具：搜已有事件、按时间读原话和便签。
 *
 * 给「影子归并」那类一次性会话用 —— 让它自己决定查什么，
 * 而不是等调用方把材料塞进提示词。
 */
export async function registerMemoryReadTools({ registerTool, log, endpoint }) {
  if (!registerTool) return;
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
      const q = String(args.query || "").trim();
      if (!q) return { ok: false, error: "query is required" };
      const limit = Math.max(1, Math.min(12, Number(args.limit) || 6));
      try {
        const url = endpoint + "/search?top_k=" + limit + "&q=" + encodeURIComponent(q);
        const resp = await fetch(url, { signal: AbortSignal.timeout(8000) });
        const data = await resp.json();
        const items = (data.items || []).slice(0, limit).map((r) => ({
          id: r.id,
          title: r.title || "",
          status: r.status || "",
          score: r.score,
          text: String(r.text || "").slice(0, 400),
        }));
        return { ok: true, query: q, count: items.length, items };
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
      with_l0: { type: "boolean", description: "要不要带原话 L0，默认带" },
    },
    output: { schema: { type: "json" }, render: (_a, v) => [{ type: "text", text: JSON.stringify(v) }] },
    execute: async (args) => {
      const hours = Math.max(1, Math.min(72, Number(args.hours) || 24));
      const withL0 = args.with_l0 === undefined ? true : Boolean(args.with_l0);
      const until = Date.now() / 1000;
      const since = until - hours * 3600;
      const tiers = withL0 ? "L1,L0" : "L1";
      try {
        const url = endpoint + "/window?since=" + Math.floor(since)
          + "&until=" + Math.floor(until) + "&tiers=" + tiers + "&limit=400";
        const resp = await fetch(url, { signal: AbortSignal.timeout(15000) });
        const data = await resp.json();
        return { ok: true, hours, count: data.count, rows: data.rows || [] };
      } catch (error) {
        return { ok: false, error: String(error?.message ?? error) };
      }
    },
  }));
}
