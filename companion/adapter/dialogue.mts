import type { Context } from "@deepseek-ai/cordis";
import { createUserMessage } from "@deepseek-ai/dsh-llm";
import type {} from "@deepseek-ai/dsh-agent";
import type {} from "@deepseek-ai/dsh-session";

export type UserMessage = ReturnType<typeof createUserMessage>;
export type Agent = NonNullable<ReturnType<Context["agents"]["get"]>>;
export type Session = Agent["session"];
export const internalPrefix = "session-companion-internal-";

export function plainText(message: { content: readonly { type: string; text?: string }[] }): string {
  return message.content.filter((part) => part.type === "text").map((part) => part.text ?? "").join("\n");
}

export function userIdentity(session: Session, message: UserMessage): string | undefined {
  const source = message.source;
  if (source.kind === "user" && "rpcId" in source && typeof source.rpcId === "string") {
    return session.id + ":user:" + source.rpcId;
  }
}

export interface Entry {
  conversation: string;
  event_id: string;
  role: "user" | "assistant";
  text: string;
  attachments: { kind: "image" | "file"; id: string; name?: string }[];
  occurred_at_ms: number;
  source_seq: number;
  source_index: number;
}

function admission(session: Session, message: UserMessage, event: { time: number; seq: number }, index: number): Entry | undefined {
  const event_id = userIdentity(session, message);
  if (!event_id) return;
  const text = plainText(message);
  const attachments = message.content.flatMap((part) => {
    if (part.type !== "file" && part.type !== "image") return [];
    const { attachmentId, name } = part.attachment;
    return [{ kind: part.type, id: attachmentId, ...(name ? { name } : {}) }];
  });
  if (text.trim() || attachments.length) return {
    event_id, conversation: session.id, role: "user", text, attachments,
    occurred_at_ms: event.time, source_seq: event.seq, source_index: index,
  };
}

/** Restore from the persisted native log, ignoring fork-inherited events. */
function fromLog(session: Session, checkpoint: number | null) {
  const entries: Entry[] = [];
  let through = checkpoint;
  let trueUser = false;
  let replies: Entry[] = [];
  const start = (checkpoint === null ? 0 : checkpoint + 1) as Parameters<Session["snapshotEvents"]>[0];
  for (const event of session.snapshotEvents(start)) {
    if (!session.isOwnSeq(event.seq)) continue;
    if (event.type === "agent/inbox/spliced") {
      entries.push(...event.data.inserted.flatMap((message, index) => admission(session, message, event, index) ?? []));
    } else if (event.type === "turn/start") {
      trueUser = false;
      replies = [];
    } else if (event.type === "user/message" && event.surfaceOp === "append") {
      trueUser ||= userIdentity(session, event.data) !== undefined;
    } else if (event.type === "assistant/message" && event.surfaceOp === "append" && !event.data.interrupted) {
      const text = plainText(event.data.message);
      if (text.trim()) replies.push({
        conversation: session.id, event_id: session.id + ":assistant:" + event.seq, role: "assistant", text,
        attachments: [], occurred_at_ms: event.time, source_seq: event.seq, source_index: 0,
      });
    } else if (event.type === "turn/end") {
      through = event.seq;
      if (trueUser && event.data.reason.kind === "completed") entries.push(...replies);
      trueUser = false;
      replies = [];
    }
  }
  return { entries: entries.sort((a, b) => a.source_seq - b.source_seq || a.source_index - b.source_index), through };
}

export function observeDialogue(
  ctx: Context,
  trusted: (session: Session) => boolean,
  checkpoint: (session: Session) => Promise<number | null>,
  write: (session: Session, entries: Entry[], through: number | null) => Promise<void>,
  afterUserTurn: (session: Session) => Promise<void>,
  track: (operation: Promise<void>) => void,
) {
  const chains = new WeakMap<Session, Promise<void>>();
  const userTurns = new WeakMap<Session, number>();
  ctx.on("agent/inbox/claimed", ({ agent, turn, message }) => {
    if (trusted(agent.session) && userIdentity(agent.session, message)) userTurns.set(agent.session, turn);
  }, { global: true });

  function reconcile(session: Session) {
    if (!trusted(session)) return Promise.resolve();
    const prev = chains.get(session);
    const operation = (prev ? prev.catch(() => {}) : Promise.resolve()).then(async () => {
      const start = await checkpoint(session);
      if (start !== null && start >= session.seq) throw new Error("Native log is behind its saved Companion checkpoint");
      const material = fromLog(session, start);
      if (!material.entries.length && material.through === start) return;
      if (!await ctx.sessions.flush(session)) throw new Error("DSH did not confirm Session persistence");
      await write(session, material.entries, material.through);
    });
    chains.set(session, operation);
    return operation;
  }

  ctx.on("session/event", (session, event) => {
    if (!trusted(session)) return;
    if (event.type === "agent/inbox/spliced" && event.data.inserted.some((msg) => userIdentity(session, msg))) {
      track(reconcile(session));
    }
    if (event.type === "turn/end") {
      const completed = event.data.reason.kind === "completed" && userTurns.get(session) === event.data.turn;
      userTurns.delete(session);
      track(reconcile(session).then(() => completed ? afterUserTurn(session) : undefined));
    }
  }, { global: true });

  return {
    reconcile,
    submitFollowup(agent: Agent, prompt: string) {
      agent.followup(createUserMessage({ content: [{ type: "text", text: prompt }], source: { kind: "companion-followup" } }));
    },
  };
}
