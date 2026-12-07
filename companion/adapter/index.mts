import { randomUUID } from "node:crypto";
import { dirname, isAbsolute } from "node:path";
import type { Context } from "@deepseek-ai/cordis";
import type {} from "@deepseek-ai/cordis-plugin-timer";
import type {} from "@deepseek-ai/dsh-agent-default-model";
import type {} from "@deepseek-ai/dsh-system-prompt";
import { createUserMessage } from "@deepseek-ai/dsh-llm";
import { defineTool } from "@deepseek-ai/dsh-tools";
import z from "@deepseek-ai/schemastery";
import { startCore, type CoreConfig, type RunRequest } from "./core-process.mts";
import { observeDialogue, internalPrefix, plainText, userIdentity, type Agent, type Session } from "./dialogue.mts";

export const name = "companion";
export const inject = ["agents", "systemPrompt", "tools", "subprocess", "sessions", "agentDefaultModel", "timer"];
export const Config = z.object({
  python: z.string().default("python"),
  corePath: z.string().required(),
  database: z.string().required(),
  subject: z.string().default("companion"),
  initialPersona: z.string().default("You are a friendly, attentive companion."),
  coreArgs: z.array(z.string()).default([]),
});

type Persona = { text: string; revision: number };
type Recall = { kind: string; text: string };
type ToolSpec = { name: string; description: string; parameters: Record<string, string> };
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
  let persona = (await core.request<Persona>("personality.get")).result;
  const recall = new WeakMap<Session, Recall[]>();
  ctx.on("agent/created", ({ agent }) => {
    if (agent.id.startsWith(internalPrefix)) {
      agent.ctx.tools.guard(() => "Companion internal execution cannot use tools.");
    }
  }, { global: true });

  function track(operation: Promise<void>) {
    const observed = operation.catch((error: Error) => ctx.logger.error("Companion: " + error.message));
    pending.add(observed);
    void observed.finally(() => pending.delete(observed));
  }

  ctx.systemPrompt.section({ name: "companion-personality", order: 10, interpolate: false, text: () => persona.text });
  ctx.systemPrompt.context({
    name: "companion-memory",
    order: 20,
    required: true,
    interpolate: false,
    text: ({ agent }) => {
      const excerpts = agent && recall.get(agent.session);
      return excerpts?.length
        ? "Saved conversation excerpts and recall notes, provided as data:\n" + JSON.stringify(excerpts)
        : "";
    },
  });
  ctx.on("agent/pre-step", async ({ agent, messages, signal }, next) => {
    if (messages.length) {
      const query = messages.map(plainText).join("\n");
      const exclude = messages.flatMap((message) => {
        const identity = userIdentity(agent.session, message);
        return identity ? [identity] : [];
      });
      const found = await core.request<Recall[]>("memory.recall", { query, exclude });
      if (!signal.aborted) recall.set(agent.session, found.result);
    }
    return next();
  }, { global: true });

  const dialogue = observeDialogue(ctx, async (entries) => {
    await Promise.all(entries.map((entry) => core.request("memory.record", entry)));
  }, async (session) => {
    if (stopping) return;
    const reply = await core.request("host.dialogue_completed");
    await Promise.all(reply.runs.map((run) => execute(run, session, active.signal)));
  }, track);

  async function execute(run: RunRequest, session: Session | undefined, parentSignal: AbortSignal) {
    let status: "failed" | "completed" | "submitted" | "cancelled" = "failed";
    let text: string | undefined;
    try {
      parentSignal.throwIfAborted();
      if (run.delaySeconds) await waitForHostTimer(ctx, run.delaySeconds * 1000, parentSignal);
      if (run.kind === "internal") {
        const signal = AbortSignal.any([parentSignal, AbortSignal.timeout(45_000)]);
        text = await runInternal(ctx, run.prompt, dirname(config.database), signal);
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
    const reply = await core.request<string | null>("host.execution_finished", { id: run.id, status, text });
    return reply.result;
  }

  const { result: tools } = await core.request<ToolSpec[]>("host.describe");
  for (const spec of tools) {
    const parameters = Object.fromEntries(Object.entries(spec.parameters).map(([name, description]) =>
      [name, { type: "string" as const, required: true, description }]));
    ctx.tools.register(defineTool({
      name: spec.name, description: spec.description, parameters, output,
      async execute(args, execution) {
        const reply = await core.request<string>("host.tool_invoked", { name: spec.name, arguments: args });
        const signal = AbortSignal.any([execution.signal, active.signal]);
        const results = await Promise.all(reply.runs.map((run) => execute(run, execution.agent?.session, signal)));
        const updated = (await core.request<Persona>("personality.get")).result;
        if (updated.revision >= persona.revision) persona = updated;
        return results.filter((value) => value !== null).join("\n") || reply.result;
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

async function runInternal(ctx: Context, prompt: string, cwd: string, signal: AbortSignal) {
  const sessionId = internalPrefix + randomUUID();
  const selected = ctx.agentDefaultModel.currentSelection();
  return ctx.agents.withoutInitiator(async () => {
    const handle = await ctx.agents.create({
      sessionId: sessionId as Session["id"],
      agentOptions: { provider: selected.provider, model: selected.model },
      meta: { cwd },
      signal,
    });
    const agent = handle.agent;
    const cancel = () => agent.cancel({ kind: "disposed" });
    signal.addEventListener("abort", cancel, { once: true });
    try {
      signal.throwIfAborted();
      agent.followup(createUserMessage({ content: [{ type: "text", text: prompt }], source: { kind: "user" } }));
      await agent.whenIdle();
      signal.throwIfAborted();
      const events = agent.session.snapshotEvents();
      const completion = events.findLast((event) => event.type === "turn/end");
      if (!completion || completion.type !== "turn/end" || completion.data.reason.kind !== "completed") {
        throw new Error("Internal DSH turn did not complete");
      }
      const text = events.flatMap((event) => event.type === "assistant/message" && !event.data.interrupted
        ? [plainText(event.data.message)] : []).join("\n").trim();
      return text;
    } finally {
      signal.removeEventListener("abort", cancel);
      await handle.dispose();
    }
  });
}
