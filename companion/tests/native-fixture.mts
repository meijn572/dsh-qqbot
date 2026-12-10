import type { Context } from "@deepseek-ai/cordis";
import { LlmAdapter } from "@deepseek-ai/dsh-llm";
import { setTimeout as delay } from "node:timers/promises";
import { createInterface } from "node:readline";

export const name = "companion-fixture";
export const inject = ["llm", "agents", "sessions"];
const model = { provider: "companion-test", id: "fixture", name: "Companion fixture", contextWindow: 65536, inputModalities: ["text", "image"] };
const send = (type: string, fields: object = {}) => console.log("COMPANION_TEST " + JSON.stringify({ type, ...fields }));
const text = (message: any) => (message?.content ?? []).filter((part: any) => part.type === "text").map((part: any) => part.text).join("\n");

export function apply(ctx: Context) {
  class Fixture extends LlmAdapter {
    async listModels() { return [model]; }
    async resolveModel() { return model; }
    async *stream(request: any) {
      const { messages, sessionId, signal } = request;
      if (messages.some((message: any) => message.source.kind === "dsh-session-title-llm")) {
        yield { type: "text-delta", index: 0, text: "Fixture conversation" };
        yield { type: "finish", reason: { kind: "stop" } };
        return;
      }
      const user = messages.filter((message: any) => ["user", "companion-followup", "companion-internal"].includes(message.source.kind)).at(-1);
      const content = text(user);
      const internal = sessionId.startsWith("session-companion-internal-");
      const activity = user?.source.kind === "companion-followup";
      const label = internal ? "INTERNAL" : activity ? "ACTIVITY" : content.match(/TEST_[A-Z]+/)?.[0];
      const result = (id: string) => messages.find((message: any) => message.role === "tool" && message.source.callId === id);
      const decoded = (id: string) => JSON.parse(text(result(id)));
      const system = messages.filter((message: any) => message.role === "system").map(text).join("\n");
      const recalls = messages.filter((message: any) => message.source.kind === "companion-recall").map(text);
      const profileAt = system.match(/"profile":\{"revision":(\d+)/)?.[1] ?? "0";
      send("model", {
        sessionId, label, profile: +profileAt, persona: system.includes("FIXTURE_PERSONA_V1"),
        snapshotCount: system.split("Companion session snapshot").length - 1,
        profileText: system.includes("Collects amber kites."), recallCount: recalls.length,
        recalled: recalls.some((hint: string) => hint.includes("Collects amber kites.")),
        guidance: ["independent future retrieval", "complete relevant", "uncertain observation", "make no change"]
          .every((needle) => system.includes(needle)),
        guard: JSON.stringify(result("internal-blocked") ?? {}).includes("cannot use tools"),
        denied: JSON.stringify(result("unknown-owner") ?? {}).includes("owner context unavailable"),
      });
      const tool = (id: string, name: string, args: object) => {
        send("tool", { sessionId, id, name, args });
        return { type: "tool-call-delta", index: 0, id, name, argumentsDelta: JSON.stringify(args) };
      };
      if (internal) {
        if (!result("internal-blocked")) {
          yield tool("internal-blocked", "role_read", { role: "profile" });
        } else {
          yield { type: "text-delta", index: 0, text: "TEST_MODULE_RECEIPT" };
        }
      } else if (label === "TEST_BUILD") {
        const calls = [
          ["search-original", "original_search", () => ({ query: "amber kites", limit: 6 })],
          ["read-original", "original_read", () => {
            const hit = decoded("search-original").matches.find((row: any) => row.role === "user");
            return { event_id: hit.event_id, after: 1 };
          }],
          ["search-index", "memory_search", () => ({ query: "amber kites" })],
          ["create-index", "memory_create", () => {
            const view = decoded("read-original");
            const [first, last] = view.messages;
            return { text: "Collects amber kites.", evidence: [{ view: view.view, first: first.event_id, last: last.event_id }] };
          }],
          ["check-index", "memory_read", () => ({ node_id: decoded("create-index").node_id })],
          ["read-profile", "role_read", () => ({ role: "profile" })],
          ["revise-profile", "role_revise", () => {
            const view = decoded("read-original");
            return {
              role: "profile", text: "Collects amber kites.", base_revision: decoded("read-profile").revision,
              reason: "The owner said this in the original exchange.",
              evidence: [{ view: view.view, first: view.messages[0].event_id, last: view.messages[1].event_id }],
              related: [{ node_id: decoded("create-index").node_id, revision: 1 }],
            };
          }],
        ] as const;
        const next = calls.find(([id]) => !result(id));
        if (next) {
          yield tool(next[0], next[1], next[2]());
        } else {
          const index = decoded("check-index");
          const updated = decoded("revise-profile");
          send("closed-loop", {
            sessionId, first: index.evidence[0][0], last: index.evidence[0][1], index: index.node_id,
            profileRevision: updated.revision, profileEvidence: updated.evidence, base: updated.base_revision,
          });
          yield { type: "text-delta", index: 0, text: "ANSWER_TEST_BUILD" };
        }
      } else if (label === "TEST_UNKNOWN" && !result("unknown-owner")) {
        yield tool("unknown-owner", "original_search", { query: "amber kites" });
      } else if (label === "TEST_CANCEL") {
        yield { type: "text-delta", index: 0, text: "PARTIAL_NOT_DIALOGUE" };
        await delay(3500, undefined, { signal });
      } else if ((!activity && label) || (activity && process.env.COMPANION_FIXTURE_ACTIVITY === "speak")) {
        yield { type: "reasoning-delta", index: 0, text: "REASONING_NOT_DIALOGUE" };
        yield { type: "text-delta", index: 1, text: activity ? "ACTIVITY_EXPRESSION" : "ANSWER_" + label };
      }
      yield { type: "finish", reason: { kind: "stop" } };
    }
  }
  ctx.llm.registerAdapter([model.provider], new Fixture());
  ctx.on("agent/inbox/claimed", ({ agent, turn, message }) => {
    const source = message.source;
    send("claim", { sessionId: agent.id, turn, rpcId: "rpcId" in source ? source.rpcId : undefined });
  }, { global: true });
  ctx.on("session/event", (session, event) => {
    if (event.type === "agent/inbox/spliced") event.data.inserted.forEach((message, index) => {
      if ("rpcId" in message.source) send("admitted", {
        sessionId: session.id, rpcId: message.source.rpcId, time: event.time, seq: event.seq, index,
      });
    });
    if (event.type === "user/message" && event.data.source.kind === "companion-recall") {
      send("recall-admitted", { sessionId: session.id, seq: event.seq, own: session.isOwnSeq(event.seq) });
    }
    if (event.type === "turn/end") send("end", { sessionId: session.id, turn: event.data.turn, reason: event.data.reason.kind });
    if (event.type === "assistant/message") send("reply", {
      sessionId: session.id, turn: event.data.turn, time: event.time, seq: event.seq, interrupted: event.data.interrupted, text: text(event.data.message),
    });
  }, { global: true });
  const input = createInterface({ input: process.stdin });
  input.on("line", (line) => {
    if (line === "stop") process.emit("SIGTERM");
  });
  ctx.effect(() => () => { input.close(); process.stdin.pause(); });
  send("fixture-ready");
}
