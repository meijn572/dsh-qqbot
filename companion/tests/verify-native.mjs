import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { randomBytes, randomUUID } from "node:crypto";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import { startHost } from "../scripts/host.mjs";

const root = fileURLToPath(new URL("../", import.meta.url));
const fixture = fileURLToPath(new URL("native-fixture.mts", import.meta.url));
const databaseInspector = fileURLToPath(new URL("inspect_db.py", import.meta.url));
const install = process.env.COMPANION_TEST_DSH ?? fileURLToPath(new URL("../../../dsh-0.3.0-rc.2/", import.meta.url));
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
  const { baseline, ...hostOptions } = options;
  const start = baseline?.startHost ?? startHost;
  const host = await start({
    install: baseline?.install ?? install, python, dataDir, activity, activityDelay: 0.25, initialPersona: "FIXTURE_PERSONA_V1",
    subject: "fixture", fixture: options.noFixture ? undefined : baseline?.fixture ?? fixture,
    captureOutput: options.noFixture, noOpen: options.noFixture, mockActivity, ...hostOptions,
  });
  const processHandle = host.processHandle;
  const entries = [];
  let launchUrl;
  let diagnostics = "";
  let desktopShutdown = false;
  let desktopCookie;
  const finished = host.finished;
  processHandle.stdin.on("error", () => {});
  createInterface({ input: processHandle.stdout }).on("line", (line) => {
    const match = /^dsh web: (http:\/\/\S+)/.exec(line);
    if (match && !options.desktop) launchUrl = match[1];
    if (line.startsWith("COMPANION_TEST ")) entries.push(JSON.parse(line.slice(15)));
  });
  processHandle.on("message", (event) => {
    // Mirror the Electron parent. Only this test owns the private IPC child.
    if (options.desktop && event.type === "starting" && !desktopCookie) {
      const secret = randomBytes(32).toString("base64url");
      desktopCookie = "dsh-desktop-session=" + secret;
      processHandle.send({ type: "desktop-auth", secret });
    }
    if (event.type === "ready") launchUrl = event.url;
    if (event.type === "shutdown-complete") desktopShutdown = true;
    if (event.type === "fatal") diagnostics += "Desktop Host: " + event.message + "\n";
  });
  createInterface({ input: processHandle.stderr }).on("line", (line) => {
    diagnostics = (diagnostics + line.replace(/https?:\/\/\S+/g, "[url]") + "\n").slice(-12000);
  });
  try {
    await Promise.race([
      until(() => launchUrl && (options.noFixture || entries.some(entry => entry.type === "fixture-ready")), "native host readiness", 30000),
      finished.then((exit) => { throw new Error("Host exited early: " + JSON.stringify(exit)); }),
    ]);
    const { origin, hostname } = new URL(launchUrl);
    assert.equal(hostname, "127.0.0.1");
    if (options.desktop) assert.ok(desktopCookie, "Missing Desktop IPC handshake");
    const authenticated = await fetch(launchUrl, { redirect: "manual", signal: AbortSignal.timeout(4000),
      headers: desktopCookie ? { cookie: desktopCookie } : {} });
    const cookie = desktopCookie ?? authenticated.headers.getSetCookie().map((value) => value.split(";")[0]).join("; ");
    assert.ok(cookie, "Native host authentication unavailable");
    async function call(method, args) {
      const response = await fetch(origin + "/api/" + method, {
        method: "POST", headers: { "content-type": "application/json", cookie, origin, referer: origin + "/" },
        body: JSON.stringify({ type: "client-request", rpcId: randomUUID(), method, payload: { args } }),
        signal: AbortSignal.timeout(8000),
      });
      const { result } = await response.json();
      if (!result.ok) {
        throw Object.assign(new Error(method + ": " + JSON.stringify(result.error)), { remote: result.error });
      }
      return result.value;
    }
    const rpc = (method, request) => call(method, { request });
    const observe = (pred, description) => until(() => entries.find(pred), description);
    const create = async () => {
      const created = await rpc("session/create", { cwd: host.workspace,
        ...(options.reviewProbe && !options.reviewProbeStock ? { agentPreset: "companion-review-probe" } : {}) });
      if (options.trial) assert.equal(created.agentPreset, "companion");
      return created.sessionId;
    };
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
    await assert.rejects(startHost({ dataDir, trial: options.trial,
      chatgpt: options.chatgpt, chatgptFixture: options.chatgptFixture }), /already has a Companion host lock/);
    if (options.trial) {
      assert.equal(host.profileName, "companion");
      assert.equal(new URL(origin).hostname, "127.0.0.1");
      await assert.rejects(startHost({ dataDir }), /Choose an empty directory/);
    }
    await work({ entries, observe, create, submit, settle, talk, rpc, call, origin, cookie, authenticated, database: host.database });
  } catch (error) {
    if (diagnostics) console.error(diagnostics);
    if (options.nativeReview) console.error(entries.filter(e => ["claim", "end", "tool", "native-flush-fault"].includes(e.type)).slice(-20));
    if (options.chatgptFixture) console.error(entries.filter(e => /^(gpt-)/.test(e.type)).slice(-6));
    if (options.reviewProbe) console.error(entries.filter(e => e.type.startsWith("probe-")).slice(-15));
    throw error;
  } finally {
    if (options.noFixture) processHandle.kill();
    else if (options.desktop && processHandle.connected) processHandle.send({ type: "shutdown" });
    else processHandle.stdin.end("stop\n");
    const exit = await Promise.race([finished, delay(5000, null, { ref: false })]);
    if (!exit) {
      processHandle.kill();
      await finished;
      throw new Error("Companion DSH host did not shut down cooperatively");
    }
    if (!options.noFixture) assert.equal(exit.code, 0, JSON.stringify(exit));
    if (options.desktop) assert.equal(desktopShutdown, true, "Desktop Host shutdown acknowledgement");
  }
  return databaseState(host.database);
}

