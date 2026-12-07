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

interface Turn {
  hasUser: boolean;
  replies: Entry[];
}

export interface Entry {
  conversation: string;
  event_id: string;
  role: "user" | "assistant";
  text: string;
  attachments?: { kind: "image" | "file"; id: string; name?: string }[];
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

export function observeDialogue(
  ctx: Context,
  write: (entries: Entry[]) => Promise<void>,
  afterUserTurn: (session: Session) => Promise<void>,
  track: (operation: Promise<void>) => void,
) {
  const followups = new WeakMap<Session, Set<string>>();
  const turns = new WeakMap<Session, Map<number, Turn>>();

  ctx.on("agent/inbox/claimed", ({ agent, turn, message }) => {
    const session = agent.session;
    if (session.id.startsWith(internalPrefix)) return;
    const hasUser = userIdentity(session, message) !== undefined;
    const isFollowup = followups.get(session)?.delete(message.id) ?? false;
    if (!hasUser && !isFollowup) return;
    const live = turns.get(session) ?? new Map<number, Turn>();
    const state = live.get(turn) ?? { hasUser: false, replies: [] };
    state.hasUser ||= hasUser;
    live.set(turn, state);
    turns.set(session, live);
  }, { global: true });

  ctx.on("session/event", (session, event) => {
    if (session.id.startsWith(internalPrefix)) return;
    if (event.type === "agent/inbox/spliced") {
      const entries = event.data.inserted.flatMap((message, index) => admission(session, message, event, index) ?? []);
      if (entries.length) track(write(entries));
      return;
    }
    const live = turns.get(session);
    if (!live) return;
    if (event.type === "assistant/message") {
      const state = live.get(event.data.turn);
      const text = plainText(event.data.message);
      if (state && !event.data.interrupted && event.surfaceOp === "append" && text.trim()) {
        state.replies.push({
          conversation: session.id, event_id: session.id + ":assistant:" + event.seq, role: "assistant", text,
          occurred_at_ms: event.time, source_seq: event.seq, source_index: 0,
        });
      }
    }
    if (event.type === "turn/end") {
      const state = live.get(event.data.turn);
      live.delete(event.data.turn);
      if (!state || event.data.reason.kind !== "completed") return;
      track((async () => {
        if (state.replies.length > 0) {
          if (!await ctx.sessions.flush(session)) throw new Error("DSH did not confirm Session persistence");
          await write(state.replies);
        }
        if (state.hasUser) await afterUserTurn(session);
      })());
    }
  }, { global: true });

  return {
    submitFollowup(agent: Agent, prompt: string) {
      const message = createUserMessage({ content: [{ type: "text", text: prompt }], source: { kind: "user" } });
      const ids = followups.get(agent.session) ?? new Set<string>();
      ids.add(message.id);
      followups.set(agent.session, ids);
      try {
        agent.followup(message);
      } catch (error) {
        ids.delete(message.id);
        throw error;
      }
    },
  };
}
