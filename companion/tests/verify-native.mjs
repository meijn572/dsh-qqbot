import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { startHost } from "../scripts/host.mjs";

const root = fileURLToPath(new URL("../", import.meta.url));
const fixture = fileURLToPath(new URL("native-fixture.mts", import.meta.url));
const databaseInspector = fileURLToPath(new URL("inspect_db.py", import.meta.url));
const install = process.env.COMPANION_TEST_DSH ?? "D:/ds_harness";
const python = process.env.COMPANION_TEST_PYTHON ?? "D:/python/python.exe";
const scratch = await mkdtemp(join(root, ".verify-"));

function databaseState(path) {
  return JSON.parse(execFileSync(python, ["-B", databaseInspector, path], { encoding: "utf8", windowsHide: true }));
}

async function until(check, description, timeout = 12000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    const value = await check();
    if (value) return value;
    await delay(40);
  }
  throw new Error("Timed out: " + description);
}

async function withHost(dataDir, activity, mockActivity, work, options = {}) {
  const host = await startHost({
    install, python, dataDir, activity, activityDelay: 0.25, initialPersona: "FIXTURE_PERSONA_V1",
    subject: "fixture", fixture, mockActivity, ...options,
  });
  const processHandle = host.processHandle;
  const entries = [];
  let launchUrl;
  let diagnostics = "";
  let desktopShutdown = false;
  const finished = host.finished;
  processHandle.stdin.on("error", () => {});
  createInterface({ input: processHandle.stdout }).on("line", (line) => {
    const match = /^dsh web: (http:\/\/\S+)/.exec(line);
    if (match && !options.desktop) launchUrl = match[1];
    if (line.startsWith("COMPANION_TEST ")) entries.push(JSON.parse(line.slice(15)));
  });
  processHandle.on("message", (event) => {
    if (event.type === "ready") launchUrl = event.url;
    if (event.type === "shutdown-complete") desktopShutdown = true;
    if (event.type === "fatal") diagnostics += "Desktop Host: " + event.message + "\n";
  });
  createInterface({ input: processHandle.stderr }).on("line", (line) => {
    diagnostics = (diagnostics + line.replace(/https?:\/\/\S+/g, "[url]") + "\n").slice(-12000);
  });
  try {
    await Promise.race([
      until(() => launchUrl && entries.some((entry) => entry.type === "fixture-ready"), "native host readiness", 30000),
      finished.then((exit) => { throw new Error("Host exited early: " + JSON.stringify(exit)); }),
    ]);
    const origin = new URL(launchUrl).origin;
    const authenticated = await fetch(launchUrl, { redirect: "manual", signal: AbortSignal.timeout(4000) });
    const cookie = authenticated.headers.getSetCookie().map((value) => value.split(";")[0]).join("; ");
    assert.ok(cookie, "Native Web launch URL must issue the test cookie");
    async function rpc(method, request) {
      const response = await fetch(origin + "/api/" + method, {
        method: "POST", headers: { "content-type": "application/json", cookie, origin, referer: origin + "/" },
        body: JSON.stringify({ type: "client-request", rpcId: randomUUID(), method, payload: { args: { request } } }),
        signal: AbortSignal.timeout(8000),
      });
      const { result } = await response.json();
      if (!result.ok) {
        throw Object.assign(new Error(method + ": " + JSON.stringify(result.error)), { remote: result.error });
      }
      return result.value;
    }
    const observe = (pred, description) => until(() => entries.find(pred), description);
    const create = async () => (await rpc("session/create", { cwd: host.workspace })).sessionId;
    async function submit(sessionId, text, requestId = randomUUID()) {
      const value = await rpc("session/prompt", {
        requestId, sessionId, mode: "queue", content: [{ type: "text", text }],
      });
      assert.equal(value.accepted, true);
      return requestId;
    }
    async function settle(sessionId, requestId) {
      const claimed = await observe((entry) => entry.type === "claim" && entry.rpcId === requestId, "claimed prompt");
      return observe((entry) => entry.type === "end" && entry.sessionId === sessionId && entry.turn === claimed.turn, "matching turn end");
    }
    async function talk(sessionId, text) {
      const requestId = await submit(sessionId, text);
      const end = await settle(sessionId, requestId);
      assert.equal(end.reason, "completed");
      return end;
    }
    await assert.rejects(startHost({ dataDir }), /already has a Companion host lock/);
    await work({ entries, observe, create, submit, settle, talk, rpc, database: host.database });
  } catch (error) {
    if (diagnostics) console.error(diagnostics);
    throw error;
  } finally {
    if (options.desktop && processHandle.connected) processHandle.send({ type: "shutdown" });
    else processHandle.stdin.end("stop\n");
    const exit = await Promise.race([finished, delay(5000, null, { ref: false })]);
    if (!exit) {
      processHandle.kill();
      await finished;
      throw new Error("Companion DSH host did not shut down cooperatively");
    }
    assert.equal(exit.code, 0, JSON.stringify(exit));
    if (options.desktop) assert.equal(desktopShutdown, true, "Desktop Host shutdown acknowledgement");
  }
  return databaseState(host.database);
}

