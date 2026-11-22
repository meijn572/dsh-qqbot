import { createHash } from "node:crypto";

function hash(text) {
  return createHash("sha256").update(String(text)).digest("hex").slice(0, 16);
}

export function renderState(state, prev, proactive, thinkCn) {
  if (!state) return { text: "", hashes: prev || {} };
  const hashes = { ...(prev || {}) };
  const blocks = [];

  // ---------- 1. 时间（每轮，中文） ----------
  const now = new Date();
  const dateStr = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  const rnd = state.render || {};

  // ---------- 1. 时间：不塞 ----------
  // dsh-time-context 插件每轮已经在 user 消息里注入带时区的时间，
  // 还带「距上一条消息过了多久」，比这里拼的更全。再塞一条是重复。

  // ---------- 2. 困意：不塞 ----------
  // 原来是按小时猜的（23 点后就说"困得睁不开眼"）。
  // 那是钟表的感觉，不是她的。真困不困，她自己从对话里能感觉到。

  // ---------- 3.5 还没完的事 ----------
  // 这里原来每轮无条件把最多 8 条 open 事件的标题摆进上下文。
  // 后果是那些事一直挂在她眼前 ——「毕业论文双选协议」摆了一整天，
  // 于是聊着表情包会突然拐去问「论文打算几点开」。
  // open 事件本来就在召回范围里（/hook/pre-step 检索 L1+L3），
  // 聊到相关的自然会被捞出来；没聊到就不该冒出来。
  // 所以这一块不再无条件注入。rnd.open_threads 服务端还会给，
  // 但只有主动开口那类场景才用得上，不该每轮塞。

  // ---------- 3.6 小本子提示：不塞 ----------
  // 「有想记下来的，就写一句便签」是行为指令。
  // 写便签的能力由工具描述负责（write_note 自己的说明就够了），
  // 不需要每轮在 user 消息里再提醒一遍。

  // ---------- 4. 身体（每轮都带） ----------
  // 档位词和服务端 /state 的 render.body 同源，也和她要报的增量词同根，
  // 所以她看到「有点困」就知道该往「比刚才困点」那边报。
  //
  // 每轮都塞而不去重：困倦和性欲一直在漂，跨档之前不提醒她就不知道自己变了。
  // 用户原话——先每轮都带，觉得引导太明显再改去重。
  const body = String(rnd.body || "").trim();
  if (body) blocks.push(body);

  // ---------- 5. 在干嘛（变了才加） ----------
  const act = String(state.activity || "").trim();
  if (act) {
    const actHash = hash(act);
    if (hashes.activity !== actHash) {
      hashes.activity = actHash;
      blocks.push(`你在：${act}。`);
    }
  }

  // ---------- 7. 关系状态 ----------
  // 撤掉了。关系两节已经从人格挪进 relationship 表，但注入时仍然接在人格段后面
  // （见 render_persona），所以她已经每轮都看得到。这里再塞一遍就是同一段内容说两次。
  //
  // 原来这里走的是 /state 的 relationship.summary —— 那份读的是 diary 表最后一条，
  // 日记停写后就冻在 11-15，和人格里的那份还可能不一致。

  // ---------- 7.5 思考链语言：删 ----------
  // 原来是 if (thinkCn) —— 但调用方 renderState(..., false) 永远传 false，
  // 这段从上线起就没生效过。留着只会让人以为它在起作用。

  // ---------- 8/9. 表情包频率、文字颜、emoji：搬去人格段 ----------
  // 这三条是配置（"大约每 N 句配一张"），性质和人设一样稳定，
  // 不该每轮伪装成用户消息。现在在 persona.mjs 的【铁律】里。

  if (!blocks.length) return { text: "", hashes };
  return {
    text: '<dsh-remembers source="state">\n' + blocks.join("\n") + "\n</dsh-remembers>",
    hashes,
  };
}
