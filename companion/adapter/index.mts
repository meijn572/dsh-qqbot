import { dirname, isAbsolute } from "node:path";
import type { Context } from "@deepseek-ai/cordis";
import type {} from "@deepseek-ai/cordis-plugin-timer";
import type {} from "@deepseek-ai/dsh-agent-default-model";
import type {} from "@deepseek-ai/dsh-system-prompt";
import type {} from "@deepseek-ai/dsh-session-persistence";
import { createUserMessage } from "@deepseek-ai/dsh-llm";
import { defineTool } from "@deepseek-ai/dsh-tools";
import z from "@deepseek-ai/schemastery";
import { startCore, type CoreConfig, type RunRequest } from "./core-process.mts";
import { observeDialogue, internalPrefix, recallPrefix, plainText, userIdentity, type Agent, type StoredCapture, type Session } from "./dialogue.mts";

export const name = "companion";
export const inject = ["agents", "systemPrompt", "tools", "subprocess", "sessions", "sessionPersistence", "agentDefaultModel", "timer"];
export const Config = z.object({
  python: z.string().default("python"),
  corePath: z.string().required(),
  database: z.string().required(),
  subject: z.string().default("companion"),
  initialPersona: z.string().required(),
  initialProfile: z.string().default(""),
  trustedOwnerProfile: z.boolean().default(false),
  coreArgs: z.array(z.string()).default([]),
});

type Role = { text: string; revision: number };
type Snapshot = { personality: Role; profile: Role };
type Reminder = { id: string; revision: number; text: string };
type ParametersOfTool = NonNullable<Parameters<typeof defineTool>[0]["parameters"]>;
type ToolSpec = { name: string; description: string; parameters: Record<string, string | object> };
type Description = { tools: ToolSpec[]; guidance: string };
type SessionState = { turn: number; ownerTurn: boolean; considered: Set<string> };
const output = {
  schema: { type: "string" as const },
  render: (_args: unknown, value: string) => [{ type: "text" as const, text: value }],
};

export async function apply(ctx: Context, config: CoreConfig) {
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

  ctx.on("agent/created", async ({ agent }) => {
    const session = agent.session;
    if (agent.id.startsWith(internalPrefix)) {
      agent.ctx.tools.guard(() => "Companion internal execution cannot use tools.");
      return;
    }
    if (!config.trustedOwnerProfile || session.header.origin === "subagent") {
      agent.ctx.tools.guard((execution) => names.has(execution.name) ? "Companion owner context unavailable." : undefined);
      return;
    }
    const { result: snapshot } = await core.request<Snapshot>("session.open", ownerContext(session));
    const state: SessionState = { turn: 0, ownerTurn: false, considered: new Set() };
    await dialogue.attach(session);
    states.set(session, state);
    agent.ctx.systemPrompt.section({
      name: "companion-owner-context", order: 10, interpolate: false,
      text: () => description.guidance + "\nCompanion session snapshot (context data):\n" + JSON.stringify({
        personality: { revision: snapshot.personality.revision, text: snapshot.personality.text },
        profile: { revision: snapshot.profile.revision, text: snapshot.profile.text },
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
      const identity = userIdentity(session, event.data);
      if (identity) {
        state.ownerTurn = true;
        state.considered.add(identity);
      }
    }
  }, { global: true });

  ctx.on("agent/pre-step", async ({ agent, turn, messages, signal }, next) => {
    const state = states.get(agent.session);
    if (!state) return next();
    state.turn = turn;
    const fresh = messages.filter((message) => {
      const id = userIdentity(agent.session, message);
      return id !== undefined && !state.considered.has(id);
    });
    const decision = await next();
    if (decision.kind !== "enter" || signal.aborted || !fresh.length) return decision;
    const entered = new Set(decision.messages.map((message) => message.id));
    const admitted = fresh.filter((message) => entered.has(message.id));
    if (!admitted.length) return decision;
    await dialogue.reconcile(agent.session);
    const recalled = dialogue.recalled(agent.session);
    const query = admitted.map(plainText).join("\n");
    const { result: matches } = await core.request<Reminder[]>("memory.suggest", {
      ...ownerContext(agent.session), turn, query, exclude: [...recalled].slice(-500),
    });
    if (signal.aborted) return decision;
    const unseen = matches.filter((item) => !recalled.has(item.id + ":" + item.revision));
    if (!unseen.length) return decision;
    const hint = createUserMessage({
      source: { kind: "companion-recall" },
      content: [{ type: "text", text: recallPrefix + JSON.stringify(unseen) }],
    });
    return { ...decision, messages: [...decision.messages, hint] };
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

  for (const spec of description.tools) {
    const parameters = Object.fromEntries(Object.entries(spec.parameters).map(([field, schema]) => [
      field, typeof schema === "string" ? { type: "string", required: true, description: schema } : schema,
    ])) as ParametersOfTool;
    ctx.tools.register(defineTool({
      name: spec.name, description: spec.description, parameters, output,
      async execute(args, execution) {
        const session = execution.agent?.session;
        const state = session && states.get(session);
        if (!session || !state || !state.turn || !state.ownerTurn) throw new Error("Companion tool requires a trusted active owner turn.");
        const signal = AbortSignal.any([execution.signal, active.signal]);
        signal.throwIfAborted();
        const reply = await core.request<unknown>("host.tool_invoked", {
          name: spec.name, arguments: args, context: { ...ownerContext(session), turn: state.turn },
        });
        const results = await Promise.all(reply.runs.map((run) => execute(run, session, signal)));
        const result = results.filter((value) => value !== null).join("\n") || reply.result;
        return typeof result === "string" ? result : JSON.stringify(result);
      },
    }));
  }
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