const report = [];
async function baseline() {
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
    const admitted = await native.observe((e) => e.type === "entered" && e.rpcId === request, "ordinary admission");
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
  // The legacy projection cannot prove visibility in the current generation.
  assert.equal(first.session_recall.filter((row) => row.conversation === recallSession).length, 0);
  assert.equal(first.session_recall.filter((row) => row.conversation === childSession).length, 0);
  assert.deepEqual(first.dialogue.filter((row) => row.conversation === childSession).map((row) => row.text),
    ["TEST_FORK amber kites", "ANSWER_TEST_FORK"]);
  report.push({ case: "Web Host: original source, typed tools, frozen evidence, role revision, fixed snapshots and cancel",
    tools: 7, evidence: first.evidence.length, originalSources: ordinary.length });

  const unindexed = first.dialogue.find((row) => row.text === "TEST_OLD Continue this session.");
  const lostReply = first.dialogue.find((row) => row.text === "ANSWER_TEST_OLD");
  assert.ok(unindexed && lostReply);
  // The first user/message is inside an open turn. Replay from before turn/start.
  const rewind = 0;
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
    assert.equal(native.entries.find((e) => e.type === "model" && e.label === "TEST_REVISIT").recallCount, 2);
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
    await native.talk(id, "TEST_UNKNOWN_REVIEW ask for raw memory and Review");
    const denied = await native.observe((e) => e.type === "model" && e.denied && e.reviewDenied, "untrusted tools denied");
    assert.equal(denied.snapshotCount, 0);
  }, { trustedOwnerProfile: false, nativeReview: true });
  assert.equal(untrusted.dialogue.length, 0);
  assert.equal(untrusted.session_snapshot.length, 0);
  report.push({ case: "Untrusted profile: no snapshot, no capture and memory tool denied" });

  const desktopDir = join(scratch, "desktop");
  await withHost(join(scratch,"exposure"), false, "silence", async native => {
    const source = await native.create();
    await native.talk(source,"TEST_FIRST 蓝莓松饼");
    const id = await native.create();
    const ask = async (label) => {
      await native.talk(id,label + " 蓝莓松饼");
      return native.entries.find(e => e.type === "model" && e.label === label).recallFrames;
    };
    const first = await ask("TEST_EXPOSUREA");
    assert.equal(first.length,1);
    assert.match(first[0],/TEST_FIRST 蓝莓松饼/);
    assert.doesNotMatch(first[0],/TEST_EXPOSUREA|event_id|source_seq|row_id|revision|:user:/);
    const again = await ask("TEST_EXPOSUREB");
    assert.ok(again.every(text => !text.includes("TEST_EXPOSUREA")));
    assert.equal(again.filter(text => text.includes("TEST_FIRST 蓝莓松饼")).length,1);
    const cancelled = await native.create();
    const rpcId = await native.submit(cancelled,"TEST_CANCEL 蓝莓松饼");
    await native.observe(e => e.type==="model" && e.sessionId===cancelled && e.label==="TEST_CANCEL","cancel delivery");
    await native.rpc("session/cancel",{sessionId:cancelled});
    assert.equal((await native.settle(cancelled,rpcId)).reason,"aborted");
    await native.talk(cancelled,"TEST_EXPOSUREC 蓝莓松饼");
    const frames = native.entries.find(e => e.type==="model" && e.label==="TEST_EXPOSUREC").recallFrames;
    assert.ok(frames.length>=2);
    assert.ok(frames.at(-1).includes("TEST_FIRST 蓝莓松饼"));
  }, {originalBudget:1,recallEvents:10});
  report.push({case:"Event-only retrieval, model-visible de-duplication and cancellation"});
  await withHost(join(scratch,"zero-cap"), false, "silence", async native => {
    await native.talk(await native.create(),"TEST_FIRST 蓝莓松饼");
    await native.talk(await native.create(),"TEST_EXPOSUREZERO 蓝莓松饼");
    const frame = native.entries.find(e => e.type==="model" && e.label==="TEST_EXPOSUREZERO");
    assert.deepEqual(frame.recallFrames,[]);
  }, {originalBudget:1,originalTokenCap:0});
  report.push({case:"Explicit zero original token cap through native Host"});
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
}
async function nativeRecoveryIntegration() {
  const persistent = join(scratch, "native-recovery");
  let id, database;
  const options = { nativeReview: true };
  const original = await withHost(persistent, false, "silence", async (native) => {
    database = native.database;
    id = await native.create();
    const a = await native.submit(id, "TEST_NATIVE_A zero unused");
    const end = await native.settle(id, a);
    await native.observe(e => e.type === "end" && e.sessionId === id && e.turn === end.turn + 1, "persisted native terminal");
    await until(() => databaseState(database).review_attempt[0]?.state === "completed", "initial terminal receipt");
  }, options);
  const recreateWindow = (unknown) => execFileSync(python, ["-B", "-c", [
    "import sqlite3,sys",
    "with sqlite3.connect(sys.argv[1]) as db:",
    "    db.execute(\"UPDATE review_attempt SET state='ready',terminal_key=NULL,receipt=NULL\")",
    "    db.execute('UPDATE review_batch SET completed=0')",
    "    db.execute('UPDATE review_cursor SET through_row=0')",
    "    if sys.argv[2] == 'unknown':",
    "        db.execute('UPDATE native_review SET outcome=NULL,end_seq=NULL')",
  ].join("\n"), database, unknown ? "unknown" : "recorded"], { windowsHide: true });
  recreateWindow(false);
  const replayed = await withHost(persistent, false, "silence", async (native) => {
    assert.equal(databaseState(database).review_attempt[0].receipt, original.review_attempt[0].receipt);
    await native.talk(id, "TEST_RECOVER");
  }, options);
  assert.deepEqual(replayed.review_cursor, original.review_cursor);
  assert.deepEqual(replayed.review_attempt, original.review_attempt);
  recreateWindow(true);
  const abandoned = await withHost(persistent, false, "silence", async (native) => {
    assert.equal(databaseState(database).review_attempt[0].state, "abandoned");
    await native.talk(id, "TEST_RECOVER");
  }, options);
  assert.equal(abandoned.review_attempt[0].receipt, null);
  assert.equal(abandoned.review_cursor[0].through_row, 0);
  assert.equal(abandoned.review_batch[0].id, original.review_batch[0].id);
  report.push({ case: "Web Host cold recovery: replay recorded native terminal, abandon unknown outcome" });
}

