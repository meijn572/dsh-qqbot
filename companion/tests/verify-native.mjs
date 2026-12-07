import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { link, mkdtemp, readFile, realpath, rm, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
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
  const provenance = [];
  const first = await withHost(persistent, true, "speak", async (native) => {
    const a = await native.create();
    const firstText = "TEST_FIRST I collect amber kites.";
    const firstRequest = await native.submit(a, firstText);
    const firstTurn = await native.settle(a, firstRequest);
    assert.equal(firstTurn.reason, "completed");
    assert.equal(firstTurn.turn, 1);
    await native.submit(a, firstText, firstRequest);
    assert.equal(native.entries.find((entry) => entry.label === "TEST_FIRST")?.persona, 1);
    const admitted = await native.observe((entry) => entry.type === "admitted" && entry.rpcId === firstRequest, "native admission clock");
    const output = await native.observe((entry) => entry.type === "reply" && entry.text === "ANSWER_TEST_FIRST", "native output clock");
    provenance.push([a + ":user:" + firstRequest, admitted.time, admitted.seq, admitted.index],
      [a + ":assistant:" + output.seq, output.time, output.seq, 0]);
    await native.observe((entry) => entry.label === "INTERNAL" && entry.guard, "Core-initiated internal note without a foreground tool");
    await until(() => databaseState(native.database).notes.length === 1, "automatic note saved before any foreground tool");
    const expressive = await native.observe((entry) => entry.type === "reply" && entry.text === "ACTIVITY_EXPRESSION", "expressive activity");
    assert.ok(expressive.turn > firstTurn.turn);
    await native.observe((entry) => entry.type === "end" && entry.sessionId === a && entry.turn === expressive.turn && entry.reason === "completed", "expressive activity conclusion");
    await native.talk(a, "TEST_PERSONA Please update the persona.");
    await native.talk(a, "TEST_NOTE Form a note from our recent conversation.");
    assert.ok(native.entries.some((entry) => entry.label === "INTERNAL" && entry.guard));
    const foreground = native.entries.filter((entry) => entry.type === "end" && entry.sessionId === a);
    assert.equal(foreground.length, 4, "internal task must not produce a turn in the parent session");
    const b = await native.create();
    assert.notEqual(b, a);
    await native.talk(b, "TEST_NEXT What do I collect? amber kites");
    const model = native.entries.find((entry) => entry.label === "TEST_NEXT");
    assert.equal(model.persona, 2);
    assert.equal(model.recalled, true);
    assert.equal(model.excludedOwnInput, true);
    const cancel = await native.submit(b, "TEST_CANCEL");
    await native.observe((entry) => entry.label === "TEST_CANCEL", "cancellation fixture");
    await delay(150);
    await native.rpc("session/cancel", { sessionId: b });
    assert.equal((await native.settle(b, cancel)).reason, "aborted");
    assert.ok(native.entries.some((entry) => entry.interrupted && entry.text === "PARTIAL_NOT_DIALOGUE"));
    const position = await native.rpc("session/projections", { sessionId: b });
    const nativePage = await native.rpc("session/page", {
      address: { kind: "session", sessionId: b }, throughSeq: position.asOfSeq, maxMessages: 100,
    });
    assert.ok(nativePage.records.some(({ event }) => event.type === "assistant/message" &&
      event.data.interrupted === true && event.data.message.content.some((block) => block.text === "PARTIAL_NOT_DIALOGUE")));
  });
  assert.deepEqual(first.personality, { text: "FIXTURE_PERSONA_V2", revision: 2 });
  assert.equal(first.notes.length, 2);
  assert.ok(first.notes.every((note) => note.text === "Derived recall note: the user collects amber kites." &&
    Number.isInteger(note.generated_at_ms) && JSON.parse(note.evidence_ids).length > 0));
  assert.deepEqual(JSON.parse(first.notes[0].evidence_ids), provenance.map(([id]) => id));
  for (const [id, time, seq, index] of provenance) {
    const record = first.dialogue.find((entry) => entry.event_id === id);
    assert.deepEqual([record.occurred_at_ms, record.source_seq, record.source_index], [time, seq, index]);
  }
  assert.equal(first.dialogue.filter((entry) => entry.text === "ACTIVITY_EXPRESSION").length, 1);
  assert.equal(first.dialogue.filter((entry) => entry.text === "TEST_CANCEL").length, 1);
  assert.equal(first.dialogue.filter((entry) => entry.text === "TEST_FIRST I collect amber kites.").length, 1);
  assert.ok(first.dialogue.some((entry) => entry.text === "ANSWER_TEST_FIRST"));
  assert.ok(first.dialogue.every((entry) => !/Derived recall note|REASONING_NOT_DIALOGUE|PARTIAL_NOT_DIALOGUE|optional moment|INTERNAL_BAD_PERSONA/.test(entry.text)));
  assert.ok(first.dialogue.every((entry) => !entry.conversation.startsWith("session-companion-internal-")));
  report.push({ case: "normal, new Session, tools, autonomous and tool-requested notes, expressive activity, cancellation",
    dialogue: first.dialogue.length, notes: first.notes.length, nativeProvenanceMatched: provenance.length });

  let imageBlocked = false;
  const restarted = await withHost(persistent, false, "speak", async (native) => {
    const session = await native.create();
    await native.talk(session, "TEST_RESTART Earlier we discussed amber kites.");
    const request = native.entries.find((entry) => entry.label === "TEST_RESTART");
    assert.equal(request.persona, 2);
    assert.equal(request.recalled, true);
    await native.observe((entry) => entry.label === "INTERNAL" && entry.guard, "autonomous note while activity is disabled");
    await delay(850);
    assert.ok(!native.entries.some((entry) => entry.label === "ACTIVITY"));
    const requestId = randomUUID();
    const image = "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAK0lEQVR4nO3NsQ0AAAjDsP5/BZ+WJ2CzlDlOJ6/93gEAAAAAAAAAAEDvgAUWKnxbz7z9/gAAAABJRU5ErkJggg==";
    try {
      await native.rpc("session/prompt", { requestId, sessionId: session, mode: "queue",
        content: [{ type: "image", mediaType: "image/png", name: "fixture.png", data: image }],
      });
      assert.equal((await native.settle(session, requestId)).reason, "completed");
    } catch (error) {
      if (error.remote?.details?.reason !== "ATTACHMENT_WRITE_FAILED") throw error;
      const source = join(scratch, "hardlink-source");
      await writeFile(source, "fixture", { flag: "wx" });
      await assert.rejects(link(source, join(scratch, "hardlink-target")), { code: "EPERM" });
      imageBlocked = true;
    }
  });
  assert.equal(restarted.personality.revision, 2);
  assert.equal(restarted.notes.length, 3);
  assert.equal(restarted.dialogue.length, first.dialogue.length + (imageBlocked ? 2 : 3));
  if (!imageBlocked) {
    const imageRecord = restarted.dialogue.find((entry) => entry.role === "user" && !entry.text);
    assert.equal(JSON.parse(imageRecord.attachments)[0].kind, "image");
  }
  report.push({ case: "host and Core restart, module disabled", dialogue: restarted.dialogue.length,
    revision: restarted.personality.revision, imageUpload: imageBlocked ? "blocked: native hard link EPERM" : "passed" });

  const silent = await withHost(join(scratch, "silent"), true, "silence", async (native) => {
    const sessionId = await native.create();
    const ordinary = await native.talk(sessionId, "TEST_FIRST I collect amber kites.");
    await native.observe((entry) => entry.label === "ACTIVITY", "silent activity reached model");
    const end = await native.observe((entry) => entry.type === "end" && entry.sessionId === sessionId && entry.turn > ordinary.turn, "silent activity conclusion");
    assert.equal(end.reason, "completed");
    assert.ok(!native.entries.some((entry) => entry.type === "reply" && entry.turn === end.turn && entry.text));
  });
  assert.deepEqual(silent.dialogue.map((entry) => entry.role), ["user", "assistant"]);
  report.push({ case: "completed silent activity", dialogue: silent.dialogue.length, activityText: 0 });
  const desktopDir = join(scratch, "desktop");
  const receiptPath = join(desktopDir, "extra-module.json");
  const desktop = await withHost(desktopDir, false, "silence", async (native) => {
    const sessionId = await native.create();
    await native.talk(sessionId, "TEST_FIRST I collect amber kites.");
    await native.observe((entry) => entry.label === "EXTRA_MODULE", "static extra module execution");
    const reply = await until(() => readFile(receiptPath, "utf8").then(JSON.parse).catch(() => null), "extra module receives host result");
    assert.equal(reply.status, "completed");
    assert.equal(reply.text, "TEST_MODULE_RECEIPT");
    await native.talk(sessionId, "TEST_PERSONA Update persona.");
    const next = await native.create();
    await native.talk(next, "TEST_NEXT amber kites");
    const model = native.entries.find((entry) => entry.label === "TEST_NEXT");
    assert.equal(model.persona, 2);
    assert.equal(model.recalled, true);
    const cancel = await native.submit(next, "TEST_CANCEL");
    await native.observe((entry) => entry.label === "TEST_CANCEL", "Desktop Host cancel began");
    await delay(150);
    await native.rpc("session/cancel", { sessionId: next });
    assert.equal((await native.settle(next, cancel)).reason, "aborted");
  }, { desktop: true, coreEntry: fileURLToPath(new URL("extra_core.py", import.meta.url)) });
  const receipt = JSON.parse(await readFile(receiptPath, "utf8"));
  assert.throws(() => process.kill(receipt.pid, 0), { code: "ESRCH" });
  assert.ok(desktop.dialogue.some((entry) => entry.text === "TEST_CANCEL"));
  assert.ok(desktop.dialogue.every((entry) => !entry.text.includes("TEST_MODULE_RECEIPT") && !entry.text.includes("PARTIAL_NOT_DIALOGUE")));
  report.push({ case: "official Desktop Host IPC, extra Core module and child teardown", dialogue: desktop.dialogue.length,
    extraModuleReceipt: receipt.text, coreExited: true });
  for (const entry of report) console.log(JSON.stringify(entry));
  console.log("Native DSH Web + Desktop Host protocol verification passed.");
} finally {
  const verified = await realpath(scratch);
  assert.equal(dirname(verified), await realpath(root));
  await rm(verified, { recursive: true, force: true, maxRetries: 4, retryDelay: 150 });
}
