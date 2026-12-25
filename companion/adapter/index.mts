import { dirname, isAbsolute } from "node:path";
import type { Context } from "@deepseek-ai/cordis";
import type {} from "@deepseek-ai/cordis-plugin-timer";
import type {} from "@deepseek-ai/dsh-agent-default-model";
import type {} from "@deepseek-ai/dsh-system-prompt";
import type {} from "@deepseek-ai/dsh-session-persistence";
import { createUserMessage } from "@deepseek-ai/dsh-llm";
import { defineTool } from "@deepseek-ai/dsh-tools";
import { AgentToolRegistry } from "@deepseek-ai/dsh-tools/pipeline";
import z from "@deepseek-ai/schemastery";
import { CoreTimeout, startCore, type CoreConfig, type RunRequest } from "./core-process.mts";
import { nativeReview, reviewControls, type ReviewResult } from "./native-review.mts";
import { nativePins, type PinSnapshot } from "./native-pins.mts";
import { automaticRecall } from "./recall.mts";
import { observeDialogue, internalPrefix, plainText, userIdentity, type Agent, type StoredCapture, type Session } from "./dialogue.mts";

export const name = "companion";
export const inject = ["agents", "systemPrompt", "tools", "subprocess", "sessions", "sessionPersistence", "agentDefaultModel", "timer", "llm"];
export const Config = z.object({
  python: z.string().default("python"),
  corePath: z.string().required(),
  database: z.string().required(),
  subject: z.string().default("companion"),
  initialPersona: z.string().required(),
  initialProfile: z.string().default(""),
  trustedOwnerProfile: z.boolean().default(false),
  coreArgs: z.array(z.string()).default([]),
  enableNativeReview: z.boolean().default(false),
  trial: z.boolean().default(false),
  reviewTimeoutMs: z.number().min(50).default(60000),
  recallNodes: z.number().default(3),
  recallEvents: z.number().default(3),
  recallGraph: z.number().default(3),
  originalBudget: z.number().default(0.25),
  originalCandidateLimit: z.number().default(32),
  originalTokenCap: z.number().default(4096),
});

type Role = { text: string; revision: number };
type Snapshot = { personality: Role; profile: Role; global_context?: PinSnapshot | null; last_review?: ReviewResult | null };
type ParametersOfTool = NonNullable<Parameters<typeof defineTool>[0]["parameters"]>;
type ToolSpec = { name: string; description: string; parameters: Record<string, string | object> };
type Description = { tools: ToolSpec[]; review_tools: ToolSpec[]; foreground_writes: string[]; guidance: string };
type SessionState = { turn: number; step: number; ownerTurn: boolean };
const output = {
  schema: { type: "string" as const },
  render: (_args: unknown, value: string) => [{ type: "text" as const, text: value }],
};

