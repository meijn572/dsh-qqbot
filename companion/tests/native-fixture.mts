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
      const user = messages.filter((message: any) => message.source.kind === "user").at(-1);
      const content = text(user);
      const internal = sessionId.startsWith("session-companion-internal-");
      const extraModule = internal && content.startsWith("FIXTURE_EXTRA_MODULE:");
      const activity = content.startsWith("You have an optional moment");
      const label = extraModule ? "EXTRA_MODULE" : internal ? "INTERNAL" : activity ? "ACTIVITY" : content.match(/TEST_[A-Z]+/)?.[0];
      const result = (callId: string) => messages.find((message: any) => message.role === "tool" && message.source.callId === callId);
      const personality = messages.filter((message: any) => message.role === "system").map(text).join("\n");
      const recall = messages.filter((message: any) => message.source.kind === "runtime-context").map(text).at(-1) ?? "";
      send("model", {
        sessionId, label, persona: personality.includes("FIXTURE_PERSONA_V2") ? 2 : personality.includes("FIXTURE_PERSONA_V1") ? 1 : 0,
        recalled: recall.includes("amber kites"), excludedOwnInput: !recall.includes("TEST_NEXT"),
        guard: JSON.stringify(result("internal-blocked") ?? {}).includes("cannot use tools"),
      });
      const tool = (id: string, name: string, args: object) => ({
        type: "tool-call-delta", index: 0, id, name, argumentsDelta: JSON.stringify(args),
      });
      if (extraModule) {
        yield { type: "text-delta", index: 0, text: "TEST_MODULE_RECEIPT" };
      } else if (internal && !result("internal-blocked")) {
        yield tool("internal-blocked", "companion_update_personality", { text: "INTERNAL_BAD_PERSONA" });
      } else if (internal) {
        yield { type: "text-delta", index: 0, text: "Derived recall note: the user collects amber kites." };
      } else if (label === "TEST_PERSONA" && !result("persona-write")) {
        yield tool("persona-write", "companion_update_personality", { text: "FIXTURE_PERSONA_V2" });
      } else if (label === "TEST_NOTE" && !result("note-request")) {
        yield tool("note-request", "companion_make_recall_note", {});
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
