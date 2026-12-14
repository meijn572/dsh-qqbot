import assert from "node:assert/strict";
import { createHash, generateKeyPairSync, sign } from "node:crypto";
import { mkdtemp, readFile, readdir, rm, rmdir } from "node:fs/promises";
import { resolve, join, sep } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { openAccount, readAccount, signedIdentity, signIn, signOut, tokenRecord } from "../gpt/account.mjs";
import { catalog, events, requestBody } from "../gpt/responses.mjs";

const oidc = "https://auth.openai.com";
const scopes = ["openid", "resource.invoke", "chatgpt.tokens.use.direct"];
const token = {
  access_token: "fake", refresh_token: "rotated", expires_in: 3600, token_type: "Bearer",
};
const registration = { clientId: "fixture-client", subject: "fixture-owner", refreshToken: "prior",
  scopes, expiresAt: 1, idToken: "original" };

test("bind the ID token to the issuer, issued client, nonce, expiry and signing key", () => {
  const { publicKey, privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const jwks = { keys: [{ ...publicKey.export({ format: "jwk" }), kid: "fixture" }] };
  const encode = v => Buffer.from(JSON.stringify(v)).toString("base64url");
  const header = encode({ alg: "RS256", kid: "fixture" });
  const payload = encode({ iss: oidc, aud: "fixture-client", nonce: "one-attempt", sub: "fixture-owner", exp: 5000 });
  const signature = sign("RSA-SHA256", Buffer.from(header + "." + payload), privateKey).toString("base64url");
  const jwt = [header, payload, signature].join(".");
  assert.equal(signedIdentity(jwt, jwks, "fixture-client", "one-attempt", 100).subject, "fixture-owner");
  assert.throws(() => signedIdentity(jwt, jwks, "other", "one-attempt", 100));
  assert.throws(() => signedIdentity(jwt, jwks, "fixture-client", "reused", 100));
  assert.throws(() => signedIdentity(jwt, jwks, "fixture-client", "one-attempt", 6000));
  assert.throws(() => signedIdentity([header, payload, "bad"].join("."), jwks, "fixture-client", "one-attempt", 100));
});

test("serialize refresh and persist the replacement, then reuse it", async () => {
  let current = registration;
  let count = 0;
  const access = openAccount("mock", {
    read: async () => current,
    write: async (_, v) => { current = v; },
    now: () => 1000,
    request: async (url, options) => {
      assert.equal(url, oidc + "/api/accounts/oauth/token");
      assert.equal(options.body.get("client_id"), current.clientId);
      assert.equal(options.body.get("refresh_token"), "prior");
      assert.equal(options.redirect, "error");
      assert.equal(options.body.get("resource"), "https://api.openai.com/v1");
      count++;
      return Response.json({ ...token, id_token: "unvalidated-refresh" });
    },
  });
  const [a, b] = await Promise.all([access(), access()]);
  assert.deepEqual(a, b);
  assert.equal((await access()).accessToken, token.access_token);
  assert.equal(current.refreshToken, "rotated");
  assert.equal(current.idToken, "original");
  assert.equal(count, 1);
});

test("keep registration on terminal refresh error and preserve credentials on transient error", async () => {
  let current = registration;
  let terminal = false;
  const access = openAccount("mock", {
    read: async () => current,
    write: async (_, v) => { current = v; },
    now: () => 1000,
    request: async () => Response.json({ error: terminal ? "invalid_grant" : "server_error" },
      { status: terminal ? 400 : 503 }),
  });
  await assert.rejects(access(), /server_error/);
  assert.equal(current.refreshToken, "prior");
  terminal = true;
  await assert.rejects(access(), /expired or was revoked/);
  assert.equal(current.clientId, registration.clientId);
  assert.equal(current.refreshToken, undefined);
  assert.throws(() => tokenRecord({ ...token, expires_in: 0 }), /incomplete/);
});

test("consent without both usage scopes cannot trigger refresh", async () => {
  const access = openAccount("mock", {
    read: async () => ({ ...registration, scopes: ["openid"] }),
    request: async () => assert.fail("must not contact OpenAI"),
  });
  await assert.rejects(access(), /needs permission/);
});

test("preview request shape, budget selection, and exact material after switching provider", () => {
  const [model] = catalog({ models: [{ slug: "visible", visibility: "list",
    supported_reasoning_levels: [{ effort: "medium" }, { effort: "low" }] }, { slug: "hidden" }] });
  const message = (role, text, source = {}) => ({ role, source, content: [{ type: "text", text }] });
  const payload = "完整材料\n" + "✉".repeat(4000);
  const options = { model: model.id, sessionId: "test", maxTokens: 12, temperature: 0.5,
    messages: [
      message("system", "developer instructions"),
      message("user", "hello", { kind: "user" }),
      { role: "assistant", source: { provider: "deepseek", model: "deepseek-flash" },
        content: [{ type: "tool-call", id: "deepseek:123", name: "original_read", arguments: "{}" }] },
      message("tool", payload, { callId: "deepseek:123" }),
    ],
    tools: [{ name: "original_read", description: "Read", parameters: { type: "object" } }],
  };
  const body = requestBody(options, model, "test", "medium");
  assert.equal(body.input[0].role, "developer");
  assert.equal(body.input[2].call_id, body.input[3].call_id);
  assert.equal(body.input[3].output, payload);
  assert.equal(body.tools[0].type, "namespace");
  assert.equal(body.reasoning.effort, "low");
  assert.equal(body.max_output_tokens, undefined);
  assert.equal(body.temperature, undefined);
  const review = { ...options, tools: [{ name: "review_confirm", parameters: { type: "object" } }] };
  assert.equal(requestBody(review, model, "test", "medium").reasoning.effort, "medium");
  assert.equal(requestBody(review, model, "test", "low").reasoning.effort, "low");
  assert.equal(requestBody({ ...review, purpose: "compaction" }, model, "test", "medium").reasoning.effort, "low");
});

test("parse fragmented SSE and UTF-8 without dropping text or terminal events", async () => {
  const encoder = new TextEncoder();
  const wire = encoder.encode(': comment\r\ndata: {"type":"response.output_text.delta",\r\ndata: "delta":"你好"}\r\n\r\n' +
    'data: {"type":"response.completed"}\n\n');
  const stream = new ReadableStream({ start(controller) {
    for (let i = 0; i < wire.length; i += 3) controller.enqueue(wire.slice(i, i + 3));
    controller.close();
  } });
  const output = [];
  for await (const event of events(new Response(stream, { headers: { "content-type": "text/event-stream" } }))) output.push(event);
  assert.deepEqual(output, [{ type: "response.output_text.delta", delta: "你好" }, { type: "response.completed" }]);
});

test("official loopback registration, DPAPI persistence, reauthorization and sign-out", {
  skip: process.platform !== "win32",
}, async () => {
  const root = resolve(fileURLToPath(new URL("../", import.meta.url)));
  const dir = await mkdtemp(join(root, ".verify-gpt-account-"));
  const pair = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const jwk = { ...pair.publicKey.export({ format: "jwk" }), kid: "fixture" };
  const encode = value => Buffer.from(JSON.stringify(value)).toString("base64url");
  let url, hostId, browser;
  const request = async (address, options) => {
    const path = new URL(address).pathname;
    switch (path) {
      case "/.well-known/openid-configuration":
        return Response.json({ jwks_uri: oidc + "/jwks", revocation_endpoint: oidc + "/revoke" });
      case "/jwks":
        return Response.json({ keys: [jwk] });
      case "/revoke":
        assert.equal(options.body.get("token"), "rotated");
        assert.equal(options.body.get("client_id"), "fixture-client");
        return new Response("");
      case "/api/accounts/oauth/token": {
        assert.equal(options.body.get("client_id"), "fixture-client");
        assert.equal(options.body.get("resource"), "https://api.openai.com/v1");
        assert.equal(options.body.get("redirect_uri"), url.searchParams.get("redirect_uri"));
        assert.equal(createHash("sha256").update(options.body.get("code_verifier")).digest("base64url"),
          url.searchParams.get("code_challenge"));
        const unsigned = encode({ alg: "RS256", kid: "fixture" }) + "." + encode({ iss: oidc,
          aud: "fixture-client", nonce: url.searchParams.get("nonce"), sub: "fixture-owner",
          exp: Math.floor(Date.now() / 1000) + 600 });
        return Response.json({ ...token, scope: scopes.join(" "), id_token: unsigned + "." +
          sign("RSA-SHA256", Buffer.from(unsigned), pair.privateKey).toString("base64url") });
      }
      default: assert.fail("unexpected simulated authority endpoint");
    }
  };
  async function authorize(existing) {
    const signed = await signIn(dir, raw => {
      url = new URL(raw);
      browser = (async () => {
        assert.equal(url.origin, oidc);
        assert.equal(url.searchParams.get("client_id"), existing ? "fixture-client" : "dynamic_agent_client");
        const callback = new URL(url.searchParams.get("redirect_uri"));
        assert.equal(callback.hostname, "127.0.0.1");
        assert.equal((await fetch(callback)).status, 400);
        callback.searchParams.set("state", url.searchParams.get("state"));
        callback.searchParams.set("code", "fixture-code");
        if (!existing) callback.searchParams.set("client_id", "fixture-client");
        assert.equal((await fetch(callback)).status, 200);
      })();
    }, { request });
    await browser;
    assert.equal(signed.permitted, true);
    const latestHost = url.searchParams.get("ext_agent_host_id");
    if (hostId) assert.equal(latestHost, hostId);
    hostId = latestHost;
  }
  try {
    await authorize(false);
    assert.equal((await readAccount(dir)).accessToken, "fake");
    const files = await readdir(dir);
    assert.deepEqual(files.sort(), ["account.dpapi", "host-id"]);
    assert.ok(!(await readFile(join(dir, "account.dpapi"))).includes(Buffer.from('"accessToken"')));
    await authorize(true);
    assert.equal(await signOut(dir, request), true);
    const saved = await readAccount(dir);
    assert.equal(saved.accessToken, undefined);
    assert.equal(saved.clientId, "fixture-client");
  } finally {
    // Only remove the new mkdtemp directory, whose direct children we created.
    assert.ok(dir.startsWith(root + sep + ".verify-gpt-account-"));
    for (const file of await readdir(dir)) await rm(join(dir, file), { force: true });
    await rmdir(dir);
  }
});