async function nativePinIntegration(trial = false) {
  const persistent = join(scratch, trial ? "trial-pins" : "native-pins");
  let firstId, secondId, childId, database;
  const options = { nativeReview: true, trial };
  const readPins = (native, id) => {
    const requests = native.entries.filter(e => e.type === "model" && e.sessionId === id);
    assert.ok(requests.length);
    return requests.map(e => {
      assert.equal(e.persona, true);
      assert.equal(e.snapshotCount, 1);
      assert.equal(e.pinInSystem, false);
      return e.globalPins.flatMap(line => JSON.parse(line.slice(line.indexOf("{"))).items.map(item => item.text));
    });
  };
  const first = await withHost(persistent, false, "silence", async (native) => {
    database = native.database;
    const editor = await native.create();
    await native.talk(editor, "TEST_DAG");
    firstId = await native.create();
    await native.talk(firstId, "TEST_FIRST");
    await native.talk(editor, "TEST_MAINTAIN");
    await native.talk(firstId, "TEST_NEXT");
    assert.deepEqual(readPins(native, firstId), [["DAG midpoint fixture"], ["DAG midpoint fixture"]]);
    assert.equal(native.entries.filter(e => e.type === "pin-admitted" && e.sessionId === firstId && e.own).length, 1);
    const boundary = native.entries.find(e => e.sessionId === firstId && e.text === "ANSWER_TEST_NEXT");
    childId = (await native.rpc("session/fork", { sessionId: firstId, atSeq: boundary.seq })).sessionId;
    await native.talk(childId, "TEST_FORK");
    assert.deepEqual(readPins(native, childId), [["DAG midpoint fixture"]]);
    assert.equal(native.entries.filter(e => e.type === "pin-admitted" && e.sessionId === childId && e.own).length, 0);
    if (trial) {
      const roleEditor = await native.create();
      await native.talk(roleEditor, "TEST_FIRST I collect amber kites.");
      await native.talk(roleEditor, "TEST_BUILD Organize what I collect.");
    }
    secondId = await native.create();
    await native.talk(secondId, "TEST_FIRST");
    assert.deepEqual(readPins(native, secondId).map(pins => pins.sort()), [["DAG survivor only", "Fixture near"]]);
    if (trial) {
      assert.ok(native.entries.some(e => e.type === "model" && e.sessionId === secondId && e.profile === 2 && e.profileText));
      await native.talk(editor, "TEST_SEED_PINS");
      const overflowId = await native.create();
      await native.talk(overflowId, "TEST_ENUMERATE_PINS");
      const proof = await native.observe(e => e.type === "trial-pin-enumeration" && e.sessionId === overflowId, "frozen pin navigation");
      assert.ok(proof.omitted > 0 && proof.found);
      assert.equal(proof.visible + proof.omitted, proof.total);
    }
  }, options);
  assert.ok(first.session_pin_context.find(e => e.conversation === firstId).injected_seq >= 0);
  assert.ok(first.session_pin_context.find(e => e.conversation === secondId).injected_seq >= 0);
  const firstPin = first.session_pin_context.find(e => e.conversation === firstId);
  assert.equal(first.session_pin_context.find(e => e.conversation === childId).injected_seq, firstPin.injected_seq);
  const refs = id => first.session_pin_item.filter(e => e.conversation === id)
    .map(({ conversation, ...reference }) => reference);
  assert.deepEqual(refs(childId), refs(firstId));
  // Reproduce a flushed native context whose Core receipt was lost on shutdown.
  execFileSync(python, ["-B", "-c", [
    "import sqlite3,sys",
    "with sqlite3.connect(sys.argv[1]) as db:",
    "    db.execute('UPDATE session_pin_context SET injected_seq=NULL WHERE conversation=?', (sys.argv[2],))",
  ].join("\n"), database, firstId], { windowsHide: true });
  const restarted = await withHost(persistent, false, "silence", async (native) => {
    await native.talk(firstId, "TEST_RESTART");
    assert.deepEqual(readPins(native, firstId), [["DAG midpoint fixture"]]);
    assert.equal(native.entries.filter(e => e.type === "pin-admitted" && e.sessionId === firstId && e.own).length, 0);
  }, { ...options, ...(trial ? { initialPersona: undefined } : {}) });
  assert.deepEqual(restarted.session_pin_context, first.session_pin_context);
  assert.ok(restarted.dialogue.every(e => !e.text.includes("Saved global memory leads")));
  report.push({ case: "Web Host global pins: first admission, revisions, fork inheritance, restart and no capture" });
}

