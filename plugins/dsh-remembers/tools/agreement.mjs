/** remember_agreement 工具：把一条定下来的事交给「待确认约定」。 */
export async function registerAgreementTool({ registerTool, log, endpoint }) {
  if (!registerTool) return;
  let defineTool;
  try {
    ({ defineTool } = await import("@deepseek-ai/dsh-tools"));
  } catch (error) {
    log("agreement_tool_skipped", { reason: "dsh-tools 不可用", error: String(error?.message ?? error) });
    return;
  }
  try {
    registerTool(defineTool({
      name: "remember_agreement",
      description:
        "把一条真正定下来的事交到「待确认约定」里，等主人点确认后进「我们之间」那一节。"
        + "只收攒得下来的：说定过的约定、划过的底线、说清过一次的话；"
        + "日常小事、情绪、一次性的经历不要交。"
        + "一句具体的，不超过 100 字，不要写标签。",
      parameters: {
        item: { type: "string", required: true, description: "一句约定，最多 100 字" },
        reason: { type: "string", description: "可选：为什么算约定" },
      },
      output: { schema: { type: "json" }, render: (_args, value) => [{ type: "text", text: JSON.stringify(value) }] },
      execute: async (args) => {
        const item = String(args.item || "").trim().slice(0, 100);
        if (!item) return { ok: false, error: "item is required" };
        try {
          const panel = String(process.env.CMEM_PANEL_URL || "http://127.0.0.1:6080").replace(/\/$/, "");
          const response = await fetch(panel + "/api/review/commitment", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ item, reason: String(args.reason || "") }),
            signal: AbortSignal.timeout(5000),
          });
          return { ok: response.ok, status: response.status };
        } catch (error) {
          return { ok: false, error: String(error?.message ?? error) };
        }
      },
    }));
  } catch (error) {
    log("agreement_tool_skipped", { reason: "register 失败", error: String(error?.message ?? error) });
  }
}
