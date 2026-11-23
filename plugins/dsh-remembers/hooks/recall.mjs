/** pre-step hook：召回策略在服务端，这里只负责「本会话只注入新的」。 */

/**
 * 拿召回结果，按 id 过滤掉本会话已经注入过的。
 *
 * 为什么要过滤：召回按「这一轮该想起什么」组织，但聊的话题就那么多，
 * 同一件事会在几十轮里反复被召回。注入一次后它已经在会话历史里了，
 * 再注入一遍没有任何信息增量，只是把上下文吃掉 ——
 * 实测一个会话里召回注入占 81%（141K/175K 字），当前对话只占 12.6%。
 *
 * @param client   MemoryClient
 * @param payload  { request_id, session, scope, messages }
 * @param seen     本会话已注入过的记忆 id 集合（调用方维护，会被就地更新）
 * @returns        拼好的召回块；没有新内容时返回空串
 */
export async function loadRecall(client, payload, seen) {
  const res = await client.hookPreStep(payload);
  if (!res) return "";

  const entries = Array.isArray(res.entries) ? res.entries : [];
  // 服务端没给结构化条目（老版本或别的路径）：退回整块，不做去重
  if (!entries.length) return String(res.recall || "");

  const fresh = [];
  for (const one of entries) {
    const id = Number(one?.id) || 0;
    // 没有 id 的（理论上不会有）一律放行，宁可重复也别丢
    if (id && seen && seen.has(id)) continue;
    if (id && seen) seen.add(id);
    const text = String(one?.text || "").trim();
    if (text) fresh.push(text);
  }
  if (!fresh.length) return "";

  // 头部照旧：告诉模型这是「记得的事」不是刚听到的
  const header = String(res.recall || "").split("\n")[0] || "";
  const head = header.startsWith("以下是你记得的事") ? String(res.recall).split("\n").slice(0, 5).join("\n") : "";
  return head ? `${head}\n${fresh.join("\n")}` : fresh.join("\n");
}