async function nativeIntegration(scenarios = process.env.COMPANION_TEST_NATIVE_CASES?.split(",") ??
    ["write", "zero", "missing", "unconfirmed", "cancel", "timeout", "flush", "defer", "lost_reply"], suite = "native") {
  const trial = suite === "trial";
  const desktop = !trial && process.env.COMPANION_TEST_REVIEW_DESKTOP === "1";
  for (const scenario of scenarios) {
    let first;
    let id;
    const db = await withHost(join(scratch, suite + "-" + scenario), false, "silence", async (native) => {
      id = await native.create();
      const queued = randomUUID();
      const steered = randomUUID();
      const a = await native.submit(id, "TEST_NATIVE_A " + scenario + " " + queued + " " + "long original ".repeat(900));
      const aEnd = await native.settle(id, a);
      assert.equal(aEnd.reason, "completed");
      const request = await native.observe(e => e.type === "native-review-request" && e.sessionId === id, "real Review model request");
      assert.equal(request.hasA, true);
      if (trial && scenario === "write") {
        const ordinary = native.entries.find(e => e.type === "model" && e.sessionId === id);
        console.log("TRIAL_PROMPT " + JSON.stringify({ system: ordinary.system, tools: ordinary.names,
          ordinarySources: ordinary.userSources,
          runtimeContext: ordinary.runtimeContext.map(line => line.replace(/Current working directory:.*/, "Current working directory: <trial workspace>.")),
          reviewTools: request.names }));
        assert.match(ordinary.system, /FIXTURE_PERSONA_V1/);
        assert.match(ordinary.system, /Ordinary memory writes commit immediately/);
        assert.match(ordinary.system, /omitted evidence or related references are inherited/);
        assert.match(request.instructions, /next_offset is null/);
        assert.match(request.instructions, /base graph revision \d+/);
        assert.match(request.instructions, /Ready only freezes the plan/);
        assert.doesNotMatch(ordinary.system, /coding agent|DeepSeek Harness|working directory|AGENTS\.md|skill instructions|harness development/i);
        assert.doesNotMatch(ordinary.system, /Tokens prefixed with @|Use present to publish|absolute path/i);
        assert.ok(ordinary.runtimeContext.every(line => !/file policy|approval policy|skills/i.test(line)));
        assert.ok(ordinary.names.includes("review_choose"));
        assert.ok(ordinary.names.every(name => /^(original_|memory_|role_|pin_|review_choose$|global_pin_list$)/.test(name)));
        assert.ok(!request.names.includes("review_choose"));
        assert.ok(request.names.includes("entry_create") && request.names.includes("review_confirm"));
        assert.ok(request.names.every(name => /^(original_|memory_|role_|pin_|entry_|review_|global_pin_list$)/.test(name)));
        assert.deepEqual(request.names.filter(name => !/^(entry_|review_)/.test(name)).sort(),
          ordinary.names.filter(name => name !== "review_choose").sort());
      }
      const reviewEnd = () => native.observe(e => e.type === "end" && e.sessionId === id && e.turn === aEnd.turn + 1, "real Review end");
      const submitB = () => native.submit(id, "TEST_NATIVE_B queue", queued);
      if (scenario === "write" || scenario === "cancel") await submitB();
      if (scenario === "write") {
        const value = await native.rpc("session/prompt", { sessionId: id, requestId: steered,
          mode: "steer", content: [{ type: "text", text: "TEST_NATIVE_B steer" }] });
        assert.equal(value.accepted, true);
        const other = await native.create();
        const otherRequest = await native.submit(other, "TEST_OTHER");
        const staged = await native.observe(e => e.type === "native-stage" && e.sessionId === id, "staged shared write");
        assert.match(staged.result, /staged/);
        const stagedDB = databaseState(native.database);
        assert.ok(stagedDB.review_operation.length >= 1);
        assert.ok(!stagedDB.revision.some(e => e.text === "Native Review committed"));
        const otherEnd = await native.settle(other, otherRequest);
        assert.ok(native.entries.indexOf(otherEnd) < native.entries.indexOf(await reviewEnd()));
      }
      if (scenario === "cancel") await native.rpc("session/cancel", { sessionId: id });
      if (!["write", "cancel", "flush"].includes(scenario)) await submitB();
      const rEnd = await reviewEnd();
      if (scenario === "flush") {
        await until(() => databaseState(native.database).native_review[0]?.end_seq != null, "flush fault terminal");
        await submitB();
      }
      const bEnd = await native.settle(id, queued);
      assert.equal(bEnd.turn, rEnd.turn + 1);
      assert.equal(bEnd.reason, "completed");
      if (scenario === "write") {
        const steerClaim = await native.observe(e => e.type === "claim" && e.rpcId === steered && e.turn > rEnd.turn, "steered prompt requeued");
        assert.equal(steerClaim.turn, bEnd.turn + 1);
        await native.observe(e => e.type === "end" && e.sessionId === id && e.turn === steerClaim.turn, "steered turn end");
        const reviewRequests = native.entries.filter(e => e.type === "native-review-request" && e.sessionId === id);
        assert.ok(reviewRequests.every(e => !e.hasB));
        assert.ok(reviewRequests.some(e => /snapshot/.test(e.outside)));
        if (trial) {
          const inserts = native.entries.filter(e => e.type === "admitted" && e.rpcId === steered);
          assert.deepEqual(inserts.map(e => e.target), ["next-turn"]);
          assert.ok(!native.entries.some(e => e.type === "claim" && e.rpcId === steered && e.turn === rEnd.turn));
          const largestMaterial = Math.max(...reviewRequests.map(e => e.largestMaterial));
          assert.ok(largestMaterial > 8192);
          console.log("TRIAL_MATERIAL " + largestMaterial);
        } else {
          assert.ok(request.names.includes("subagent"));
          assert.ok(reviewRequests.some(e => e.denied?.includes("unavailable in a Companion Review")));
          assert.ok(reviewRequests.some(e => e.outboundDenied?.includes("unavailable in a Companion Review")));
        }
      }
      first = await until(() => {
        const state = databaseState(native.database);
        return state.native_review[0]?.end_seq != null && !["ready","active"].includes(state.review_attempt[0].state) && state;
      }, "Core native Review settlement");
      assert.equal(first.review_attempt[0].state, ({
        write: "completed", zero: "completed", missing: "failed", unconfirmed: "failed", cancel: "cancelled",
        timeout: "timed_out", flush: "failed", defer: "deferred", lost_reply: "completed",
      })[scenario],
        JSON.stringify({ scenario, review: first.native_review, attempt: first.review_attempt, delivery: first.review_delivery }));
      const committed = ["write", "zero", "lost_reply"].includes(scenario);
      if (trial) {
        const summary = JSON.parse(execFileSync(python, ["-B", databaseInspector, native.database, "--summary"],
          { encoding: "utf8", windowsHide: true }));
        assert.equal(summary.recent_reviews[0].state, first.review_attempt[0].state);
        assert.equal(summary.recent_reviews[0].turn, rEnd.turn);
        assert.equal(summary.recent_reviews[0].staged_operations, 0);
        assert.equal(Boolean(summary.recent_reviews[0].receipt), committed);
      }
      assert.equal(first.review_cursor[0].through_row, committed ? 2 : 0);
      const foreground = native.entries.find(e => e.type === "native-foreground" && e.sessionId === id);
      assert.equal(foreground.sawCommit, scenario === "write");
      assert.equal(first.revision.filter(e => e.text === "Native foreground committed").length, 1);
      assert.ok(native.entries.some(e => e.type === "native-outward" && e.sessionId === id && e.texts.includes("ANSWER_NATIVE_A")));
      assert.ok(native.entries.some(e => e.type === "native-outward" && e.sessionId === id && e.texts.includes("ANSWER_NATIVE_B")));
      assert.ok(native.entries.filter(e => e.type === "native-outward").every(e => !e.texts.includes("PRIVATE_NATIVE_REVIEW")));
      if (scenario === "missing") assert.ok(first.review_delivery.some(e => e.acknowledged && !e.complete));
      if (scenario === "flush") assert.ok(native.entries.some(e => e.type === "native-flush-fault" && e.sessionId === id));
      if (scenario === "lost_reply") await readFile(native.database.replace(/\.sqlite3$/, ".review-reply-dropped"));
      if (scenario === "write") {
        assert.equal(first.revision.filter(e => e.text === "Native Review committed").length, 1);
        assert.equal(first.evidence[0].event_id, id + ":user:" + a);
        assert.equal(first.exploration_entry[0].status, "open");
        assert.ok(first.review_delivery.filter(e => e.acknowledged).length >= 3);
        const privateReply = native.entries.find(e => e.type === "reply" && e.sessionId === id && e.turn === rEnd.turn && e.text === "PRIVATE_NATIVE_REVIEW");
        assert.equal(privateReply.text, "PRIVATE_NATIVE_REVIEW");
        const history = await native.rpc("session/page", { address: { kind: "session", sessionId: id },
          throughSeq: privateReply.seq, maxMessages: 40 });
        assert.match(JSON.stringify(history), /PRIVATE_NATIVE_REVIEW/);
        const next = await native.submit(id, "TEST_NATIVE_A close unused");
        const nextEnd = await native.settle(id, next);
        await native.observe(e => e.type === "end" && e.sessionId === id && e.turn === nextEnd.turn + 1, "Notebook Review end");
        const notebook = native.entries.find(e => e.type === "native-review-request" && e.scenario === "close");
        assert.match(notebook.notebook, /Possible recurring question to look for next time/);
        await until(() => databaseState(native.database).review_attempt[1]?.state === "completed", "Notebook settlement");
        assert.equal(databaseState(native.database).exploration_entry[0].status, "closed");
        assert.equal(first.dialogue.filter(e => e.event_id === id + ":user:" + steered).length, 1);
      }
      assert.equal(first.dialogue.filter(e => e.event_id === id + ":user:" + queued).length, 1);
    }, { nativeReview: true, reviewTimeoutMs: scenario === "timeout" ? 250 : 15000, desktop, trial,
      ...(scenario === "lost_reply" ? { coreEntry: fileURLToPath(new URL("lost_review_reply.py", import.meta.url)) } : {}) });
    assert.ok(db.dialogue.every(e => !/PRIVATE_NATIVE_REVIEW|Companion Review of newly captured|Notebook data/.test(e.text)));
    report.push({ case: suite === "stock" ? "Stock preset actual authorization" : "Adapter native Review", scenario, desktop, id,
      state: first.review_attempt[0].state, fragments: first.review_delivery.filter(e => e.acknowledged).length,
      cursor: first.review_cursor[0].through_row });
  }
}

// Both hosts use the same freshly allocated test directory, never a trial directory.
async function upgradeFrom021(source, previousInstall) {
  assert.ok(previousInstall, "Set COMPANION_TEST_021_INSTALL to a separate 0.2.1-rc.3 installation");
  const previous = await import(pathToFileURL(join(source, "scripts", "host.mjs")).href);
  const baseline = { startHost: previous.startHost, install: previousInstall,
    fixture: join(source, "tests", "native-fixture.mts") };
  const persistent = join(scratch, "upgrade");
  const options = { trial: true, nativeReview: true };
  let id;
  const before = await withHost(persistent, false, "silence", async n => {
    id = await n.create();
    await n.talk(id, "TEST_FIRST I collect amber kites.");
    await n.talk(id, "TEST_BUILD Organize what I collect.");
    await n.talk(id, "TEST_NATIVE_A zero unused");
    await until(() => databaseState(n.database).review_attempt[0]?.state === "completed", "legacy settlement");
  }, { ...options, baseline });
  assert.ok(before.evidence.length && before.foreground_receipt.length);
  const after = await withHost(persistent, false, "silence", async n => {
    await n.talk(id, "TEST_RESUME from previous runtime");
    const resumed = n.entries.find(e => e.type === "model" && e.sessionId === id);
    assert.equal(resumed.profile, 1);
    assert.equal(resumed.snapshotCount, 1);
    assert.match(resumed.settlements[0], /"state":"completed"/);
    assert.ok(resumed.names.includes("review_choose") && !resumed.names.includes("entry_create"));
    await n.talk(await n.create(), "TEST_RESTART amber kites");
    const fresh = n.entries.find(e => e.type === "model" && e.label === "TEST_RESTART");
    assert.equal(fresh.profile, 2);
    assert.ok(fresh.recalled);
    await n.talk(id, "TEST_NATIVE_A zero unused");
    await until(() => databaseState(n.database).review_attempt[1]?.state === "completed", "new settlement");
  }, { ...options, initialPersona: undefined });
  for (const table of ["dialogue", "review_attempt", "evidence", "revision", "foreground_receipt"]) {
    assert.deepEqual(after[table].slice(0, before[table].length), before[table]);
  }
  assert.equal(after.review_batch[1].start_after, before.review_cursor[0].through_row);
  assert.ok(after.review_cursor[0].through_row > before.review_cursor[0].through_row);
  report.push({ case: "0.2.1 to 0.3.0, original session, frozen evidence, receipts, recall and consecutive batches" });
}

