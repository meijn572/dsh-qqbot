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
  // **为什么每轮带、和下面「在做什么」不一样**：不是变化频率，也不是
  // 影响不影响语境 —— 两边都影响语境，而身体反而更"不变"
  // （实测相邻两次注入：身体 94% 重复、"你在" 67% 重复）。
  //
  // 区别在于**她能不能自己看见**：
  //   身体     数值由 body_state.drift 按小时漂移，她感知不到。
  //            不告诉她，她会照旧档位说话 —— 明明困得睁不开眼，
  //            还以为自己精神很好。→ 观测不到的必须每轮告知。
  //   你在     是她自己写进 state.activity 的，写的那一刻就知道。
  //            → 变了提一句是提醒，不是告知。
  //
  // 详见 docs/current/flows.md 1.1。
  const body = String(rnd.body || "").trim();
  if (body) blocks.push(body);

  // ---------- 5. 在干嘛（变了才加） ----------
  // 她自己写的，所以变了提一句就够（对比上面身体那段：那个必须每轮告知）。
  // 同样按会话去重 —— 哈希存在 stateFor(session) 上，换会话会重新注入一次。
  // 换会话时真的需要重来：新会话没有那条上下文，她不知道自己"在哪"。
  //
  // 它的问题是写少了会挂一句过期的话。现在两层兜：
  //   一、唤醒轮 SKIP 出口挂一句（activity 超 6 小时没更新才出现）
  //   二、current_activity() 不再拿 activity_log 猜一句顶上，空就是空
  // 详见 docs/current/flows.md 1.2。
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

  // ---------- 6. 现在几点（按小时去重） ----------
  // 2026-12-01：DSH 的 time-context 插件关掉了（它每轮 262 字，其中有用
  // 的只有时间戳本身）。改在这里带一行。
  //
  // ⚠️ 必须按「小时」去重，不能按分钟：每轮都变的话，缓存前缀每轮都断，
  //    那些本来能命中的历史全部要重算。
  const nowStamp = (() => {
    const d = new Date();
    const p2 = (n) => String(n).padStart(2, "0");
    return `${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:00`;
  })();
  const nowHash = hash(nowStamp);
  if (hashes.clock !== nowHash) {
    hashes.clock = nowHash;
    blocks.push(`现在：${nowStamp}。`);
  }

  if (!blocks.length) return { text: "", hashes };
  return {
    text: '<dsh-remembers source="state">\n' + blocks.join("\n") + "\n</dsh-remembers>",
    hashes,
  };
}
