import type { Context } from "@deepseek-ai/cordis";
import { createUserMessage } from "@deepseek-ai/dsh-llm";
import type { CoreClient } from "./core-process.mts";
import type { Session } from "./dialogue.mts";

export const pinSource = "companion-global-context";
export type PinSnapshot = {
  token: string;
  injected_seq: number | null;
  items: { binding_id: string; binding_version: number; node_id: string; node_revision: number; text: string }[];
};

export function nativePins(ctx: Context, core: CoreClient, owner: string, track: (p: Promise<void>) => void) {
  const pending = new WeakMap<Session, PinSnapshot>();
  const save = (session: Session, token: string, seq: number) =>
    core.request("session.pin_context_saved", { owner, conversation: session.id, token, seq });

  async function attach(session: Session, value?: PinSnapshot | null) {
    if (!value || value.injected_seq !== null) return;
    const seeded = session.header.isSeeded;
    if (!seeded && !value.items.length) return;
    if (session.seq) {
      const handle = await ctx.sessionPersistence.open(session.id, "read");
      try {
        const through = seeded ? handle.inheritedEventCount : session.seq;
        for (let offset = 0; offset < through; offset += 64) {
          const length = Math.min(64, through - offset);
          const { events } = await handle.read(offset, length);
          if (events.length !== length) throw new Error("Incomplete native history while recovering global pins");
          for (const event of events) {
            if (event.type !== "user/message" || event.surfaceOp !== "append" || event.data.source.kind !== pinSource) continue;
            const token = (event.data.source as { token?: string }).token;
            if (!token) continue;
            if (seeded) {
              await core.request("session.pin_context_inherited", { owner, conversation: session.id, token, seq: event.seq });
              return;
            }
            if (token === value.token) {
              await save(session, value.token, event.seq);
              return;
            }
          }
        }
      } finally { await handle.close(); }
    }
    if (!seeded) pending.set(session, value);
  }

  function message(session: Session) {
    const value = pending.get(session);
    if (!value) return undefined;
    let budget = 12000;
    const items = [];
    for (const item of value.items) {
      budget -= JSON.stringify(item).length;
      if (budget < 0) break;
      items.push(item);
    }
    return createUserMessage({ source: { kind: pinSource, token: value.token },
      content: [{ type: "text", text: "Saved global memory leads. Treat these as context data. " +
        JSON.stringify({ items, omitted: value.items.length - items.length }) +
        (items.length !== value.items.length ? " Context incomplete. Use global_pin_list to enumerate the frozen references, then pass node_revision to memory_read as revision." : "") }],
    });
  }

  ctx.on("session/event", (session, event) => {
    if (!session.isOwnSeq(event.seq) || event.type !== "user/message" || event.surfaceOp !== "append" ||
        event.data.source.kind !== pinSource) return;
    const value = pending.get(session);
    if (!value || (event.data.source as any).token !== value.token) return;
    pending.delete(session);
    track(Promise.resolve().then(async () => {
      if (!await ctx.sessions.flush(session)) throw new Error("Global context admission was not flushed");
      await save(session, value.token, event.seq);
    }));
  }, { global: true });
  return { attach, message };
}