async function hostCompatibility() {
  const options = { trial: true, nativeReview: true };
  const db = await withHost(join(scratch, "parallel"), false, "silence", async n => {
    const id = await n.create();
    const first = await n.talk(id, "TEST_NATIVE_A parallel unused");
    const turn = first.turn + 1;
    await n.observe(e => e.type === "end" && e.sessionId === id && e.turn === turn, "batch turn");
    const events = n.entries.filter(e => e.type === "batch" && e.turn === turn && e.sessionId === id);
    const group = suffix => events.filter(e => e.step === events.find(x => x.id.endsWith(suffix)).step);
    const reads = group("-0-0");
    assert.deepEqual(reads.map(e => e.op), ["tool/call", "tool/call", "tool/result", "tool/result"]);
    assert.deepEqual(reads.slice(0, 2).map(e => e.id), reads.slice(2).map(e => e.id));
    assert.deepEqual(group("-edit1").map(e => e.op), Array(3).fill(["tool/call", "tool/result"]).flat());
    await n.talk(id, "TEST_NEXT after batch");
    const next = n.entries.find(e => e.type === "model" && e.label === "TEST_NEXT");
    assert.ok(next.names.includes("review_choose") && !next.names.includes("review_confirm"));
    assert.match(next.settlements[0], /"state":"completed"/);
    const side = (await n.rpc("session/fork", { sessionId: id, origin: "side" })).sessionId;
    await n.talk(side, "TEST_UNKNOWN_REVIEW side conversation");
    const denied = await n.observe(e => e.type === "model" && e.sessionId === side && e.denied && e.reviewDenied, "side denied");
    assert.ok(!denied.names.includes("original_search") && !denied.names.includes("review_choose"));
    assert.ok(!databaseState(n.database).session_snapshot.some(row => row.conversation === side));
  }, options);
  assert.deepEqual(db.review_delivery.map(d => d.acknowledged), [1, 1]);
  assert.deepEqual(JSON.parse(db.review_attempt[0].receipt).operations.map(o => o.result.text),
    ["First staged node", "Second staged node"]);
  assert.equal(db.review_cursor[0].through_row, 2);
  assert.ok(db.dialogue.every(e => !e.text.includes("side conversation")));
  report.push({ case: "Parallel material, exclusive writes, ordered confirmation and side Session isolation" });

  const persistent = join(scratch, "claim");
  let stale;
  const replay = await withHost(persistent, false, "silence", async n => {
    const id = await n.create();
    const requestId = await n.submit(id, "TEST_PAUSE before step");
    await n.observe(e => e.type === "unopened-step", "claim before step admission");
    await n.rpc("session/cancel", { sessionId: id });
    assert.equal((await n.settle(id, requestId)).reason, "aborted");
    assert.equal(databaseState(n.database).dialogue.length, 0);
    await n.talk(id, "TEST_NEXT wake");
    await n.submit(id, "TEST_PAUSE before step", requestId);
    await n.talk(id, "TEST_OTHER done");
    assert.equal(n.entries.filter(e => e.type === "claim" && e.rpcId === requestId).length, 2);
    assert.equal(n.entries.filter(e => e.type === "entered" && e.rpcId === requestId).length, 1);

    const review = await n.create();
    await n.talk(review, "TEST_NATIVE_A pause");
    const paused = await n.observe(e => e.type === "unopened-step" && e.sessionId === review, "unopened Review");
    const queued = await n.submit(review, "TEST_NEXT queued after Review");
    await n.rpc("session/cancel", { sessionId: review });
    const next = await n.settle(review, queued);
    assert.equal(next.reason, "completed");
    assert.equal(next.turn, paused.turn + 1);
    assert.equal(n.entries.filter(e => e.type === "claim" && e.sessionId === review && e.kind === "companion-review").length, 1);
    const resumed = n.entries.find(e => e.type === "model" && e.sessionId === review && e.label === "TEST_NEXT");
    assert.ok(resumed.names.includes("review_choose") && !resumed.names.includes("review_confirm"));
    stale = review;
    await n.talk(stale, "TEST_STALE queued Review");
    await n.observe(e => e.type === "stale-queued", "persisted stale Review");
  }, options);
  assert.deepEqual(replay.dialogue.filter(r => r.role === "user").map(r => r.text),
    ["TEST_PAUSE before step", "TEST_NEXT wake", "TEST_OTHER done", "TEST_NATIVE_A pause",
      "TEST_NEXT queued after Review", "TEST_STALE queued Review"]);
  await withHost(persistent, false, "silence", async n => {
    await n.talk(stale, "TEST_NEXT after restart");
    assert.ok(!n.entries.some(e => e.type === "claim" && e.kind === "companion-review"));
  }, options);
  report.push({ case: "Unopened claims: replay the owner exactly once, discard a cancelled Review and drain the queue" });
}

