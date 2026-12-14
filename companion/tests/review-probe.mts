/** Opt-in deterministic test glue. This module is not registered by the normal launcher. */
import { createHash, randomUUID } from "node:crypto";
import { setTimeout as delay } from "node:timers/promises";
import type { Context } from "@deepseek-ai/cordis";
import { createUserMessage } from "@deepseek-ai/dsh-llm";
import { defineTool } from "@deepseek-ai/dsh-tools";
import { startCore, type CoreConfig } from "./companion-adapter/core-process.mts";

const source = "companion-review-probe";
const wakeSource = "companion-review-probe-wake";
const output = { schema: { type: "string" as const },
  render: (_args: unknown, value: string) => [{ type: "text" as const, text: value }] };
const string = { type: "string", required: true };
const integer = { type: "integer", required: true };
const modes = ["zero", "write", "missing", "cancel", "unconfirmed", "tool_error", "flush", "stock", "defer"];
const sha = (value: string) => createHash("sha256").update(value, "utf8").digest("hex");
const content = (message: any) => message?.content?.filter((part: any) => part.type === "text")
  .map((part: any) => part.text).join("\n") ?? "";

export async function installReviewProbe(ctx: Context, config: CoreConfig, send: (type: string, fields: object) => void) {
  if (!config.trustedOwnerProfile || config.subject !== "fixture") throw new Error("Untrusted review probe configuration");
  const core = await startCore(ctx, config);
  ctx.effect(() => () => core.close());
  const agentState = new WeakMap<any, any>();
  const requestRuns = new Map<string, any>();
  const owner = config.subject;
  const request = async (method: string, options: object) => (await core.request<any>(method, options)).result;

  ctx.on("agent/created", ({ agent }) => {
    if (agent.id.startsWith("session-companion-internal-") || agent.session.header.origin === "subagent") return;
    const state = { ownerTurn: undefined, selected: undefined, run: undefined, barrier: undefined, wakeId: undefined };
    agentState.set(agent, state);
    agent.ctx.tools.guard((execution: any) => {
      if (!state.run?.turn) return;
      if (execution.agent !== agent || !state.run.allowed.has(execution.name)) return "Tool outside private review probe";
    });
  }, { global: true });

  ctx.tools.register(defineTool({
    name: "review_probe_choose", description: "Only for the deterministic ordinary-turn fixture.",
    parameters: { scenario: string as any }, output,
    async execute({ scenario }: any, execution: any) {
      const agent = execution.agent;
      const state = agentState.get(agent);
      if (!state?.ownerTurn || state.run || state.selected || !modes.includes(scenario)) {
        throw new Error("Probe requires its current trusted foreground turn");
      }
      const saved = await request("memory.capture_state", { owner, conversation: agent.session.id });
      if (!saved.projection) throw new Error("Foreground capture has not been established");
      state.selected = { scenario, turn: state.ownerTurn };
      send("probe-selected", { sessionId: agent.session.id, turn: state.ownerTurn, scenario });
      return "Selected a private review after this ordinary turn.";
    },
  }));

  ctx.on("agent/turn-stopping", ({ agent, turn }) => {
    const state = agentState.get(agent);
    if (state?.selected?.turn !== turn || state.run) return;
    const { scenario } = state.selected;
    state.selected = undefined;
    const prompt = createUserMessage({ source: { kind: source }, content: [
      { type: "text", text: "Fixture review. Use the delivered fixed material, then confirm or defer. Scenario: " + scenario },
    ] });
    const run = { scenario, prompt, precedingTurn: turn, turn: undefined, disposed: [], allowed: new Set<string>(),
      chunks: new Map(), previousEnd: undefined, error: false, admitted: false };
    state.run = run;
    requestRuns.set(agent.session.id, run);
    agent.inbox.prepend("next-turn", prompt);
  }, { global: true });

  function privateTool(agent: any, run: any, name: string, parameters: any,
                       invoke: (args: any, execution: any) => Promise<any>) {
    run.allowed.add(name);
    run.disposed.push(agent.ctx.tools.register(defineTool({
      name, description: "Deterministic private review probe tool.", parameters, output,
      async execute(args: any, execution: any) {
        const state = agentState.get(agent);
        if (state?.run !== run || execution.agent !== agent || !run.turn || !run.context || !run.admitted) {
          throw new Error("Missing active admitted review identity");
        }
        try {
          execution.signal.throwIfAborted();
          return JSON.stringify(await invoke(args, execution));
        } catch (error) {
          run.error = true;
          throw error;
        }
      },
    })));
  }

  ctx.on("agent/inbox/claimed", ({ agent, turn, message }) => {
    const state = agentState.get(agent);
    if (!state) return;
    if (message.source.kind === "user" && "rpcId" in message.source) state.ownerTurn = turn;
    const run = state.run;
    if (!run || message.id !== run.prompt.id) return;
    run.turn = turn;
    // The probe preset inherits the native root. Disposing a scoped root
    // would leave the next turn without a registry on DSH 0.3.
    run.disposed.push(agent.ctx.tools.restrict({ allow: [] }));
    const review = (method: string, args: object = {}) => request("review." + method, { context: run.context, ...args });
    privateTool(agent, run, "review_probe_page", {}, () => review("page"));
    privateTool(agent, run, "review_probe_material", { event_id: string, offset: integer }, async (args, execution) => {
      const result = await review("material", args);
      run.chunks.set(execution.callId, { id: result.delivery_id, digest: sha(result.payload), done: false });
      return run.scenario === "missing" ? { ...result, payload: result.payload.slice(0, -1) } : result;
    });
    privateTool(agent, run, "review_probe_confirm", { expected_operations: integer }, args => review("confirm", args));
    privateTool(agent, run, "review_probe_defer", {}, async () => {
      run.deferred = true;
      return { state: "deferred" };
    });
    privateTool(agent, run, "memory_create", { text: string }, (arguments_, execution) =>
      review("tool", { name: "memory_create", arguments: arguments_, call_id: execution.callId }));
    send("probe-claim", { sessionId: agent.session.id, turn, precedingTurn: run.precedingTurn, messageId: message.id });
  }, { global: true });
  ctx.on("agent/pre-step", async ({ agent, turn, messages, signal }, next) => {
    const state = agentState.get(agent);
    if (!state) return next();
    if (state.barrier) await state.barrier;
    if (state.run?.turn === turn) {
      const run = state.run;
      if (messages.some(message => message.source.kind === "user" || message.source.kind === "companion-followup")) {
        run.error = true;
        send("probe-mixed", { sessionId: agent.session.id, turn });
        return { kind: "reject" };
      }
      if (!run.context) {
        if (run.previousEnd?.data.reason.kind !== "completed") return { kind: "reject" };
        for (let n = 0; n < 100; n++) {
          const captured = await request("memory.capture_state", { owner, conversation: agent.session.id });
          if (captured.projection?.next_seq > run.previousEnd.seq) break;
          if (n === 99) throw new Error("Previous turn was not captured");
          await delay(20, undefined, { signal });
        }
        const candidate = await request("review.candidate", { owner });
        if (candidate.state === "empty") return { kind: "reject" };
        const batch = await request("review.prepare", { owner, limit: 2 });
        const started = await request("review.start", { owner, batch_id: batch.batch_id, session_id: agent.session.id,
          run_id: randomUUID(), foreground: true });
        run.context = started.context;
        run.signal = signal;
        try {
          await request("review.status", { context: { ...run.context, run_id: "invalid-fixture-run" } });
          throw new Error("Core accepted mismatched fixture run");
        } catch (error) {
          if (!String(error).includes("identity mismatch")) throw error;
        }
        send("probe-start", { sessionId: agent.session.id, turn, context: run.context, batch,
          precedingEnd: run.previousEnd.seq });
      }
    }
    const decision = await next();
    if (decision.kind === "enter" && state.wakeId) {
      return { ...decision, messages: decision.messages.filter(message => message.id !== state.wakeId) };
    }
    return decision;
  }, { global: true });

  async function settle(agent: any, run: any, event: any) {
    let result;
    let outcome = event.data.reason.kind === "aborted" ? "cancelled" : run.deferred ? "deferred" : "failed";
    let flushed = false;
    if (run.context) {
      if (event.data.reason.kind === "completed" && !run.error && !run.signal?.aborted && run.admitted && run.requests && !run.deferred) {
        let removeFault: (() => void) | undefined;
        try {
          if (run.scenario === "flush") {
            let armed = true;
            removeFault = ctx.on("session/flush", session => {
              // Fail the Review's explicit flush, not the foreground checkpoint queued behind it.
              if (session !== agent.session || !armed) return;
              armed = false;
              throw new Error("Injected review probe flush fault");
            }, { global: true });
          }
          flushed = await ctx.sessions.flush(agent.session);
          if (flushed && !run.signal?.aborted) {
            const handle = await ctx.sessionPersistence.open(agent.session.id, "read");
            try {
              const { events } = await handle.read(event.seq, 1);
              const saved = events[0];
              const matches = saved?.type === "turn/end" && saved.seq === event.seq &&
                saved.data.turn === run.turn && saved.data.reason.kind === "completed" && agent.session.isOwnSeq(saved.seq);
              const status = await request("review.status", { context: run.context });
              if (matches && status.state === "ready" && !run.signal?.aborted) outcome = "succeeded";
            } finally { await handle.close(); }
          }
        } catch (error) {
          send("probe-flush-error", { sessionId: agent.session.id, error: String(error) });
        } finally { removeFault?.(); }
      }
      result = await request("review.finish", { context: run.context,
        terminal_id: run.prompt.id + ":" + event.seq, outcome });
      if (outcome === "succeeded") {
        const replay = await request("review.finish", { context: run.context,
          terminal_id: run.prompt.id + ":" + event.seq, outcome });
        if (JSON.stringify(result) !== JSON.stringify(replay)) throw new Error("Receipt replay mismatch");
      }
    }
    send("probe-settled", { sessionId: agent.session.id, scenario: run.scenario, turn: run.turn, kind: event.data.reason.kind,
      flushed, outcome, state: result?.state, receipt: result?.receipt, chunks: run.chunks.size });
  }

  ctx.on("session/event", (session, event) => {
    const agent = ctx.agents.get(session.id);
    if (!agent || agent.session !== session || !session.isOwnSeq(event.seq)) return;
    const state = agentState.get(agent);
    if (!state) return;
    const run = state.run;
    if (event.type === "turn/end" && state.ownerTurn === event.data.turn) state.ownerTurn = undefined;
    if (!run) return;
    if (event.type === "turn/end" && event.data.turn === run.precedingTurn) run.previousEnd = event;
    if (!run.turn) return;
    if (event.type === "user/message" && event.surfaceOp === "append" && event.data.id === run.prompt.id) {
      run.admitted = true;
      send("probe-admitted", { sessionId: session.id, turn: run.turn, messageId: event.data.id, seq: event.seq });
    }
    if (event.type === "tool/result" && event.data.turn === run.turn &&
        (event.data.error || (event.data.message.source as any).isError || (event.data.message as any).isError)) {
      run.error = true;
    }
    if (event.type === "turn/end" && event.data.turn === run.turn) {
      state.run = undefined;
      requestRuns.delete(session.id);
      for (const dispose of run.disposed.reverse()) dispose();
      const barrier = Promise.resolve().then(() => settle(agent, run, event)).catch(error => {
        send("probe-settle-error", { sessionId: session.id, error: String(error) });
      });
      state.barrier = barrier;
      void barrier.then(() => {
        if (state.barrier === barrier) state.barrier = undefined;
        if (event.data.reason.kind !== "completed") void agent.whenIdle().then(() => {
          if (agent.status !== "idle" || !agent.inbox.nextTurn.length) return;
          const wake = createUserMessage({ source: { kind: wakeSource }, content: [{ type: "text", text: "Probe queue wake" }] });
          state.wakeId = wake.id;
          agent.send(wake, "next-step", true);
        });
      });
    }
  }, { global: true });

  return {
    async observeRequest(requestOptions: any, message: any) {
      const run = requestRuns.get(requestOptions.sessionId);
      if (!run?.context || message?.id !== run.prompt.id) return;
      run.requests = (run.requests ?? 0) + 1;
      const names = (requestOptions.tools ?? []).map((tool: any) => tool.name ?? tool.function?.name).sort();
      const expected = [...run.allowed].sort();
      const schemaMatches = JSON.stringify(names) === JSON.stringify(expected);
      if (!schemaMatches) {
        run.error = true;
        send("probe-schema-error", { sessionId: requestOptions.sessionId, names, expected });
      }
      for (const [callId, expectedChunk] of run.chunks) {
        if (expectedChunk.done || !schemaMatches) continue;
        const message = requestOptions.messages.find((item: any) => item.role === "tool" && item.source.callId === callId);
        if (!message) continue;
        let value;
        try { value = JSON.parse(content(message)); } catch { /* A changed result is not acknowledged. */ }
        const valid = value?.delivery_id === expectedChunk.id && typeof value?.payload === "string" &&
          sha(value.payload) === expectedChunk.digest;
        if (valid) {
          await request("review.acknowledge", { context: run.context, delivery_id: expectedChunk.id, sha256: expectedChunk.digest });
          expectedChunk.done = true;
        } else run.error = true;
        send("probe-fragment", { sessionId: requestOptions.sessionId, turn: run.turn, callId, valid });
      }
      send("probe-request", { sessionId: requestOptions.sessionId, turn: run.turn, names, scenario: run.scenario,
        hasA: requestOptions.messages.some((item: any) => item.role === "assistant" && content(item) === "ANSWER_PROBE_A"),
        hasQueuedInput: requestOptions.messages.some((item: any) => item.role === "user" && content(item).startsWith("TEST_PROBE_B")),
      });
      return schemaMatches ? run.scenario : "schema-blocked";
    },
  };
}
