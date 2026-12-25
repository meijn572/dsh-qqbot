import { randomBytes } from "node:crypto";
import type { Context } from "@deepseek-ai/cordis";
import { createUserMessage, isAgentLoopRequest } from "@deepseek-ai/dsh-llm";
import { plainText, userIdentity, type Session, type UserMessage } from "./dialogue.mts";
import type { CoreClient, CoreConfig } from "./core-process.mts";

type Answer = { text: string; receipt: object; stats: Record<string,unknown> };
type Pending = {
  message: UserMessage; answer: Answer; signal: AbortSignal; turn: number;
  seq?: number; success?: boolean;
};
type Exposure = {
  generation: number; prefix: string; receipt: object; seqs: Set<number>; pending?: Pending;
};

export function automaticRecall(ctx: Context, core: CoreClient, config: CoreConfig) {
  const states = new WeakMap<Session, Exposure>();
  const requests = new Map<string, Exposure>();
  let status = "";
  function visible(session: Session, state: Exposure) {
    return state.generation === session.surface.replaceGeneration &&
      [...state.seqs].every(seq => session.surface.nodes.includes(seq));
  }

  ctx.on("session/event", (session, event) => {
    const state = states.get(session);
    const pending = state?.pending;
    if (!state || !pending) return;
    if (event.type === "user/message" && event.surfaceOp === "append" &&
        event.data.id === pending.message.id && session.isOwnSeq(event.seq) &&
        plainText(event.data) === pending.answer.text) pending.seq = event.seq;
    if (event.type !== "turn/end" || pending.turn !== event.data.turn) return;
    requests.delete(session.id);
    state.pending = undefined;
    if (event.data.reason.kind !== "completed" || !pending.success || pending.signal.aborted ||
        pending.seq === undefined || !visible(session,state) || !session.surface.nodes.includes(pending.seq)) return;
    state.seqs.add(pending.seq);
    state.receipt = pending.answer.receipt;
  }, { global: true });

  // As with native Review, a compaction request can contain identical messages.
  ctx.on("llm/stream", (options, next) => {
    const pending = options.sessionId && requests.get(options.sessionId)?.pending;
    if (!pending || !isAgentLoopRequest(options) || pending.signal !== options.signal ||
        !options.messages.some(m => m.role === "user" && m.id === pending.message.id &&
          m.source.kind === "companion-recall" && plainText(m) === pending.answer.text)) return next();
    return (async function* () {
      for await (const part of next()) {
        if (part.type === "finish") pending.success = !["aborted","error"].includes(part.reason.kind);
        yield part;
      }
    })();
  }, { global: true });

  return async (session: Session, turn: number, admitted: UserMessage[], signal: AbortSignal) => {
    let state = states.get(session);
    if (!state || !visible(session,state)) {
      state = { generation: session.surface.replaceGeneration, prefix: randomBytes(4).toString("hex"),
        receipt: {}, seqs: new Set() };
      states.set(session,state);
    }
    const inputs = new Map(admitted.map(m => [userIdentity(session,m)!,m]));
    if (signal.aborted || !inputs.size) return;
    // Original dialogue already on this surface needs no second copy. Recompute
    // each step, never promote this view into a durable delivery receipt.
    const native: string[] = [];
    for (const seq of session.surface.nodes) {
      if (!session.isOwnSeq(seq)) continue;
      const event = session.eventAt(seq);
      if (event.surfaceOp !== "append") continue;
      if (event.type === "user/message") {
        const id = userIdentity(session,event.data);
        if (id) native.push(id);
      } else if (event.type === "assistant/message" && !event.data.interrupted) {
        native.push(session.id + ":assistant:" + seq);
      }
    }
    const { result } = await core.request<Answer>("memory.automatic", {
      owner: config.subject, conversation: session.id, turn, query: [...inputs.values()].map(plainText).join("\n"),
      exclude: [...inputs.keys()], exposure: { ...state.receipt, native }, prefix: state.prefix,
      n: config.recallNodes, e: config.recallEvents, g: config.recallGraph, ratio: config.originalBudget,
      candidate_limit: config.originalCandidateLimit, token_cap: config.originalTokenCap,
    });
    const { vector, vectorVersion, readyCount, pendingCount, counter, nodeCount, eventCount, graphCount,
      raw, unique, candidateLimit, cut, candidateDelta, ratioBudget, tokenCap, deliveredTokens,
      deliveredCount, remaining } = result.stats;
    if (vector === "failed" && status !== vector) {
      ctx.logger.warn("Companion vector encoding failed. Using BM25 until restart or model change.");
    }
    status = String(vector);
    ctx.logger.info("Companion retrieval " + JSON.stringify({ vector, vectorVersion, readyCount,
      pendingCount, counter, nodeCount, eventCount, graphCount, raw, unique, candidateLimit, cut,
      candidateDelta, ratioBudget, tokenCap, deliveredTokens, deliveredCount, remaining }));
    if (!result.text || signal.aborted || !visible(session,state)) return;
    const message = createUserMessage({source:{kind:"companion-recall"},content:[{type:"text",text:result.text}]});
    state.pending = { message, answer:result, signal, turn };
    requests.set(session.id,state);
    signal.addEventListener("abort", () => {
      if (requests.get(session.id)?.pending?.message === message) {
        requests.delete(session.id);
        state.pending = undefined;
      }
    }, { once:true });
    return message;
  };
}