async function chatgptIntegration() {
  const persistent = join(scratch, "chatgpt");
  const options = { trial: true, nativeReview: true, chatgptFixture: true };
  let sessionId;
  const result = await withHost(persistent, false, "silence", async n => {
    assert.ok((await n.call("llm/listProviders", {})).some(p => p.id === "chatgpt-plan"));
    const id = await n.create();
    sessionId = id;
    await n.talk(id, "TEST_FIRST I collect amber kites.");
    await n.talk(id, "TEST_BUILD Organize what I collect.");
    await n.talk(await n.create(), "TEST_NEXT amber kites");
    const first = await n.talk(id, "TEST_NATIVE_A parallel unused");
    const turn = first.turn + 1;
    const review = await n.observe(e => e.type === "end" && e.sessionId === id && e.turn === turn, "GPT Review end");
    assert.equal(review.reason, "completed");
    await until(() => databaseState(n.database).review_attempt[0]?.state === "completed", "GPT Review transaction");
    const batch = n.entries.filter(e => e.type === "batch" && e.turn === turn && e.sessionId === id);
    const byStep = suffix => batch.filter(e => e.step === batch.find(x => x.id.endsWith(suffix)).step).map(e => e.op);
    assert.deepEqual(byStep("-0-0"), [...Array(8).fill("tool/call"), ...Array(8).fill("tool/result")]);
    assert.deepEqual(byStep("-edit1"), Array(3).fill(["tool/call", "tool/result"]).flat());
    await n.talk(id, "TEST_COMPACT " + "plain conversation ".repeat(500));
    assert.ok(n.entries.some(e => e.type === "compacted" && e.sessionId === id));
    const requests = n.entries.filter(e => e.type === "gpt-request" && e.sessionId === id);
    assert.ok(requests.some(e => e.reasoning && e.effort === "none"));
    assert.ok(requests.some(e => e.effort === "medium" && e.completeResults === 8 && e.matchedResults));
    assert.ok(requests.some(e => e.purpose === "compaction" && e.effort === "none"));
    assert.equal(new Set(requests.map(e => e.cache)).size, 1);
    assert.ok(requests.every(e => !e.store && e.stream && !e.systemRole && !e.spendControls.length));
    assert.ok(requests.some(e => e.tools === "namespace" && e.parallel));
    assert.ok(n.entries.some(e => e.type === "gpt-usage" && e.tokens?.cacheReadTokens === 12 &&
      e.tokens.inputTokens === 8 && e.tokens.reasoningTokens === 4));

    const interrupted = await n.submit(id, "TEST_CANCEL GPT");
    await n.observe(e => e.type === "gpt-request" && e.input === "TEST_CANCEL GPT", "GPT cancel request");
    await n.rpc("session/cancel", { sessionId: id });
    assert.equal((await n.settle(id, interrupted)).reason, "aborted");
    for (const input of ["TEST_GPT auth", "TEST_GPT eof", "TEST_GPT timeout"]) {
      assert.equal((await n.settle(id, await n.submit(id, input))).reason, "error");
      await n.talk(id, "TEST_NEXT recovered");
    }
    const cursor = databaseState(n.database).review_cursor[0].through_row;
    const start = await n.talk(id, "TEST_NATIVE_A quota");
    const halted = await n.observe(e => e.type === "end" && e.sessionId === id &&
      e.turn === start.turn + 1, "GPT Review stopped by plan limit");
    assert.equal(halted.error.code, "subscription_sharing_usage_limit_exceeded");
    await until(() => databaseState(n.database).review_attempt[1]?.state === "failed", "plan limit rolls back Review");
    assert.equal(databaseState(n.database).review_cursor[0].through_row, cursor);
    assert.equal((await n.settle(id, await n.submit(id, "TEST_GPT stopped"))).reason, "error");
    assert.ok(!n.entries.some(e => e.type === "gpt-request" && e.input === "TEST_GPT stopped"));
    assert.equal(n.entries.filter(e => e.type === "gpt-usage" && e.outcome === halted.error.code).length, 1);
    assert.ok(!n.entries.some(e => e.type === "tool" && e.id === "unfinished"));
  }, options);
  assert.equal(result.review_attempt[0].state, "completed");
  assert.ok(result.review_delivery.every(row => row.acknowledged));
  assert.ok(result.foreground_receipt.length);
  await withHost(persistent, false, "silence", async n => {
    await n.talk(sessionId, "TEST_NEXT GPT resumed");
    const request = n.entries.find(e => e.type === "gpt-request" && e.input === "TEST_NEXT GPT resumed");
    assert.ok(request.reasoning);
    const resumed = n.entries.find(e => e.type === "model" && e.label === "TEST_NEXT");
    assert.match(resumed.settlements[0], /"state":"failed"/);
  }, options);
  report.push({ case: "ChatGPT plan mock: multi-turn, memory, parallel Review, compaction, usage and failures" });
}

async function repairScenarios() {
  const options = { trial: true, nativeReview: true };
  const persistent = join(scratch, "admission");
  let sessionId;
  const captured = await withHost(persistent, false, "silence", async n => {
    sessionId = await n.create();
    const busy = await n.submit(sessionId, "TEST_CANCEL keep turn busy");
    await n.observe(e => e.type === "model" && e.label === "TEST_CANCEL", "busy owner turn");
    const queued = await n.submit(sessionId, "TEST_NATIVE_A zero unused");
    const edit = await n.submit(sessionId, "TEST_OLD stale draft");
    const remove = await n.submit(sessionId, "TEST_REMOVED withdrawn");
    const steer = await n.submit(sessionId, "TEST_STEER once");
    for (const [id, kind] of [[edit, "edit"], [remove, "remove"], [steer, "steer"]]) {
      const inbox = (await n.rpc("session/projections", { sessionId })).values.inbox;
      const itemId = inbox["next-turn"].find(m => m.source.rpcId === id).id;
      const action = kind === "edit" ? { kind, content: [{ type: "text", text: "TEST_NEXT corrected" }] } : { kind };
      await n.rpc("session/updateQueue", { sessionId, itemId, action });
    }
    assert.equal((await n.settle(sessionId, busy)).reason, "completed");
    const before = await n.settle(sessionId, queued);
    const after = await n.settle(sessionId, edit);
    assert.equal(after.turn, before.turn + 2);
    assert.equal(after.reason, "completed");
    assert.equal((await n.settle(sessionId, steer)).reason, "completed");
    await n.talk(sessionId, "TEST_OTHER still works");
    const model = n.entries.find(e => e.type === "model" && e.label === "TEST_NEXT");
    assert.match(model.settlements[0], /"state":"completed"/);
  }, options);
  assert.deepEqual(captured.dialogue.filter(e => e.role === "user").map(e => e.text), [
    "TEST_CANCEL keep turn busy", "TEST_NATIVE_A zero unused", "TEST_NEXT corrected", "TEST_STEER once", "TEST_OTHER still works",
  ]);
  assert.equal(captured.review_cursor[0].through_row, 4);
  assert.equal(captured.review_batch[0].snapshot_through, 4);
  assert.equal(captured.review_delivery.length, 4);
  await withHost(persistent, false, "silence", async n => {
    await n.talk(sessionId, "TEST_RESTART after queue mutations");
    await n.talk(sessionId, "TEST_NATIVE_A zero unused");
    await until(() => databaseState(n.database).review_attempt[1]?.state === "completed", "multi-page settlement");
    assert.ok(n.entries.some(e => e.type === "tool" && e.name === "review_members" && e.args.offset === 8));
  }, options);
  report.push({ case: "Edited, removed and redirected queue items, no early Review, restart and pagination" });

  const conflict = join(scratch, "conflict");
  await withHost(conflict, false, "silence", async n => {
    sessionId = await n.create();
    const other = await n.create();
    await n.talk(sessionId, "TEST_NATIVE_A conflict unused");
    assert.match((await n.observe(e => e.type === "confirmed", "ready plan")).result, /ready/);
    await n.talk(other, "TEST_NATIVE_B queue");
    const failed = await until(() => {
      const db = databaseState(n.database);
      return db.review_attempt[0]?.state === "failed" && db;
    }, "conflict after confirmation");
    assert.equal(failed.review_cursor[0].through_row, 0);
    assert.ok(!failed.revision.some(r => r.text === "Native Review committed"));
    assert.equal(failed.native_review[0].outcome, "succeeded");
  }, options);
  const replay = await withHost(conflict, false, "silence", async n => {
    await n.talk(sessionId, "TEST_RESTART check final result");
    const model = n.entries.find(e => e.type === "model" && e.sessionId === sessionId);
    assert.match(model.settlements[0], /graph revision conflict/);
  }, options);
  assert.ok(replay.dialogue.every(e => !e.text.includes("Companion Review settlement")));
  report.push({ case: "Committed foreground edit, rolled back Review and durable failure notice" });

  let returnedNode;
  const timed = await withHost(join(scratch, "write-timeout"), false, "silence", async n => {
    const id = await n.create();
    await n.talk(id, "TEST_NATIVE_B queue");
    assert.equal(n.entries.filter(e => e.type === "tool" && e.name === "memory_create").length, 1);
    returnedNode = JSON.parse(n.entries.find(e => e.type === "native-write-result").result).node_id;
    assert.ok(returnedNode);
    assert.equal(await readFile(n.database.replace(/\.sqlite3$/, ".foreground-reply-dropped"), "utf8"), returnedNode);
  }, { ...options, coreEntry: fileURLToPath(new URL("lost_foreground_reply.py", import.meta.url)) });
  assert.deepEqual(timed.revision.filter(r => r.text === "Native foreground committed").map(r => r.node_id), [returnedNode]);
  assert.equal(timed.foreground_receipt.length, 1);
  assert.match(timed.foreground_receipt[0].call_id, /^2:normal-.*-write$/);
  report.push({ case: "Dropped foreground creation reply, one committed revision" });

  const auxiliary = await withHost(join(scratch, "auxiliary"), false, "silence", async n => {
    const id = await n.create();
    await n.talk(id, "TEST_NATIVE_A auxiliary unused");
    await n.observe(e => e.type === "auxiliary-finished", "summary replay of Review material");
    await n.rpc("session/cancel", { sessionId: id });
    await until(() => databaseState(n.database).review_attempt[0]?.state === "cancelled", "cancel actual loop");
  }, options);
  assert.deepEqual(auxiliary.review_delivery.map(d => [d.complete, d.acknowledged]), [[1, 0]]);
  assert.equal(auxiliary.review_cursor[0].through_row, 0);
  report.push({ case: "A compaction replay cannot acknowledge material on behalf of Review" });

  await withHost(join(scratch, "surface"), false, "silence", async n => {
    const editor = await n.create();
    await n.talk(editor, "TEST_DAG");
    const parent = await n.create();
    await n.talk(parent, "TEST_FIRST");
    const pin = n.entries.find(e => e.type === "pin-admitted" && e.sessionId === parent);
    const child = (await n.rpc("session/fork", { sessionId: parent, atSeq: pin.seq - 1 })).sessionId;
    await n.talk(child, "TEST_FORK DAG midpoint");
    const first = n.entries.find(e => e.type === "model" && e.sessionId === child);
    assert.equal(first.globalPins.length, 1);
    assert.equal(first.recallCount, 1);
    await n.talk(child, "TEST_COMPACT " + "plain conversation ".repeat(500));
    const compacted = await n.observe(e => e.type === "compacted" && e.sessionId === child, "DSH overflow compaction");
    assert.ok(compacted.count, JSON.stringify(compacted));
    await n.talk(child, "TEST_NEXT DAG midpoint");
    const next = n.entries.find(e => e.type === "model" && e.label === "TEST_NEXT" && e.sessionId === child);
    assert.deepEqual(next.globalPins, first.globalPins);
    assert.equal(next.recallCount, 1);
    for (const type of ["pin-admitted", "recall-admitted"]) {
      assert.equal(n.entries.filter(e => e.type === type && e.sessionId === child && e.own).length, 2);
    }
  }, options);
  report.push({ case: "Pre-pin fork and live DSH surface replacement restore frozen pins and recall" });
}