const report = [];
try {
  const persistent = join(scratch, "persistent");
  let ordinary;
  let interrupted;
  let firstSession;
  let recallSession;
  let childSession;
  const first = await withHost(persistent, false, "silence", async (native) => {
    const a = await native.create();
    firstSession = a;
    const request = await native.submit(a, "TEST_FIRST I collect amber kites.");
    assert.equal((await native.settle(a, request)).reason, "completed");
    const admitted = await native.observe((e) => e.type === "admitted" && e.rpcId === request, "ordinary admission");
    const reply = await native.observe((e) => e.type === "reply" && e.text === "ANSWER_TEST_FIRST", "ordinary output");
    ordinary = [
      [a + ":user:" + request, admitted.time, admitted.seq, admitted.index],
      [a + ":assistant:" + reply.seq, reply.time, reply.seq, 0],
    ];
    const model = native.entries.find((e) => e.type === "model" && e.label === "TEST_FIRST");
    assert.equal(model.guidance, true);
    assert.equal(model.profile, 1);
    assert.equal(model.snapshotCount, 1);
    assert.equal(model.recallCount, 0);
    await native.talk(a, "TEST_BUILD Organize what I collect.");
    const closed = await native.observe((e) => e.type === "closed-loop", "role revision and evidence receipts");
    assert.equal(closed.profileRevision, 2);
    assert.equal(closed.base, 1);
    assert.equal(closed.first, ordinary[0][0]);
    assert.equal(closed.last, ordinary[1][0]);
    assert.deepEqual(closed.profileEvidence, [[ordinary[0][0], ordinary[1][0]]]);
    const calls = native.entries.filter((e) => e.type === "tool").map((e) => e.name);
    assert.deepEqual(calls, ["original_search", "original_read", "memory_search", "memory_create",
      "memory_read", "role_read", "role_revise"]);
    assert.ok(native.entries.filter((e) => e.type === "model" && e.label === "TEST_BUILD")
      .every((e) => e.profile === 1 && e.snapshotCount === 1 && !e.profileText));
    await native.talk(a, "TEST_OLD Continue this session.");
    assert.equal(native.entries.find((e) => e.type === "model" && e.label === "TEST_OLD").profile, 1);
    const b = await native.create();
    recallSession = b;
    await native.talk(b, "TEST_NEXT amber kites");
    const next = native.entries.find((e) => e.type === "model" && e.label === "TEST_NEXT");
    assert.equal(next.profile, 2);
    assert.equal(next.profileText, true);
    assert.equal(next.guidance, true);
    assert.equal(next.snapshotCount, 1);
    assert.equal(next.recalled, true);
    assert.equal(next.recallCount, 1);
    await native.talk(b, "TEST_REPEAT amber kites");
    assert.equal(native.entries.find((e) => e.type === "model" && e.label === "TEST_REPEAT").recallCount, 1);

    const cancel = await native.submit(b, "TEST_CANCEL a real owner input");
    interrupted = b + ":user:" + cancel;
    await native.observe((e) => e.type === "model" && e.label === "TEST_CANCEL", "cancel fixture");
    await native.rpc("session/cancel", { sessionId: b });
    assert.equal((await native.settle(b, cancel)).reason, "aborted");
    const inheritedReply = await native.observe((e) => e.sessionId === b && e.text === "ANSWER_TEST_NEXT", "fork boundary");
    const fork = await native.rpc("session/fork", { sessionId: b, atSeq: inheritedReply.seq });
    childSession = fork.sessionId;
    await native.talk(childSession, "TEST_FORK amber kites");
    await native.observe((e) => e.type === "recall-admitted" && e.sessionId === childSession && e.own,
      "fork child own recall");
    const graphId = await native.create();
    await native.talk(graphId, "TEST_DAG Walk a small graph and check conflicts.");
    const dag = await native.observe((entry) => entry.type === "dag-verified", "DAG navigation receipts");
    const [root, middle, bottom] = dag.nodes;
    assert.deepEqual(dag.page.matches.map((row) => row.id), [middle]);
    assert.ok(dag.page.next_cursor);
    assert.deepEqual(dag.next.matches.map((row) => row.id), [bottom]);
    assert.equal(dag.next.exhausted, true);
    assert.deepEqual(dag.up.matches.map((row) => row.id), [middle, root]);
    assert.deepEqual(dag.middle.parents, [root]);
    assert.deepEqual(dag.middle.children, [bottom]);
    assert.match(dag.stale, /graph changed/);
    assert.match(dag.cycle, /cycle/);
    assert.match(dag.protected, /protected role/);
    assert.match(dag.binding, /active binding already exists/);
    assert.equal(dag.pins.bindings.length, 1);
    await native.talk(graphId, "TEST_MAINTAIN Merge, split and retire a branch.");
    const change = await native.observe((entry) => entry.type === "structure-verified", "structural transaction receipts");
    assert.equal(change.merge.target, bottom);
    assert.equal(change.merge.target_revision, 2);
    assert.equal(change.split.source, bottom);
    assert.equal(change.split.bindings[0].scope, "global");
    assert.equal(change.tombstone.deleted, true);
    assert.equal(change.tombstone.node_id, change.split.parts.side);
    assert.equal(native.entries.some((entry) => entry.pinInSystem), false);
    assert.equal(native.entries.some((entry) => entry.label === "INTERNAL" || entry.label === "ACTIVITY"), false);
  });
  for (const [id, time, seq, index] of ordinary) {
    const row = first.dialogue.find((e) => e.event_id === id);
    assert.deepEqual([row.occurred_at_ms, row.source_seq, row.source_index], [time, seq, index]);
  }
  assert.ok(first.dialogue.some((e) => e.event_id === interrupted));
  assert.ok(first.dialogue.every((e) => !/PARTIAL_NOT_DIALOGUE|REASONING_NOT_DIALOGUE|Relevant saved index leads/.test(e.text)));
  assert.equal(first.evidence.length, 4);
  assert.equal(first.session_recall.filter((row) => row.conversation === recallSession).length, 1);
  assert.equal(first.session_recall.filter((row) => row.conversation === childSession).length, 1);
  assert.deepEqual(first.dialogue.filter((row) => row.conversation === childSession).map((row) => row.text),
    ["TEST_FORK amber kites", "ANSWER_TEST_FORK"]);
  report.push({ case: "Web Host: original source, typed tools, frozen evidence, role revision, fixed snapshots and cancel",
    tools: 7, evidence: first.evidence.length, originalSources: ordinary.length });

  const unindexed = first.dialogue.find((row) => row.text === "TEST_OLD Continue this session.");
  const lostReply = first.dialogue.find((row) => row.text === "ANSWER_TEST_OLD");
  assert.ok(unindexed && lostReply);
  const rewind = ordinary[0][2];
  assert.ok(first.session_projection.find((row) => row.conversation === firstSession).next_seq - rewind > 64);
  // Simulate a legacy fixture that missed capture while keeping the real Host log intact.
  // Restore the append-only guard before reopening Core.
  execFileSync(python, ["-B", "-c", [
    "import sqlite3,sys",
    "db=sqlite3.connect(sys.argv[1])",
    "db.execute('BEGIN IMMEDIATE')",
    "guard=db.execute(\"SELECT sql FROM sqlite_schema WHERE name='dialogue_no_delete'\").fetchone()[0]",
    "db.execute('DROP TRIGGER dialogue_no_delete')",
    "db.execute('DELETE FROM dialogue WHERE event_id=?', (sys.argv[2],))",
    "db.execute('DELETE FROM dialogue WHERE event_id=?', (sys.argv[3],))",
    "db.execute(guard)",
    "db.execute('DELETE FROM capture_checkpoint WHERE conversation=?', (sys.argv[4],))",
    "db.execute('UPDATE session_projection SET next_seq=?, turn=NULL WHERE conversation=?', (sys.argv[5],sys.argv[4]))",
    "db.commit()",
    "db.close()",
  ].join(";"), join(persistent, "companion.sqlite3"), unindexed.event_id, lostReply.event_id, firstSession, String(rewind)]);
  const restarted = await withHost(persistent, false, "silence", async (native) => {
    await native.talk(firstSession, "TEST_RESUME a persisted conversation");
    const resume = native.entries.find((e) => e.type === "model" && e.label === "TEST_RESUME");
    assert.equal(resume.profile, 1);
    assert.equal(resume.snapshotCount, 1);
    await native.talk(recallSession, "TEST_REVISIT amber kites");
    assert.equal(native.entries.find((e) => e.type === "model" && e.label === "TEST_REVISIT").recallCount, 1);
    const fresh = await native.create();
    await native.talk(fresh, "TEST_RESTART amber kites");
    const next = native.entries.find((e) => e.type === "model" && e.label === "TEST_RESTART");
    assert.equal(next.profile, 2);
    assert.equal(next.recalled, true);
    assert.equal(next.pinInSystem, false);
  });
  assert.equal(restarted.dialogue.filter((row) => row.event_id === ordinary[0][0]).length, 1);
  for (const missing of [unindexed, lostReply]) {
    const recovered = restarted.dialogue.find((row) => row.event_id === missing.event_id);
    assert.deepEqual([recovered.text, recovered.occurred_at_ms, recovered.source_seq, recovered.source_index],
      [missing.text, missing.occurred_at_ms, missing.source_seq, missing.source_index]);
  }
  report.push({ case: "Native fork: excluded inherited originals and built child-local recall state" });
  report.push({ case: "Web Host Phase 2: bounded navigation, explicit conflicts and native graph transactions without binding injection" });
  report.push({ case: "Web Host restart: recovered missing Core records across pages; restored recall and role projections" });

  const untrusted = await withHost(join(scratch, "untrusted"), false, "silence", async (native) => {
    const id = await native.create();
    await native.talk(id, "TEST_UNKNOWN ask for raw memory");
    const denied = await native.observe((e) => e.type === "model" && e.denied, "untrusted tool denied");
    assert.equal(denied.snapshotCount, 0);
  }, { trustedOwnerProfile: false });
  assert.equal(untrusted.dialogue.length, 0);
  assert.equal(untrusted.session_snapshot.length, 0);
  report.push({ case: "Untrusted profile: no snapshot, no capture and memory tool denied" });

  const desktopDir = join(scratch, "desktop");
  const desktop = await withHost(desktopDir, true, "speak", async (native) => {
    const id = await native.create();
    await native.talk(id, "TEST_FIRST I collect amber kites.");
    await native.observe((e) => e.type === "model" && e.label === "INTERNAL" && e.guard, "internal tool guard");
    const receipt = await until(
      () => readFile(join(desktopDir, "extra-module.json"), "utf8").then(JSON.parse).catch(() => null),
      "extra module receives its isolated internal result",
    );
    assert.equal(receipt.status, "completed");
    assert.equal(receipt.text, "TEST_MODULE_RECEIPT");
    const activity = await native.observe((e) => e.type === "reply" && e.text === "ACTIVITY_EXPRESSION", "public followup");
    await native.observe((e) => e.type === "end" && e.sessionId === id && e.turn === activity.turn, "public followup completion");
    const image = "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAK0lEQVR4nO3NsQ0AAAjDsP5/BZ+WJ2CzlDlOJ6/93gEAAAAAAAAAAEDvgAUWKnxbz7z9/gAAAABJRU5ErkJggg==";
    const requestId = randomUUID();
    const given = await native.rpc("session/prompt", {
      requestId, sessionId: id, mode: "queue",
      content: [{ type: "image", mediaType: "image/png", name: "fixture.png", data: image }],
    });
    assert.equal(given.accepted, true);
    assert.equal((await native.settle(id, requestId)).reason, "completed");
  }, { desktop: true, coreEntry: fileURLToPath(new URL("extra_core.py", import.meta.url)) });
  assert.ok(desktop.dialogue.some((e) => e.text === "" && JSON.parse(e.attachments)[0]?.kind === "image"));
  assert.deepEqual(desktop.internal_receipt.map(({ status, text }) => ({ status, text })),
    [{ status: "completed", text: "TEST_MODULE_RECEIPT" }]);
  assert.ok(desktop.dialogue.every((e) => !e.conversation.startsWith("session-companion-internal-")
    && !/MODULE_RECEIPT|ACTIVITY_EXPRESSION|optional moment/.test(e.text)));
  report.push({ case: "Desktop Host IPC: attachments, guarded internal receipt, synthetic followup excluded" });
  for (const db of [first, restarted, untrusted, desktop]) {
    assert.deepEqual(db.review_cursor, [{ singleton: 1, through_row: 0 }]);
    assert.deepEqual(db.review_batch, []);
    assert.deepEqual(db.review_attempt, []);
    assert.deepEqual(db.exploration_entry, []);
    assert.deepEqual(db.exploration_run, []);
  }
  console.log(JSON.stringify({ phase: 4, report }, null, 2));
} finally {
  await rm(scratch, { recursive: true, force: true, maxRetries: 3 });
}