export async function apply(ctx: Context, config: CoreConfig) {
  for (const bound of [config.originalCandidateLimit, config.originalTokenCap]) {
    if (!Number.isSafeInteger(bound) || bound < 0) throw new Error("Invalid original retrieval bounds");
  }
  if (!isAbsolute(config.corePath) || !isAbsolute(config.database)) {
    throw new Error("Companion requires absolute Core and database paths");
  }
  const core = await startCore(ctx, config);
  const pending = new Set<Promise<void>>();
  const active = new AbortController();
  let stopping = false;
  ctx.effect(() => async () => {
    stopping = true;
    active.abort();
    await Promise.allSettled([...pending]);
    await core.close();
  });

  const { result: description } = await core.request<Description>("host.describe");
  const names = new Set(description.tools.map((tool) => tool.name));
  const reviewNames = new Set(description.review_tools.map(spec => spec.name));
  // A new Agent sees no Companion tools until its trusted attachment finishes.
  const registry = new AgentToolRegistry();
  const ordinaryTools = [...names].filter(name => config.enableNativeReview || name !== "global_pin_list");
  if (config.enableNativeReview) ordinaryTools.push("review_choose");
  const reviewTools = [...new Set([...reviewNames, "original_read", ...reviewControls])].filter(name => name !== "review_choose");
  const states = new WeakMap<Session, SessionState>();
  const ownerContext = (session: Session) => ({ owner: config.subject, conversation: session.id });

  function track(operation: Promise<void>) {
    const observed = operation.catch((error: Error) => ctx.logger.error("Companion: " + error.message));
    pending.add(observed);
    void observed.finally(() => pending.delete(observed));
  }

  const dialogue = observeDialogue(ctx,
    async (session) => (await core.request<StoredCapture>("memory.capture_state", ownerContext(session))).result,
    async (session, update) => {
      await core.request("memory.project_capture", { ...ownerContext(session), ...update });
    },
    async (session) => {
      if (stopping) return;
      const reply = await core.request("host.dialogue_completed", ownerContext(session));
      await Promise.all(reply.runs.map((run) => execute(run, session, active.signal)));
    }, track);
  const review = nativeReview(ctx, core, config.subject, reviewNames, dialogue.reconcile,
    config.enableNativeReview, track, config.reviewTimeoutMs,
    (agent, reviewing) => registry.set(agent, reviewing ? reviewTools : ordinaryTools));
  const pins = nativePins(ctx, core, config.subject, track);
  const recall = automaticRecall(ctx, core, config);
  if (config.enableNativeReview) await review.recover();

  ctx.on("agent/created", async ({ agent }) => {
    const session = agent.session;
    if (agent.id.startsWith(internalPrefix)) {
      agent.ctx.tools.guard(() => "Companion internal execution cannot use tools.");
      return;
    }
    if (!config.trustedOwnerProfile || session.header.origin === "subagent" || session.header.origin === "side") {
      agent.ctx.tools.guard((execution) => (names.has(execution.name) || reviewNames.has(execution.name) || reviewControls.has(execution.name))
        ? "Companion owner context unavailable." : undefined);
      return;
    }
    const { result: snapshot } = await core.request<Snapshot>("session.open", {
      ...ownerContext(session), with_context: config.enableNativeReview,
    });
    const state: SessionState = { turn: 0, step: 0, ownerTurn: false };
    await dialogue.attach(session);
    states.set(session, state);
    review.attach(agent, snapshot.last_review);
    // The Web controller calls this method after attachment validation and before inbox admission.
    if (config.trial) {
      const steer = agent.steer.bind(agent);
      agent.steer = message => userIdentity(session, message) ? agent.followup(message) : steer(message);
    }
    await pins.attach(session, snapshot.global_context);
    registry.set(agent, ordinaryTools);
    const { personality, profile } = snapshot;
    agent.ctx.systemPrompt.section({
      name: "companion-owner-context", order: 10, interpolate: false,
      complete: config.trial,
      text: () => description.guidance + (config.trial
        ? " In this trial, use review_choose only when the owner asks to review recent experiences." : "") +
        (config.enableNativeReview ? " Ordinary memory writes commit immediately. Only use entry_* and the other " +
          "review_* tools inside a dedicated Review. Review changes are provisional until a final host result." : "") +
        "\nCompanion session snapshot (context data):\n" + JSON.stringify({
        personality: { revision: personality.revision, text: personality.text },
        profile: { revision: profile.revision, text: profile.text },
      }),
    });
  }, { global: true });

  ctx.on("session/event", (session, event) => {
    const state = states.get(session);
    if (!state) return;
    if (event.type === "turn/end") {
      state.turn = 0;
      state.ownerTurn = false;
    }
    if (event.type === "user/message" && event.surfaceOp === "append") {
      if (userIdentity(session, event.data)) state.ownerTurn = true;
    }
  }, { global: true });

  ctx.on("agent/pre-step", async ({ agent, turn, step, messages, signal }, next) => {
    const state = states.get(agent.session);
    if (!state) return next();
    state.turn = turn;
    state.step = step;
    // DSH deduplicates RPCs and only returns claims for unopened steps.
    const fresh = messages.filter(message => userIdentity(agent.session, message));
    const reviewStep = await review.prepare(agent, turn, messages, signal);
    if (reviewStep?.reject) return { kind: "reject" };
    const decision = await next();
    if (decision.kind !== "enter" || signal.aborted) return decision;
    const scoped = { ...decision, messages: review.retain(agent, turn, decision.messages, reviewStep?.text) };
    if (reviewStep || !fresh.length) return scoped;
    const entered = new Set(scoped.messages.map((message) => message.id));
    const admitted = fresh.filter((message) => entered.has(message.id));
    if (!admitted.length) return scoped;
    const notice = review.resultMessage(agent.session);
    if (notice) scoped.messages.push(notice);
    const pin = pins.message(agent.session);
    if (pin) scoped.messages.push(pin);
    try {
      await dialogue.reconcile(agent.session);
      const hint = await recall(agent.session, turn, admitted, signal);
      if (hint && !signal.aborted) scoped.messages.push(hint);
    } catch (error) {
      ctx.logger.warn("Companion automatic recall skipped: " + (error as Error).message);
    }
    return scoped;
  }, { global: true });

  async function execute(run: RunRequest, session: Session | undefined, parentSignal: AbortSignal) {
    let status: "failed" | "completed" | "submitted" | "cancelled" = "failed";
    let text: string | undefined;
    const sessionId = run.kind === "internal" ? internalPrefix + run.id : undefined;
    try {
      parentSignal.throwIfAborted();
      if (run.delaySeconds) await waitForHostTimer(ctx, run.delaySeconds * 1000, parentSignal);
      if (run.kind === "internal") {
        const signal = AbortSignal.any([parentSignal, AbortSignal.timeout(45_000)]);
        text = await runInternal(ctx, sessionId!, run.prompt, dirname(config.database), signal);
        status = "completed";
      } else if (run.kind === "followup") {
        const agent: Agent | undefined = session && ctx.agents.get(session.id);
        if (!agent || agent.session !== session) throw new Error("Native Session is unavailable for follow-up");
        dialogue.submitFollowup(agent, run.prompt);
        status = "submitted";
      }
    } catch (error) {
      status = parentSignal.aborted ? "cancelled" : "failed";
      if (status === "failed") ctx.logger.warn("Companion host execution: " + String(error));
    }
    const reply = await core.request<string | null>("host.execution_finished", { id: run.id, status, text, session_id: sessionId });
    return reply.result;
  }

  const specs = new Map(description.tools.filter(spec => config.enableNativeReview || spec.name !== "global_pin_list")
    .map(spec => [spec.name, spec]));
  if (config.enableNativeReview) {
    for (const spec of description.review_tools) if (!specs.has(spec.name)) specs.set(spec.name, spec);
    const originalRead = specs.get("original_read")!;
    specs.set("original_read", { ...originalRead,
      description: originalRead.description + " In a Review, use one event_id and no before/after. " +
        "The payload is a JSON string with fragment and next_offset. Use the returned next_offset for the same event " +
        "until it is null. Previews do not count as reading the original.",
      parameters: { ...originalRead.parameters, offset: { type: "integer", description: "Next Review material offset." } } });
    const required = (type: string, description: string) => ({ type, required: true, description });
    for (const spec of [
      { name: "review_choose", description: "In a normal owner turn, choose start or defer for newly captured material.",
        parameters: { decision: required("string", "start or defer") } },
      { name: "review_members", description: "List the fixed batch in intake order. Pass next_offset as offset for the next page until null.",
        parameters: { offset: { type: "integer", description: "Member offset." }, limit: { type: "integer", description: "Page size." } } },
      { name: "review_evidence", description: "Get a view for the exact first and last event IDs, after reading each original fully. Use view, first and last in the memory operation's evidence array.",
        parameters: { first: required("string", "First event ID"), last: required("string", "Last event ID") } },
      { name: "review_confirm", description: "Confirm your reviewed batch and staged plan. Zero changes are allowed.",
        parameters: { expected_operations: required("integer", "Number of staged operations.") } },
      { name: "review_defer", description: "End this Review without settling the batch.", parameters: {} },
    ]) specs.set(spec.name, spec);
  }
  for (const spec of specs.values()) {
    const parameters = Object.fromEntries(Object.entries(spec.parameters).map(([field, schema]) => [
      field, typeof schema === "string" ? { type: "string", required: true, description: schema } : schema,
    ])) as ParametersOfTool;
    registry.register(defineTool({
      name: spec.name, description: spec.description, parameters, output,
      // DSH may overlap independent reads. Control calls, cursor advancement
      // and writes remain exclusive barriers in the model's declared order.
      isConcurrencySafe: () => ["role_read", "memory_read", "pin_read", "global_pin_list",
        "original_read", "review_members"].includes(spec.name),
      async execute(args, execution) {
        const session = execution.agent?.session;
        const state = session && states.get(session);
        const agent = execution.agent;
        if (!agent || !session || !state || !state.turn) throw new Error("Companion tool requires a trusted active owner turn.");
        if (review.active(agent, state.turn)) {
          return JSON.stringify(await review.tool(agent, state.turn, state.step, spec.name, args, execution.callId));
        }
        if (!state.ownerTurn) throw new Error("Companion tool requires a trusted active owner turn.");
        if (spec.name === "review_choose") return JSON.stringify(await review.choose(agent, state.turn, (args as any).decision));
        if (!names.has(spec.name)) throw new Error("This tool requires an active Companion Review.");
        const signal = AbortSignal.any([execution.signal, active.signal]);
        signal.throwIfAborted();
        if (spec.name === "original_search" || spec.name === "original_read") await dialogue.reconcile(session);
        signal.throwIfAborted();
        const write = description.foreground_writes.includes(spec.name);
        const params = {
          name: spec.name, arguments: args, context: { ...ownerContext(session), turn: state.turn },
          // A provider can reuse a call ID in a later step of the same turn.
          ...(write ? { call_id: state.step + ":" + execution.callId } : {}),
        };
        const reply = await core.request("host.tool_invoked", params).catch(async error => {
          if (!write || !(error instanceof CoreTimeout)) throw error;
          // Reuse this call identity even if the first write already committed.
          signal.throwIfAborted();
          return core.request("host.tool_invoked", params);
        });
        const results = await Promise.all(reply.runs.map((run) => execute(run, session, signal)));
        const result = results.filter((value) => value !== null).join("\n") || reply.result;
        return typeof result === "string" ? result : JSON.stringify(result);
      },
    }));
  }
  ctx.tools.include(registry);
}