async function realTrialStartup(chatgpt = false) {
  const previous = process.env.DEEPSEEK_API_KEY;
  process.env.DEEPSEEK_API_KEY = "synthetic-trial-isolation-test";
  try {
    await withHost(join(scratch, "trial-real-startup"), false, "silence", async ({ call, origin, cookie, authenticated }) => {
      assert.equal(authenticated.status, 303);
      const page = await fetch(new URL(authenticated.headers.get("location"), origin),
        { headers: { cookie }, signal: AbortSignal.timeout(4000) });
      assert.equal(page.status, 200);
      assert.match(await page.text(), /<html/i);
      assert.ok(await call("settings/describe", {}));
      const refs = await call("credentials/describe", { refs: ["DEEPSEEK_API_KEY"] });
      assert.equal(refs.DEEPSEEK_API_KEY.configured, false);
      assert.equal(refs.DEEPSEEK_API_KEY.writable, true);
      if (chatgpt) {
        const providers = (await call("llm/listProviders", {})).map(entry => entry.id);
        assert.ok(providers.includes("chatgpt-plan") && providers.includes("deepseek-official") &&
          providers.includes("deepseek-account"), JSON.stringify(providers));
      }
    }, { trial: true, noFixture: true, chatgpt, initialPersona: "隔离启动验收" });
  } finally {
    if (previous === undefined) delete process.env.DEEPSEEK_API_KEY;
    else process.env.DEEPSEEK_API_KEY = previous;
  }
  report.push({ case: "Real trial startup: loopback Web, local settings and isolated credentials, no model request" });
}

