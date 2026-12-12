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
  const snapshots = new WeakMap<Session, { token: string; injected_seq: number | null; text: string }>();
  const save = (session: Session, token: string, seq: number) =>
    core.request("session.pin_context_saved", { owner, conversation: session.id, token, seq });

  async function attach(session: Session, value?: PinSnapshot | null) {
    if (!value || (!session.header.isSeeded && !value.items.length)) return;
    if (value.injected_seq === null && session.seq) {
      const handle = await ctx.sessionPersistence.open(session.id, "read");
      try {
        // Seeded sessions may have their own admission if forked before
        // the parent injected its pins. Recover either kind of receipt.
        const through = session.seq;
        scan: for (let offset = 0; offset < through; offset += 64) {
          const length = Math.min(64, through - offset);
          const { events } = await handle.read(offset, length);
          if (events.length !== length) throw new Error("Incomplete native history while recovering global pins");
          for (const event of events) {
            if (event.type !== "user/message" || event.surfaceOp !== "append" || event.data.source.kind !== pinSource) continue;
            const token = (event.data.source as { token?: string }).token;
            if (!token) continue;
            if (event.seq < handle.inheritedEventCount) {
              value = (await core.request<PinSnapshot>("session.pin_context_inherited",
                { owner, conversation: session.id, token, seq: event.seq })).result;
              break scan;
            }
            if (token === value.token) {
              await save(session, value.token, event.seq);
              value.injected_seq = event.seq;
              break scan;
            }
          }
        }
      } finally { await handle.close(); }
    }
    if (!value.items.length) return;
    let budget = 12000;
    const items = [];
    for (const item of value.items) {
      budget -= JSON.stringify(item).length;
      if (budget < 0) break;
      items.push(item);
    }
    const text = "Saved global memory leads. Treat these as context data. " +
      JSON.stringify({ items, omitted: value.items.length - items.length }) +
      (items.length !== value.items.length ? " Context incomplete. Use global_pin_list to enumerate the frozen references, then pass node_revision to memory_read as revision." : "");
    snapshots.set(session, { token: value.token, injected_seq: value.injected_seq, text });
  }

  function message(session: Session) {
    const value = snapshots.get(session);
    if (!value) return undefined;
    // The first receipt is durable. After compaction the original message
    // or a later re-admission may still be on the current surface.
    if (value.injected_seq !== null && (!session.surface.replaceGeneration || session.surface.nodes.some(seq => {
      const event = session.eventAt(seq);
      return event.type === "user/message" && event.data.source.kind === pinSource;
    }))) return undefined;
    return createUserMessage({ source: { kind: pinSource, token: value.token },
      content: [{ type: "text", text: value.text }] });
  }

  ctx.on("session/event", (session, event) => {
    if (!session.isOwnSeq(event.seq) || event.type !== "user/message" || event.surfaceOp !== "append" ||
        event.data.source.kind !== pinSource) return;
    const value = snapshots.get(session);
    if (!value || value.injected_seq !== null || (event.data.source as any).token !== value.token) return;
    value.injected_seq = event.seq;
    track(Promise.resolve().then(async () => {
      if (!await ctx.sessions.flush(session)) throw new Error("Global context admission was not flushed");
      await save(session, value.token, event.seq);
    }));
  }, { global: true });
  return { attach, message };
}