function waitForHostTimer(ctx: Context, milliseconds: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    signal.throwIfAborted();
    const cancel = () => {
      dispose();
      reject(signal.reason);
    };
    const dispose = ctx.timeout(() => {
      signal.removeEventListener("abort", cancel);
      resolve();
    }, milliseconds);
    signal.addEventListener("abort", cancel, { once: true });
  });
}

async function runInternal(ctx: Context, sessionId: string, prompt: string, cwd: string, signal: AbortSignal) {
  const selected = ctx.agentDefaultModel.currentSelection();
  return ctx.agents.withoutInitiator(async () => {
    const handle = await ctx.agents.create({
      sessionId: sessionId as Session["id"],
      agentOptions: { provider: selected.provider, model: selected.model },
      meta: { cwd },
      signal,
    });
    const agent = handle.agent;
    const message = createUserMessage({
      content: [{ type: "text", text: prompt }], source: { kind: "companion-internal" },
    });
    const replies = new Map<number, string>();
    let turn: number | undefined;
    let admitted = false;
    let mixedInput = false;
    let ended = false;
    let completed = false;
    const unlisten = ctx.on("session/event", (session, event) => {
      if (session !== agent.session || !session.isOwnSeq(event.seq) || ended) return;
      if (event.type === "turn/start" && !admitted) {
        turn = event.data.turn;
        mixedInput = false;
      }
      if (event.type === "user/message" && event.surfaceOp === "append" && turn !== undefined) {
        if (event.data.id === message.id) admitted = true;
        else if (["user", "companion-internal", "companion-followup"].includes(event.data.source.kind)) mixedInput = true;
      }
      if (event.type === "assistant/message" && admitted && event.data.turn === turn
          && event.surfaceOp === "append" && !event.data.interrupted) {
        replies.set(event.seq, plainText(event.data.message));
      }
      if (event.type === "turn/end" && admitted && event.data.turn === turn) {
        ended = true;
        completed = !mixedInput && event.data.reason.kind === "completed";
      }
    }, { global: true });
    const cancel = () => agent.cancel({ kind: "disposed" });
    signal.addEventListener("abort", cancel, { once: true });
    try {
      signal.throwIfAborted();
      agent.followup(message);
      await agent.whenIdle();
      signal.throwIfAborted();
      if (!completed) throw new Error("Internal DSH turn did not complete");
      if (!await ctx.sessions.flush(agent.session)) throw new Error("DSH did not confirm internal Session persistence");
      signal.throwIfAborted();
      return [...replies].sort(([a], [b]) => a - b).map(([, text]) => text).join("\n").trim();
    } finally {
      unlisten();
      signal.removeEventListener("abort", cancel);
      await handle.dispose();
    }
  });
}
