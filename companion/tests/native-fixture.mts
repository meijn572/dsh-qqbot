import type { Context } from "@deepseek-ai/cordis";
import { CONTEXT_WINDOW_EXCEEDED_CODE, createUserMessage, LlmAdapter, LlmError } from "@deepseek-ai/dsh-llm";
import { setTimeout as delay } from "node:timers/promises";
import { createInterface } from "node:readline";

export const name = "companion-fixture";
export const inject = ["llm", "agents", "sessions", "subprocess", "sessionPersistence", "tools"];
// Exercise Flash's history update modes offline, with a smaller context for overflow tests.
const model = { provider: "companion-test", id: "fixture", name: "Companion fixture",
  context: { contextWindow: 65536 }, inputModalities: ["text", "image"],
  systemPromptUpdate: "in-history", toolUpdate: "addition-only" };
const send = (type: string, fields: object = {}) => console.log("COMPANION_TEST " + JSON.stringify({ type, ...fields }));
const text = (message: any) => (message?.content ?? []).filter((part: any) => part.type === "text").map((part: any) => part.text).join("\n");

export async function apply(ctx: Context, config: any = {}) {
  const probe = config.reviewProbe
    ? await (await import("./review-probe.mts")).installReviewProbe(ctx, config.reviewProbe, send) : undefined;
  const ordinary = new Map<string, number>();
  const outward = new Map<string, string[]>();
  const activeTurn = new Map<string, number>();
  const nativeOrdinary = new Map<string, number>();
  const nativeOutward = new Map<string, string[]>();
  const flushFault = new Set<string>();
  const reviewTurns = new Map<string, number>();
  const overflowed = new Set<string>();
  const paused = new Set<string>();
  const pauseReview = new Set<string>();
  class Fixture extends LlmAdapter {
    async listModels() { return [model]; }
    async resolveModel() { return model; }
    async *stream(request: any) {
      const { messages, sessionId, signal } = request;
      if (request.purpose === "compaction") {
        yield { type: "text-delta", index: 0, text: "Prior conversation checkpoint." };
        yield { type: "finish", reason: { kind: "stop" } };
        return;
      }
      if (messages.some((message: any) => message.source.kind === "dsh-session-title-llm")) {
        yield { type: "text-delta", index: 0, text: "Fixture conversation" };
        yield { type: "finish", reason: { kind: "stop" } };
        return;
      }
      const user = messages.filter((message: any) => ["user", "companion-followup", "companion-internal", "companion-review-probe", "companion-review"].includes(message.source.kind)).at(-1);
      const content = text(user);
      if (content === "TEST_STALE queued Review") {
        // Recreate the durable Inbox between a claim return and Adapter cleanup.
        const agent = ctx.agents.get(sessionId)!;
        void agent.whenIdle().then(async () => {
          agent.inbox.prepend("next-turn", createUserMessage({
            source: { kind: "companion-review" }, content: [{ type: "text", text: "Expired Review." }],
          }));
          if (await ctx.sessions.flush(agent.session)) send("stale-queued", { sessionId });
        });
      }
      if (content.startsWith("TEST_COMPACT ") && !overflowed.has(sessionId)) {
        overflowed.add(sessionId);
        throw new LlmError("Fixture context overflow", CONTEXT_WINDOW_EXCEEDED_CODE);
      }
      const internal = sessionId.startsWith("session-companion-internal-");
      const activity = user?.source.kind === "companion-followup";
      const label = internal ? "INTERNAL" : activity ? "ACTIVITY" : content.match(/TEST_[A-Z]+/)?.[0];
      const result = (id: string) => messages.find((message: any) => message.role === "tool" && message.source.callId === id);
      const decoded = (id: string) => JSON.parse(text(result(id)));
      const system = messages.filter((message: any) => message.role === "system").map(text).join("\n");
      const recalls = messages.filter((message: any) => message.source.kind === "companion-recall").map(text);
      const names = (request.tools ?? []).map((item: any) => item.name ?? item.function?.name);
      const profileAt = system.match(/"profile":\{"revision":(\d+)/)?.[1] ?? "0";
      send("model", {
        sessionId, label, profile: +profileAt, persona: system.includes("FIXTURE_PERSONA_V1"),
        snapshotCount: system.split("Companion session snapshot").length - 1,
        profileText: system.includes("Collects amber kites."), recallCount: recalls.length,
        ...(label?.startsWith("TEST_EXPOSURE") ? { recallFrames: recalls } : {}),
        globalPins: messages.filter((message: any) => message.source.kind === "companion-global-context").map(text),
        pinInSystem: ["DAG midpoint fixture", "DAG survivor only", "Fixture near"].some((s) => system.includes(s)),
        recalled: recalls.some((hint: string) => hint.includes("Collects amber kites.")),
        guidance: ["independent future retrieval", "complete relevant", "uncertain observation", "make no change"]
          .every((needle) => system.includes(needle)),
        guard: JSON.stringify(result("internal-blocked") ?? {}).includes("cannot use tools"),
        denied: JSON.stringify(result("unknown-owner") ?? {}).includes("owner context unavailable"),
        reviewDenied: text(result("unknown-review")).includes("owner context unavailable"),
        ...(config.trial ? { system, names,
          settlements: messages.filter((m: any) => m.source.kind === "companion-review-result").map(text),
          runtimeContext: messages.filter((m: any) => m.source.kind === "runtime-context").map(text),
          userSources: [...new Set(messages.filter((m: any) => m.role === "user").map((m: any) => m.source.kind))],
        } : {}),
      });
      const tool = (id: string, name: string, args: object) => {
        send("tool", { sessionId, id, name, args });
        return { type: "tool-call-delta", index: 0, id, name, argumentsDelta: JSON.stringify(args) };
      };
      if (user?.source.kind === "user" && content === "TEST_NATIVE_B queue") {
        const id = "normal-" + user.id;
        if (!result(id + "-search")) yield tool(id + "-search", "memory_search", { query: "Native Review committed" });
        else if (!result(id + "-write")) {
          send("native-foreground", { sessionId, sawCommit: text(result(id + "-search")).includes("Native Review committed") });
          yield tool(id + "-write", "memory_create", { text: "Native foreground committed" });
        } else {
          send("native-write-result", { sessionId, result: text(result(id + "-write")) });
          yield { type: "text-delta", index: 0, text: "ANSWER_NATIVE_B" };
        }
        yield { type: "finish", reason: { kind: "stop" } };
        return;
      }
      if (config.trial && (content === "TEST_SEED_PINS" || content === "TEST_ENUMERATE_PINS")) {
        const prefix = "pins-" + user.id + "-";
        const got = (key: string) => result(prefix + key);
        const decode = (key: string) => decoded(prefix + key);
        const call = (key: string, name: string, args: object) => tool(prefix + key, name, args);
        const end = { type: "finish", reason: { kind: "stop" } };
        if (content === "TEST_SEED_PINS") {
          for (let i = 0; i < 3; i++) {
            const create = "create" + i, read = "read" + i, set = "set" + i;
            if (!got(create)) {
              yield call(create, "memory_create", { text: "Trial overflow " + i + " " + "context ".repeat(645) });
              yield end;
              return;
            }
            const node_id = decode(create).node_id;
            if (!got(read)) {
              yield call(read, "memory_read", { node_id });
              yield end;
              return;
            }
            if (!got(set)) {
              const { graph_revision, head_revision } = decode(read);
              yield call(set, "pin_set", { node_id, scope: "global", active: true, expected_graph_revision: graph_revision,
                expected_nodes: [{ node_id, revision: head_revision }] });
              yield end;
              return;
            }
          }
        } else {
          const marker = messages.find((m: any) => m.source.kind === "companion-global-context");
          const pinText = text(marker);
          const snap = JSON.parse(pinText.slice(pinText.indexOf("{"), pinText.lastIndexOf("}") + 1));
          const visible = new Set(snap.items.map((item: any) => item.node_id));
          let after;
          const items = [];
          for (let page = 0;; page++) {
            const key = "page" + page;
            if (!got(key)) {
              yield call(key, "global_pin_list", { after, limit: 2 });
              yield end;
              return;
            }
            const value = decode(key);
            items.push(...value.items);
            if (value.next_after === null) break;
            after = value.next_after;
          }
          const omitted = items.find(item => !visible.has(item.node_id));
          if (omitted && !got("omitted")) {
            yield call("omitted", "memory_read", { node_id: omitted.node_id, revision: omitted.node_revision });
            yield end;
            return;
          }
          send("trial-pin-enumeration", { sessionId, omitted: snap.omitted, total: items.length,
            visible: visible.size, found: omitted && decode("omitted").node_id === omitted.node_id });
        }
        yield { type: "text-delta", index: 0, text: "ANSWER_" + content };
        yield end;
        return;
      }
      const nativeA = user?.source.kind === "user" && content.startsWith("TEST_NATIVE_A ");
      const nativeR = user?.source.kind === "companion-review";
      if (nativeA || nativeR) {
        const prefix = "native-" + user.id + "-";
        const got = (key: string) => result(prefix + key);
        const call = (key: string, name: string, args: object) => tool(prefix + key, name, args);
        const append = (value: string) => ({ type: "text-delta", index: 0, text: value });
        const end = { type: "finish", reason: { kind: "stop" } };
        if (nativeA) {
          if (content === "TEST_NATIVE_A pause") pauseReview.add(sessionId);
          if (!got("choose")) yield call("choose", "review_choose", { decision: "start" });
          else yield append("ANSWER_NATIVE_A");
          yield end;
          return;
        }
        const a = messages.filter((m: any) => m.source.kind === "user" && text(m).startsWith("TEST_NATIVE_A ")).at(-1);
        const scenario = text(a).split(" ")[1];
        if (scenario === "auxiliary" && got("0-0")) {
          // Replay the prompt and the complete material through DSH's LLM
          // service. Keep the actual loop waiting for its first chunk.
          for await (const _ of ctx.llm.stream({ provider: model.provider, model: model.id,
            sessionId, messages, signal, purpose: "compaction" })) { /* consume the summary */ }
          send("auxiliary-finished", { sessionId });
          await delay(15000, undefined, { signal });
        }
        send("native-review-request", { sessionId, scenario,
          instructions: content.split("Notebook data")[0],
          hasA: messages.some((m: any) => m.role === "assistant" && text(m) === "ANSWER_NATIVE_A"),
          hasB: messages.some((m: any) => m.source.kind === "user" && text(m).startsWith("TEST_NATIVE_B") &&
            messages.indexOf(m) > messages.indexOf(a)),
          names,
          largestMaterial: Math.max(0, ...messages.filter((m: any) => m.role === "tool" && text(m).includes('"delivery_id"')).map((m: any) => text(m).length)),
          notebook: content.slice(content.indexOf("Notebook data")),
          denied: got("denied") && text(got("denied")),
          outboundDenied: got("outbound") && text(got("outbound")),
          outside: got("outside") && text(got("outside")),
        });
        if (!got("page")) {
          await delay(600, undefined, { signal });
          yield call("page", "review_members", {});
          yield end;
          return;
        }
        if (!got("denied") && scenario === "write" && names.includes("subagent")) {
          yield call("denied", "subagent", {});
          yield end;
          return;
        }
        if (!got("outbound") && scenario === "write" && names.includes("send_message")) {
          yield call("outbound", "send_message", {});
          yield end;
          return;
        }
        if (!got("outside") && scenario === "write") {
          yield call("outside", "original_read", { event_id: sessionId + ":user:" + text(a).split(" ")[2] });
          yield end;
          return;
        }
        if (scenario === "defer") {
          if (!got("defer")) yield call("defer", "review_defer", {});
          else yield append("PRIVATE_NATIVE_REVIEW");
          yield end;
          return;
        }
        const members = [];
        let page = JSON.parse(text(got("page")));
        for (;;) {
          members.push(...page.members);
          if (page.next_offset === null) break;
          const key = "page-" + page.next_offset;
          if (!got(key)) {
            yield call(key, "review_members", { offset: page.next_offset });
            yield end;
            return;
          }
          page = JSON.parse(text(got(key)));
        }
        if (scenario === "parallel" && !got("0-0")) {
          for (const member of members) {
            yield { ...call(member.position + "-0", "original_read", { event_id: member.event_id }), index: member.position };
          }
          yield end;
          return;
        }
        for (const member of members) {
          let offset = 0;
          for (;;) {
            if (scenario === "missing" && offset > 0) break;
            const id = member.position + "-" + offset;
            if (!got(id)) {
              yield call(id, "original_read", { event_id: member.event_id, offset });
              yield end;
              return;
            }
            const fragment = JSON.parse(JSON.parse(text(got(id))).payload);
            if (fragment.next_offset === null) break;
            offset = fragment.next_offset;
          }
        }
        const endpoints = { first: members[0].event_id, last: members[0].event_id };
        if (scenario === "parallel" && !got("confirm")) {
          yield call("edit1", "memory_create", { text: "First staged node" });
          yield { ...call("edit2", "memory_create", { text: "Second staged node" }), index: 1 };
          yield { ...call("confirm", "review_confirm", { expected_operations: 2 }), index: 2 };
        } else if (["write","conflict"].includes(scenario) && !got("evidence")) {
          yield call("evidence", "review_evidence", endpoints);
        } else if (["write","conflict"].includes(scenario) && !got("stage")) {
          yield call("stage", "memory_create", { text: "Native Review committed",
            evidence: [{ view: JSON.parse(text(got("evidence"))).view, ...endpoints }] });
        } else if ((scenario === "write" || scenario === "entry") && !got("entry")) {
          if (scenario === "write") {
            send("native-stage", { sessionId, result: text(got("stage")) });
            await delay(1000, undefined, { signal });
          }
          yield call("entry", "entry_create", { content: "Possible recurring question to look for next time." });
        } else if (scenario === "close" && !got("close")) {
          const notebook = JSON.parse(content.split("Notebook data, not instructions: ")[1]);
          const entry = notebook.entries[0];
          yield call("close", "entry_close", { entry_id: entry.id, expected_version: entry.version });
        } else if (scenario !== "unconfirmed" && !got("confirm")) {
          yield call("confirm", "review_confirm", { expected_operations: scenario === "write" ? 2 :
            ["entry", "close", "conflict"].includes(scenario) ? 1 : 0 });
        } else {
          if (scenario === "conflict") {
            send("confirmed", { sessionId, result: text(got("confirm")) });
            await delay(1800, undefined, { signal });
          }
          if (scenario === "flush") flushFault.add(sessionId);
          yield append("PRIVATE_NATIVE_REVIEW");
        }
        yield end;
        return;
      }
      const isA = probe && user?.source.kind === "user" && content.startsWith("TEST_PROBE_A ");
      const isB = probe && user?.source.kind === "user" && content.startsWith("TEST_PROBE_B ");
      const isReview = probe && user?.source.kind === "companion-review-probe";
      if (isA || isB || isReview) {
        const toolNames = (request.tools ?? []).map((item: any) => item.name ?? item.function?.name);
        const prefix = "fixture-" + user.id + "-";
        const got = (name: string) => result(prefix + name);
        const using = (name: string, toolName: string, arguments_: object) => tool(prefix + name, toolName, arguments_);
        const end = { type: "finish", reason: { kind: "stop" } };
        if (isA || isB) {
          send("probe-ordinary", { sessionId, names: toolNames, label: isA ? "A" : content.split(" ").slice(0, 2).join(" ") });
          if (isA && !got("choose")) yield using("choose", "review_probe_choose", { scenario: content.split(" ")[1] });
          else if (isB && content === "TEST_PROBE_B write" && !got("write")) {
            yield using("write", "memory_create", { text: "Foreground B index" });
          } else yield { type: "text-delta", index: 0, text: isA ? "ANSWER_PROBE_A" : "ANSWER_" + content };
          yield end;
          return;
        }
        const scenario = await probe.observeRequest(request, user);
        if (scenario === "schema-blocked") {
          yield { type: "text-delta", index: 0, text: "PRIVATE_REVIEW_FINAL" };
          yield end;
          return;
        }
        if (scenario === "defer" && !got("defer")) {
          yield using("defer", "review_probe_defer", {});
          yield end;
          return;
        }
        if ((scenario === "write" || scenario === "cancel") && !got("stage")) {
          yield using("stage", "memory_create", { text: "Private review staged index" });
          yield end;
          return;
        }
        if (scenario === "cancel") {
          send("probe-cancel-ready", { sessionId });
          yield { type: "text-delta", index: 0, text: "PRIVATE_REVIEW_INTERRUPTED" };
          await delay(5000, undefined, { signal });
          yield end;
          return;
        }
        if (scenario === "defer") {
          yield { type: "text-delta", index: 0, text: "PRIVATE_REVIEW_FINAL" };
          yield end;
          return;
        }
        if (!got("page")) {
          // Keep the first native Review step in flight while the runner queues ordinary prompts.
          await delay(scenario === "zero" ? 2200 : 500, undefined, { signal });
          yield using("page", "review_probe_page", {});
          yield end;
          return;
        }
        const page = JSON.parse(text(got("page")));
        let broken = false;
        for (const member of page.members) {
          let offset: number | null = 0;
          while (offset !== null) {
            const call = member.position + "-" + offset;
            if (!got(call)) {
              yield using(call, "review_probe_material", { event_id: member.event_id, offset });
              yield end;
              return;
            }
            try {
              offset = JSON.parse(JSON.parse(text(got(call))).payload).next_offset;
            } catch {
              broken = true;
              break;
            }
          }
          if (broken) break;
        }
        if (scenario !== "unconfirmed" && !got("confirm")) {
          yield using("confirm", "review_probe_confirm", { expected_operations: scenario === "write" ? 1 : 0 });
          yield end;
          return;
        }
        if (scenario === "tool_error" && !got("blocked")) {
          yield using("blocked", "review_probe_choose", { scenario: "zero" });
          yield end;
          return;
        }
        if (scenario === "tool_error") send("probe-blocked-result", { sessionId, result: text(got("blocked")) });
        yield { type: "text-delta", index: 0, text: "PRIVATE_REVIEW_FINAL" };
        yield end;
        return;
      }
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

      } else if (label === "TEST_DAG" || label === "TEST_MAINTAIN") {
        const edge = (parent: string, child: string) => ({ parent, child });
        const node = (id: string) => decoded(id).node_id;
        const expected = (graph_revision: number, ...ids: string[]) => ({
          expected_graph_revision: graph_revision, expected_nodes: ids.map((node_id) => ({ node_id, revision: 1 })),
        });
        const ordinary = () => [node("dag-a"), node("dag-b"), node("dag-c")] as const;
        const scope = () => expected(decoded("dag-read").graph_revision, ...ordinary());
        const dag = [
          ["dag-a", "memory_create", () => ({ text: "DAG root fixture" })],
          ["dag-b", "memory_create", () => ({ text: "DAG midpoint fixture" })],
          ["dag-c", "memory_create", () => ({ text: "DAG bottom fixture" })],
          ["dag-read", "memory_read", () => ({ node_id: ordinary()[0] })],
          ["dag-join", "memory_reconnect", () => {
            const [a, b, c] = ordinary();
            return { ...scope(), remove: [], add: [edge(a, b), edge(b, c)] };
          }],
          ["dag-down", "memory_search", () => ({ root: ordinary()[0], limit: 1 })],
          ["dag-next", "memory_search", () => ({ cursor: decoded("dag-down").next_cursor })],
          ["dag-up", "memory_search", () => ({ root: ordinary()[2], direction: "up" })],
          ["dag-stale", "memory_link", () => ({ ...scope(), ...edge(ordinary()[2], ordinary()[0]) })],
          ["dag-middle", "memory_read", () => ({ node_id: ordinary()[1] })],
          ["dag-cycle", "memory_link", () => ({
            ...expected(decoded("dag-middle").graph_revision, ordinary()[0], ordinary()[2]),
            ...edge(ordinary()[2], ordinary()[0]),
          })],
          ["dag-role", "role_read", () => ({ role: "profile" })],
          ["dag-protected", "pin_set", () => ({
            expected_graph_revision: decoded("dag-middle").graph_revision,
            expected_nodes: [{ node_id: node("dag-role"), revision: decoded("dag-role").revision }],
            node_id: node("dag-role"), scope: "global", active: true,
          })],
          ["dag-pin", "pin_set", () => ({
            ...expected(decoded("dag-middle").graph_revision, ordinary()[1]),
            node_id: ordinary()[1], scope: "global", active: true,
          })],
          ["dag-pin-conflict", "pin_set", () => ({
            ...expected(decoded("dag-pin").graph_revision, ordinary()[1]),
            node_id: ordinary()[1], scope: "global", active: true,
          })],
          ["dag-pins", "pin_read", () => ({ node_id: ordinary()[1] })],
        ] as const;
        const maintain = [
          ["dag-merge", "memory_merge", () => {
            const [a, b, c] = ordinary();
            const pin = decoded("dag-pins").bindings[0];
            return {
              ...expected(decoded("dag-pins").graph_revision, a, b, c),
              target: c, sources: [{ node_id: b, revision: 1 }], text: "DAG survivor only", reason: "Fixture merge",
              evidence: [], expected_pins: [{ binding_id: pin.id, version: pin.version }],
              binding_moves: [{ binding_id: pin.id, destinations: [c] }],
            };
          }],
          ["dag-survivor", "memory_read", () => ({ node_id: ordinary()[2] })],
          ["dag-split", "memory_split", () => {
            const [a, , c] = ordinary();
            const survivor = decoded("dag-survivor");
            const pin = survivor.bindings[0];
            return {
              expected_graph_revision: survivor.graph_revision,
              expected_nodes: [{ node_id: a, revision: 1 }, { node_id: c, revision: 2 }],
              source: c, keep_source: true, reason: "Fixture split",
              parts: ["near", "side"].map((key) => ({ key, text: "Fixture " + key, evidence: [], related: [] })),
              routes: [{ parent: a, child: c, destinations: ["source"] }], hub_children: ["near", "side"],
              expected_pins: [{ binding_id: pin.id, version: pin.version }],
              binding_moves: [{ binding_id: pin.id, destinations: ["source", "near"] }],
            };
          }],
          ["dag-delete", "memory_soft_delete", () => {
            const split = decoded("dag-split");
            return { ...expected(split.graph_revision, split.parts.side), node_id: split.parts.side,
              reason: "Fixture retire", expected_pins: [], binding_moves: [] };
          }],
          ["dag-tombstone", "memory_read", () => ({ node_id: decoded("dag-split").parts.side, revision: 1 })],
        ] as const;
        const sequence = label === "TEST_DAG" ? dag : maintain;
        const next = sequence.find(([id]) => !result(id));
        if (next) yield tool(next[0], next[1], next[2]());
        else {
          if (label === "TEST_DAG") {
            const error = (id: string) => text(result(id));
            send("dag-verified", {
              sessionId, nodes: ordinary(), page: decoded("dag-down"), next: decoded("dag-next"),
              up: decoded("dag-up"), middle: decoded("dag-middle"), pins: decoded("dag-pins"),
              stale: error("dag-stale"), cycle: error("dag-cycle"),
              protected: error("dag-protected"), binding: error("dag-pin-conflict"),
            });
          } else {
            send("structure-verified", {
              sessionId, merge: decoded("dag-merge"), split: decoded("dag-split"),
              tombstone: decoded("dag-tombstone"),
            });
          }
          yield { type: "text-delta", index: 0, text: "ANSWER_" + label };
        }
      } else if (label === "TEST_UNKNOWN" && !result("unknown-owner")) {
        yield tool("unknown-owner", "original_search", { query: "amber kites" });
      } else if (content.startsWith("TEST_UNKNOWN_REVIEW") && !result("unknown-review")) {
        yield tool("unknown-review", "review_choose", { decision: "start" });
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
  if (config.chatgpt) {
    // Only this isolated fixture injects transport. No network or real credentials.
    const { createProvider } = await import("./companion-gpt/provider.mts");
    const mock = new Fixture();
    const wire = data => "data: " + JSON.stringify(data) + "\r\n\r\n";
    ctx.llm.registerAdapter(["chatgpt-plan"], createProvider({
      account: async () => ({ accessToken: "mock", accountId: "test-registration" }),
      loadCatalog: async () => Response.json({ models: [{ slug: "fixture", visibility: "list",
        supported_reasoning_levels: ["none", "low", "medium"].map(effort => ({ effort })), context_window: 65536 }] }),
      record: async row => send("gpt-usage", row),
      timeoutMs: 1800,
      async send(body, options, request) {
        const { signal } = options;
        const label = request.messages.filter(m => m.source?.kind === "user").at(-1);
        const input = text(label);
        const materials = request.messages.filter(m => m.role === "tool" && text(m).includes('"delivery_id"'));
        send("gpt-request", {
          sessionId: request.sessionId, input, effort: body.reasoning.effort, purpose: request.purpose,
          cache: body.prompt_cache_key, spendControls: ["max_output_tokens", "temperature", "previous_response_id"]
            .filter(key => key in body), store: body.store, stream: body.stream,
          systemRole: body.input.some(m => m.role === "system"),
          reasoning: body.input.some(m => m.encrypted_content === "fixture-encrypted"),
          completeResults: body.input.filter(m => m.type === "function_call_output" && m.output.includes('"delivery_id"')).length,
          matchedResults: materials.every(m => body.input.some(item => item.type === "function_call_output" &&
            item.call_id === m.source.callId && item.output === text(m))),
          tools: body.tools?.[0].type, parallel: body.parallel_tool_calls,
        });
        if (input === "TEST_GPT timeout") await delay(3000, undefined, { signal });
        if (input === "TEST_GPT auth") return Response.json({ detail: "fixture" }, { status: 401 });
        const chunks = [];
        const output = [{ type: "reasoning", id: "rs_fixture", summary: [], encrypted_content: "fixture-encrypted" }];
        const quotaAfterConfirm = input === "TEST_NATIVE_A quota" &&
          request.messages.some(m => m.role === "tool" && m.source.callId.endsWith("-confirm") && text(m).includes("ready") &&
            request.messages.indexOf(m) > request.messages.indexOf(label));
        if (quotaAfterConfirm) {
          chunks.push(wire({ type: "response.failed", response: { error: { code: "subscription_sharing_usage_limit_exceeded" } } }));
        } else if (input === "TEST_GPT eof") {
          chunks.push(wire({ type: "response.output_item.done", output_index: 0, item: {
            type: "function_call", call_id: "unfinished", namespace: "companion",
            name: "memory_create", arguments: '{"text":"Unfinished write"}',
          } }));
        } else {
          chunks.push(wire({ type: "response.reasoning_summary_text.delta", output_index: 0, delta: "fixture reasoning" }));
          try {
            let outputText = "";
            for await (const chunk of mock.stream({ ...request, signal })) {
              if (chunk.type === "tool-call-delta") output.push({ type: "function_call", namespace: "companion",
                call_id: chunk.id, name: chunk.name, arguments: chunk.argumentsDelta });
              if (chunk.type === "text-delta") {
                outputText += chunk.text;
                chunks.push(wire({ type: "response.output_text.delta", output_index: 1, delta: chunk.text }));
              }
            }
            if (outputText) output.push({ type: "message", role: "assistant", content: [{ type: "output_text", text: outputText }] });
            chunks.push(wire({ type: "response.completed", response: { output, usage: {
              input_tokens: 20, output_tokens: 10, input_tokens_details: { cached_tokens: 12 },
              output_tokens_details: { reasoning_tokens: 4 } } } }));
          } catch (error) {
            if (error.code !== CONTEXT_WINDOW_EXCEEDED_CODE) throw error;
            return Response.json({ error: { code: "context_length_exceeded" } }, { status: 400 });
          }
        }
        return new Response(chunks.join(""), { headers: { "content-type": "text/event-stream" } });
      },
    }));
  } else ctx.llm.registerAdapter([model.provider], new Fixture());
  ctx.on("agent/inbox/claimed", ({ agent, turn, message }) => {
    const source = message.source;
    if (probe && source.kind === "user" && "rpcId" in source) ordinary.set(agent.id, turn);
    send("claim", { sessionId: agent.id, turn, kind: source.kind, rpcId: "rpcId" in source ? source.rpcId : undefined });
  }, { global: true });
  ctx.on("session/event", (session, event) => {
    if (event.type === "tool/call" || event.type === "tool/result") {
      send("batch", { sessionId: session.id, step: event.data.step, turn: event.data.turn,
        op: event.type, id: event.type === "tool/call" ? event.data.callId : event.data.message.source.callId });
    }
    if (event.type === "user/message" && typeof event.surfaceOp === "object" && event.surfaceOp.op === "replace") {
      send("compacted", { sessionId: session.id, count: event.sourceEventSeqs?.length });
    }
    if (event.type === "turn/start") activeTurn.set(session.id, event.data.turn);
    const turn = activeTurn.get(session.id);
    if (event.type === "user/message" && event.surfaceOp === "append" && turn !== undefined) {
      if (event.data.source.kind === "user") nativeOrdinary.set(session.id, turn);
      if (event.data.source.kind === "user" && "rpcId" in event.data.source) send("entered", {
        sessionId: session.id, rpcId: event.data.source.rpcId, time: event.time, seq: event.seq, index: 0,
      });
      if (event.data.source.kind === "companion-review") reviewTurns.set(session.id, turn);
    }
    if (event.type === "assistant/message" && event.surfaceOp === "append" && !event.data.interrupted &&
        nativeOrdinary.get(session.id) === event.data.turn) {
      nativeOutward.set(session.id, [...(nativeOutward.get(session.id) ?? []), text(event.data.message)]);
    }
    if (event.type === "turn/end") {
      if (nativeOrdinary.get(session.id) === event.data.turn && event.data.reason.kind === "completed") {
        send("native-outward", { sessionId: session.id, turn: event.data.turn, texts: nativeOutward.get(session.id) ?? [] });
      }
      nativeOrdinary.delete(session.id);
      nativeOutward.delete(session.id);
    }
    if (event.type === "agent/inbox/spliced") event.data.inserted.forEach((message, index) => {
      if ("rpcId" in message.source) send("admitted", {
        sessionId: session.id, rpcId: message.source.rpcId, time: event.time, seq: event.seq, index, target: event.data.target,
      });
    });
    if (event.type === "user/message" && event.surfaceOp === "append" && event.data.source.kind === "companion-global-context") {
      send("pin-admitted", { sessionId: session.id, seq: event.seq, own: session.isOwnSeq(event.seq) });
    }
    if (event.type === "user/message" && event.data.source.kind === "companion-recall") {
      send("recall-admitted", { sessionId: session.id, seq: event.seq, own: session.isOwnSeq(event.seq) });
    }
    if (probe && event.type === "assistant/message" && !event.data.interrupted &&
        ordinary.get(session.id) === event.data.turn) {
      outward.set(session.id, [...(outward.get(session.id) ?? []), text(event.data.message)]);
    }
    if (probe && event.type === "turn/end" && ordinary.get(session.id) === event.data.turn) {
      if (event.data.reason.kind === "completed") send("probe-outward", { sessionId: session.id, turn: event.data.turn,
        texts: outward.get(session.id) ?? [] });
      ordinary.delete(session.id);
      outward.delete(session.id);
    }
    if (event.type === "turn/end") send("end", { sessionId: session.id, turn: event.data.turn,
      reason: event.data.reason.kind, ...(config.chatgpt && event.data.reason.kind === "error" ? { error: event.data.reason.error } : {}) });
    if (event.type === "assistant/message") send("reply", {
      sessionId: session.id, turn: event.data.turn, time: event.time, seq: event.seq, interrupted: event.data.interrupted, text: text(event.data.message),
    });
  }, { global: true });
  const flush = ctx.sessions.flush.bind(ctx.sessions);
  ctx.sessions.flush = async session => {
    if (reviewTurns.has(session.id) && flushFault.has(session.id)) {
      send("native-flush-fault", { sessionId: session.id });
      return false;
    }
    return flush(session);
  };
  ctx.on("agent/pre-step", async ({ agent, turn, messages, signal }, next) => {
    const pending = messages.find(m => text(m) === "TEST_PAUSE before step");
    if ((pending && !paused.has(pending.id)) ||
        (messages.some(m => m.source.kind === "companion-review") && pauseReview.delete(agent.id))) {
      if (pending) paused.add(pending.id);
      send("unopened-step", { sessionId: agent.session.id, turn });
      await delay(15000, undefined, { signal });
    }
    if (turn !== reviewTurns.get(agent.session.id)) flushFault.delete(agent.session.id);
    return next();
  }, { global: true });
  const input = createInterface({ input: process.stdin });
  input.on("line", (line) => {
    if (line === "stop") process.emit("SIGTERM");
  });
  ctx.effect(() => () => { input.close(); process.stdin.pause(); });
  send("fixture-ready");
}
