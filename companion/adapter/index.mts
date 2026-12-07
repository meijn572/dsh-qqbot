import { randomUUID } from "node:crypto";
import { dirname, isAbsolute } from "node:path";
import type { Context } from "@deepseek-ai/cordis";
import type {} from "@deepseek-ai/cordis-plugin-timer";
import type {} from "@deepseek-ai/dsh-agent-default-model";
import type {} from "@deepseek-ai/dsh-system-prompt";
import { createUserMessage } from "@deepseek-ai/dsh-llm";
import { defineTool } from "@deepseek-ai/dsh-tools";
import z from "@deepseek-ai/schemastery";
import { startCore, type CoreConfig } from "./core-process.mts";
import { observeDialogue, internalPrefix, plainText, userIdentity, type Session } from "./dialogue.mts";

export const name = "companion";
export const inject = ["agents", "systemPrompt", "tools", "subprocess", "sessions", "agentDefaultModel", "timer"];
export const Config = z.object({
  python: z.string().default("python"),
  corePath: z.string().required(),
  database: z.string().required(),
  subject: z.string().default("companion"),
  initialPersona: z.string().default("You are a friendly, attentive companion."),
  activityEnabled: z.boolean().default(false),
  activityDelaySeconds: z.number().min(0.01).max(3600).default(60),
});

type Persona = { text: string; revision: number };
type Offer = { delaySeconds: number; prompt: string };
type NoteTask = { taskId: string; prompt: string };
type Recall = { kind: string; text: string };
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
  let stopping = false;
  ctx.effect(() => async () => {
    stopping = true;
    await Promise.allSettled([...pending]);
    await core.close();
  });
  let persona = await core.request<Persona>("personality.get");
  const recall = new WeakMap<Session, Recall[]>();
  const active = new AbortController();
  ctx.effect(() => () => active.abort());
  ctx.on("agent/created", ({ agent }) => {
    if (agent.id.startsWith(internalPrefix)) {
      agent.ctx.tools.guard(() => "Companion internal note tasks cannot use tools.");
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
      if (!signal.aborted) recall.set(agent.session, found);
    }
    return next();
  }, { global: true });

  const dialogue = observeDialogue(ctx, async (entries) => {
    for (const entry of entries) await core.request("memory.record", entry);
  }, async (session) => {
    if (!config.activityEnabled || stopping) return;
    const offer = await core.request<Offer | null>("activity.offer");
    if (!offer || stopping) return;
    ctx.timeout(() => {
      if (stopping) return;
      const agent = ctx.agents.get(session.id);
      if (agent?.session === session) {
        try { dialogue.offer(agent, offer.prompt); }
        catch (error) { ctx.logger.warn("Companion activity could not be queued: " + String(error)); }
      }
    }, offer.delaySeconds * 1000);
  }, track);

  ctx.tools.register(defineTool({
    name: "companion_update_personality",
    description: "Update the durable companion persona when the user asks for a personality change.",
    parameters: { text: { type: "string", required: true, description: "Complete new companion persona." } },
    output,
    async execute({ text }) {
      const updated = await core.request<Persona>("personality.update", { text });
      if (updated.revision >= persona.revision) persona = updated;
      return "Saved personality revision " + updated.revision;
    },
  }));
  ctx.tools.register(defineTool({
    name: "companion_make_recall_note",
    description: "Ask Companion Core to form a short recall note from recent recorded dialogue.",
    parameters: {},
    output,
    async execute(_args, execution) {
      const task = await core.request<NoteTask | null>("memory.prepare_note");
      if (!task) return "No new dialogue snapshot needs a recall note.";
      try {
        const signal = AbortSignal.any([execution.signal, active.signal, AbortSignal.timeout(45_000)]);
        const text = await runInternal(ctx, task.prompt, dirname(config.database), signal);
        await core.request("memory.finish_note", { task_id: task.taskId, text });
        return "Saved a recall note.";
      } catch (error) {
        await core.request("memory.finish_note", { task_id: task.taskId, text: null }).catch(() => {});
        throw error;
      }
    },
  }));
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
        throw new Error("Internal recall note did not complete");
      }
      const text = events.flatMap((event) => event.type === "assistant/message" && !event.data.interrupted
        ? [plainText(event.data.message)] : []).join("\n").trim();
      if (!text || text.length > 2000) throw new Error("Internal recall note output was empty or too long");
      return text;
    } finally {
      signal.removeEventListener("abort", cancel);
      await handle.dispose();
    }
  });
}