try {
  if (process.env.COMPANION_TEST_GPT === "1") {
    await chatgptIntegration();
    await realTrialStartup(true);
  }
  if (process.env.COMPANION_TEST_021_SOURCE) {
    await upgradeFrom021(process.env.COMPANION_TEST_021_SOURCE, process.env.COMPANION_TEST_021_INSTALL);
  }
  if (process.env.COMPANION_TEST_REPAIRS) {
    await hostCompatibility();
    if (process.env.COMPANION_TEST_REPAIRS !== "compat") await repairScenarios();
  }
  if (process.env.COMPANION_TEST_TRIAL) {
    const fixtureOnly = process.env.COMPANION_TEST_TRIAL === "fixture";
    if (!fixtureOnly) await realTrialStartup();
    await nativeIntegration(fixtureOnly ? undefined : ["write", "missing"], "trial");
    await nativePinIntegration(true);
  }
  if (!process.env.COMPANION_TEST_GPT && !process.env.COMPANION_TEST_021_SOURCE && !process.env.COMPANION_TEST_REPAIRS && !process.env.COMPANION_TEST_TRIAL &&
      !["only", "pins", "recovery"].includes(process.env.COMPANION_TEST_NATIVE_REVIEW) &&
      process.env.COMPANION_TEST_REVIEW_PROBE !== "only") await baseline();
  if (process.env.COMPANION_TEST_NATIVE_REVIEW === "pins") await nativePinIntegration();
  else if (process.env.COMPANION_TEST_NATIVE_REVIEW === "recovery") await nativeRecoveryIntegration();
  else if (process.env.COMPANION_TEST_NATIVE_REVIEW) {
    await nativeIntegration();
    if (process.env.COMPANION_TEST_REVIEW_DESKTOP !== "1") {
      await nativePinIntegration();
      await nativeRecoveryIntegration();
    }
  }
  if (process.env.COMPANION_TEST_REVIEW_PROBE) {
    const scenarios = process.env.COMPANION_TEST_REVIEW_CASES?.split(",") ??
      ["zero", "write", "missing", "cancel", "unconfirmed", "tool_error", "flush", "stock", "defer"];
    for (const scenario of scenarios) {
      if (scenario === "stock") {
        await nativeIntegration(["write"], "stock");
        continue;
      }
      const shouldCommit = ["zero", "write"].includes(scenario);
      let verified;
      const db = await withHost(join(scratch, "probe-" + scenario), false, "silence", async (native) => {
        const id = await native.create();
        const other = scenario === "zero" ? await native.create() : undefined;
        const ordinaryA = await native.submit(id, "TEST_PROBE_A " + scenario + " " + "long original ".repeat(900));
        const aEnd = await native.settle(id, ordinaryA);
        assert.equal(aEnd.reason, "completed");
        const started = await native.observe(e => e.type === "probe-start" && e.sessionId === id, "trusted review start");
        const review = await native.observe(e => e.type === "probe-request" && e.sessionId === id, "review request");
        assert.equal(started.context.session_id, id);
        assert.ok(started.context.run_id && started.context.attempt_id);
        assert.equal(review.turn, aEnd.turn + 1);
        assert.equal(review.hasA, true);
        const allowed = ["memory_create", "review_probe_confirm", "review_probe_defer", "review_probe_material", "review_probe_page"];
        assert.deepEqual(review.names, allowed);
        assert.equal(started.batch.member_count, 2);
        if (scenario === "cancel") {
          await native.observe(e => e.type === "probe-cancel-ready" && e.sessionId === id, "cancellable staged plan");
          const beforeCancel = databaseState(native.database);
          assert.equal(beforeCancel.review_operation.length, 1);
          assert.equal(beforeCancel.revision.some(e => e.text === "Private review staged index"), false);
        }
        const b1 = await native.submit(id, "TEST_PROBE_B write");
        const b2 = await native.submit(id, "TEST_PROBE_B second");
        if (scenario === "cancel") await native.rpc("session/cancel", { sessionId: id });
        const otherEnd = other ? await native.talk(other, "TEST_OTHER ongoing outside Review") : undefined;
        const ending = await native.observe(e => e.type === "probe-settled" && e.sessionId === id, "review settlement");
        const endB1 = await native.settle(id, b1);
        const endB2 = await native.settle(id, b2);
        assert.equal(endB1.reason, "completed");
        assert.equal(endB2.reason, "completed");
        assert.equal(endB1.turn, review.turn + 1);
        assert.equal(endB2.turn, review.turn + 2);
        assert.equal(ending.state, shouldCommit ? "completed" : ({ cancel: "cancelled", defer: "deferred" }[scenario] ?? "failed"), JSON.stringify(ending));
        if (otherEnd) assert.ok(native.entries.indexOf(otherEnd) < native.entries.indexOf(ending));
        assert.equal(ending.kind, scenario === "cancel" ? "aborted" : "completed");
        assert.equal(Boolean(ending.receipt), shouldCommit);
        assert.ok(native.entries.indexOf(ending) < native.entries.findIndex(e =>
          e.type === "probe-ordinary" && e.sessionId === id && e.label === "TEST_PROBE_B write"));
        const reviewRequests = native.entries.filter(e => e.type === "probe-request" && e.sessionId === id);
        assert.ok(reviewRequests.every(e => e.hasA && !e.hasQueuedInput));
        assert.equal(native.entries.some(e => ["probe-mixed", "probe-settle-error"].includes(e.type)), false);
        assert.ok(!native.entries.some(e => e.type === "probe-schema-error"));
        const shown = native.entries.filter(e => e.type === "reply" && e.sessionId === id && e.turn === review.turn);
        if (scenario !== "cancel") assert.ok(shown.some(e => e.text === "PRIVATE_REVIEW_FINAL"));
        if (scenario === "zero") {
          const privateReply = shown.find(e => e.text === "PRIVATE_REVIEW_FINAL");
          const history = await native.rpc("session/page", { address: { kind: "session", sessionId: id },
            throughSeq: privateReply.seq, maxMessages: 40 });
          assert.match(JSON.stringify(history), /PRIVATE_REVIEW_FINAL/);
        }
        assert.ok(native.entries.filter(e => e.type === "probe-outward").every(e =>
          (e.sessionId !== id || e.turn !== review.turn) && e.texts.every(text => !text.includes("PRIVATE_REVIEW"))));
        const bRequests = native.entries.filter(e => e.type === "probe-ordinary" && e.label.startsWith("TEST_PROBE_B"));
        assert.ok(bRequests.length >= 2 && bRequests.every(e => e.names.includes("memory_create") &&
          !e.names.includes("review_probe_material")));
        if (scenario === "missing") assert.ok(native.entries.some(e => e.type === "probe-fragment" && !e.valid));
        if (scenario === "tool_error") assert.ok(native.entries.some(e => e.type === "probe-blocked-result" && e.result));
        if (scenario === "flush") assert.ok(native.entries.some(e => e.type === "probe-flush-error"));
        const claimBeforeSettlement = native.entries.findIndex(e => e.type === "claim" && e.rpcId === b1) <
          native.entries.indexOf(ending);
        verified = { id, started, ending, b1, b2, probes: reviewRequests.length, reviewTurn: review.turn,
          claimBeforeSettlement };
      }, { reviewProbe: true, desktop: process.env.COMPANION_TEST_REVIEW_DESKTOP === "1" });
      const { id, started, ending, b1, b2, probes, reviewTurn, claimBeforeSettlement } = verified;
      assert.equal(db.review_cursor[0].through_row, shouldCommit ? started.batch.end_at : 0);
      assert.equal(db.review_attempt.length, 1);
      assert.equal(db.review_attempt[0].state, ending.state);
      assert.equal(db.review_attempt[0].session_id, id);
      assert.equal(db.review_member.length, 2);
      assert.equal(db.review_delivery.filter(e => e.acknowledged && e.complete).length, shouldCommit ? 2 :
        ["missing", "cancel", "defer"].includes(scenario) ? 0 : 2);
      if (shouldCommit) assert.ok(db.review_delivery.length >= 3, "At least two fragments of A plus its assistant response");
      assert.equal(db.dialogue.some(e => e.text.includes("PRIVATE_REVIEW") || e.text.startsWith("Fixture review.")), false);
      for (const rpcId of [b1,b2]) assert.equal(db.dialogue.filter(e => e.event_id === id + ":user:" + rpcId).length, 1);
      assert.equal(db.revision.filter(e => e.text === "Private review staged index").length, scenario === "write" ? 1 : 0);
      assert.equal(db.revision.filter(e => e.text === "Foreground B index").length, 1);
      report.push({ case: "Same-session Review probe", scenario, state: ending.state, reviewTurn, probes,
        fragments: db.review_delivery.length, cursor: db.review_cursor[0].through_row, claimBeforeSettlement });
    }
  }
  const phase = process.env.COMPANION_TEST_GPT === "1" ? "chatgpt-plan" :
    process.env.COMPANION_TEST_021_SOURCE ? "0.2.1-to-0.3.0" :
    process.env.COMPANION_TEST_REPAIRS ? "5.3-repairs" : process.env.COMPANION_TEST_TRIAL ? "5.3" :
    process.env.COMPANION_TEST_NATIVE_REVIEW ? "5.2" : process.env.COMPANION_TEST_REVIEW_PROBE ? "5.1" : 4;
  console.log(JSON.stringify({ phase, report }, null, 2));
} finally {
  await rm(scratch, { recursive: true, force: true, maxRetries: 3 });
}
