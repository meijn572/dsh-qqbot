import { createHash, createPublicKey, randomBytes, randomUUID, timingSafeEqual, verify } from "node:crypto";
import { execFile } from "node:child_process";
import { createServer } from "node:http";
import { mkdir, readFile, rename, unlink, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { api } from "./responses.mjs";

const issuer = "https://auth.openai.com";
const exchangeUrl = issuer + "/api/accounts/oauth/token";
const scope = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct";
const hasPlanPermission = scopes => scopes?.includes("chatgpt.tokens.use.direct") && scopes.includes("resource.invoke");
const refreshInvalid = new Set(["invalid_grant", "invalid_refresh_token", "token_expired",
  "refresh_token_expired", "refresh_token_invalidated", "refresh_token_reused"]);
const random = () => randomBytes(32).toString("base64url");
const same = (left, right) => typeof right === "string" && left.length === right.length &&
  Buffer.byteLength(left) === Buffer.byteLength(right) && timingSafeEqual(Buffer.from(left), Buffer.from(right));

export class AccountError extends Error {
  constructor(message, code) {
    super(message);
    this.code = code;
  }
}

export function tokenError(error) {
  return error instanceof AccountError ? error.message : "ChatGPT credentials unavailable. Run the Companion sign-in command.";
}

// The credential record is encrypted for the current Windows user. Secrets go
// through the child's stdin, never arguments, the environment, or browser storage.
async function protect(value, decrypt = false) {
  if (process.platform !== "win32") throw new AccountError("ChatGPT credential storage requires Windows.");
  const operation = decrypt ? "Unprotect" : "Protect";
  const script = "$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Security; " +
    "$bytes=[Convert]::FromBase64String([Console]::In.ReadToEnd()); " +
    "$result=[Security.Cryptography.ProtectedData]::" + operation +
    "($bytes,$null,[Security.Cryptography.DataProtectionScope]::CurrentUser); " +
    "[Console]::Out.Write([Convert]::ToBase64String($result))";
  return await new Promise((resolve, reject) => {
    const child = execFile("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", script],
      { windowsHide: true, timeout: 10000, encoding: "utf8" }, (error, out) => {
        if (error) reject(new AccountError("Could not access Windows-protected ChatGPT credentials."));
        else resolve(Buffer.from(out, "base64"));
      });
    child.stdin.on("error", () => {});
    child.stdin.end(value.toString("base64"));
  });
}

const recordPath = dir => join(dir, "account.dpapi");
export async function readAccount(dir) {
  const contents = await readFile(recordPath(dir)).catch(error => {
    if (error.code !== "ENOENT") throw error;
  });
  return contents && JSON.parse((await protect(contents, true)).toString("utf8"));
}

async function writeAccount(dir, record) {
  const encrypted = await protect(Buffer.from(JSON.stringify(record)));
  const temp = join(dir, "account-" + randomUUID() + ".tmp");
  try {
    await writeFile(temp, encrypted, { flag: "wx", mode: 0o600 });
    await rename(temp, recordPath(dir));
  } finally {
    await unlink(temp).catch(() => {});
  }
}

async function form(url, fields, request = fetch) {
  const response = await request(url, { method: "POST", body: new URLSearchParams(fields),
    signal: AbortSignal.timeout(20_000), redirect: "error" });
  if (response.ok) return response.status === 204 || response.headers.get("content-length") === "0" ? {} :
    JSON.parse(await response.text() || "{}");
  const body = await response.json().catch(() => ({}));
  const code = typeof body.error === "string" && /^[a-z_]{1,70}$/.test(body.error) ? body.error : "oauth_failed";
  throw new AccountError("ChatGPT authorization failed (" + response.status + ", " + code + ").", code);
}

export function tokenRecord(result, prior = {}, now = Date.now()) {
  if (typeof result.access_token !== "string" || !result.access_token ||
      typeof result.expires_in !== "number" || !Number.isFinite(result.expires_in) || result.expires_in <= 0 ||
      typeof result.token_type !== "string" || result.token_type.toLowerCase() !== "bearer" ||
      (result.refresh_token !== undefined && (typeof result.refresh_token !== "string" || !result.refresh_token)) ||
      (result.scope !== undefined && typeof result.scope !== "string")) {
    throw new AccountError("ChatGPT returned an incomplete authorization response.");
  }
  const granted = result.scope === undefined ? prior.scopes : result.scope.split(/\s+/);
  return {
    ...prior, accessToken: result.access_token, refreshToken: result.refresh_token ?? prior.refreshToken,
    scopes: granted ?? [], expiresAt: now + result.expires_in * 1000,
    idToken: result.id_token ?? prior.idToken,
  };
}

export function signedIdentity(jwt, jwks, clientId, nonce, now = Math.floor(Date.now() / 1000)) {
  if (typeof jwt !== "string") throw new AccountError("Missing ChatGPT ID token.");
  const parts = jwt.split(".");
  if (parts.length !== 3) throw new AccountError("Invalid ChatGPT ID token.");
  const [header, payload] = parts.slice(0, 2).map(part => JSON.parse(Buffer.from(part, "base64url")));
  const key = jwks.keys.find(k => k.kid === header.kid && k.kty === "RSA" && (!k.use || k.use === "sig"));
  if (header.alg !== "RS256" || !key || !verify("RSA-SHA256", Buffer.from(parts.slice(0, 2).join(".")),
      createPublicKey({ key, format: "jwk" }), Buffer.from(parts[2], "base64url")) ||
      payload.iss !== issuer || payload.aud !== clientId || !same(nonce, payload.nonce) ||
      typeof payload.sub !== "string" || !payload.sub || !Number.isFinite(payload.exp) || payload.exp <= now) {
    throw new AccountError("ChatGPT ID token validation failed.");
  }
  return { subject: payload.sub, email: typeof payload.email === "string" ? payload.email : undefined };
}

function withoutTokens(record) {
  const { accessToken, refreshToken, idToken, expiresAt, scopes, ...registration } = record;
  return registration;
}

export function openAccount(dir, { read = readAccount, write = writeAccount, request = fetch, now = Date.now } = {}) {
  let saved;
  let pending;
  async function load() {
    saved ??= await read(dir);
    if (!hasPlanPermission(saved?.scopes) || !saved.refreshToken) {
      throw new AccountError("Companion needs permission to use your ChatGPT plan. Run the sign-in command.");
    }
    if (!saved.accessToken || saved.expiresAt <= now() + 60_000) {
      let result;
      try {
        result = await form(exchangeUrl, { grant_type: "refresh_token", client_id: saved.clientId,
          refresh_token: saved.refreshToken, resource: api }, request);
      } catch (error) {
        if (!refreshInvalid.has(error.code)) throw error;
        saved = withoutTokens(saved);
        await write(dir, saved);
        throw new AccountError("ChatGPT authorization expired or was revoked. Sign in again.");
      }
      const next = tokenRecord(result, saved, now());
      // Refresh responses need not repeat identity. Never retain a replacement
      // identity token as a login hint without a matching OAuth nonce.
      next.idToken = saved.idToken;
      await write(dir, next);
      saved = next;
    }
    if (!hasPlanPermission(saved.scopes) || !saved.accessToken || !(saved.expiresAt > now())) {
      throw new AccountError("ChatGPT did not grant active plan usage for this authorization.");
    }
    return { accessToken: saved.accessToken, accountId: saved.clientId };
  }
  return () => pending ??= load().finally(() => { pending = undefined; });
}

function authorizationAttempt(saved, hostId, consent, announce) {
  const state = random(), nonce = random(), verifier = random();
  return new Promise((resolve, reject) => {
    let redirect;
    const end = (res, status, message) => {
      res.writeHead(status, { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store", connection: "close",
        "referrer-policy": "no-referrer" }).end(message);
    };
    const server = createServer((req, res) => {
      const result = new URL(req.url, redirect);
      if (req.method !== "GET" || result.pathname !== "/auth/callback" ||
          !same(state, result.searchParams.get("state"))) {
        end(res, 400, "Invalid Companion sign-in callback.");
        return;
      }
      const { searchParams: p } = result;
      const clientId = p.get("client_id") ?? saved?.clientId;
      const code = p.get("code");
      if (p.has("error") || !code || !clientId || clientId === "dynamic_agent_client" ||
          (saved && clientId !== saved.clientId)) {
        end(res, 400, "Companion sign-in was declined or incomplete.");
        finish(new AccountError("ChatGPT authorization was declined or incomplete."));
        return;
      }
      end(res, 200, "Companion received the authorization. Check its terminal for the result.");
      finish(null, { code, clientId, nonce, verifier, redirect });
    });
    function finish(error, result) {
      clearTimeout(timer);
      server.close();
      if (error) server.closeAllConnections();
      if (error) reject(error);
      else resolve(result);
    }
    const timer = setTimeout(() => finish(new AccountError("ChatGPT sign-in timed out.")), 180_000);
    server.once("error", error => finish(error));
    server.listen(0, "127.0.0.1", () => {
      redirect = "http://127.0.0.1:" + server.address().port + "/auth/callback";
      const url = new URL(issuer + "/api/accounts/authorize");
      url.search = new URLSearchParams({
        client_id: saved?.clientId ?? "dynamic_agent_client",
        ...(!saved ? { agent_name_hint: "Companion" } : {}),
        ...(consent ? { prompt: "consent" } : {}),
        ext_agent_host_id: hostId, response_type: "code", redirect_uri: redirect,
        scope, resource: api, state, nonce,
        code_challenge_method: "S256", code_challenge: createHash("sha256").update(verifier).digest("base64url"),
      });
      // The URL only carries one-shot public OAuth parameters. Keep tokens out
      // of the terminal by omitting the optional id_token_hint.
      announce(url.href);
    });
  });
}

async function metadata(request) {
  const response = await request(issuer + "/.well-known/openid-configuration",
    { redirect: "error", signal: AbortSignal.timeout(15_000) });
  if (!response.ok) throw new AccountError("Could not load OpenAI authorization metadata.");
  return response.json();
}
function authorityUrl(value) {
  const url = new URL(value);
  if (url.origin !== issuer || url.username || url.password) throw new AccountError("Invalid OpenAI authorization endpoint.");
  return url;
}

export async function signIn(dir, announce, { consent = false, request = fetch } = {}) {
  await mkdir(dir, { recursive: true, mode: 0o700 });
  const saved = await readAccount(dir);
  const hostPath = join(dir, "host-id");
  await writeFile(hostPath, "urn:uuid:" + randomUUID(), { flag: "wx", mode: 0o600 }).catch(error => {
    if (error.code !== "EEXIST") throw error;
  });
  const hostId = await readFile(hostPath, "utf8");
  const attempt = await authorizationAttempt(saved, hostId, consent, announce);
  const result = await form(exchangeUrl, { grant_type: "authorization_code", client_id: attempt.clientId,
    code: attempt.code, code_verifier: attempt.verifier, redirect_uri: attempt.redirect, resource: api }, request);
  const oidc = await metadata(request);
  const jwks = await request(authorityUrl(oidc.jwks_uri), { redirect: "error", signal: AbortSignal.timeout(15000) });
  if (!jwks.ok) throw new AccountError("Could not verify the ChatGPT identity.");
  const identity = signedIdentity(result.id_token, await jwks.json(), attempt.clientId, attempt.nonce);
  if (saved && saved.subject !== identity.subject) throw new AccountError("ChatGPT account differs from this saved registration.");
  const record = tokenRecord(result, { ...identity, clientId: attempt.clientId });
  await writeAccount(dir, record);
  return { email: identity.email, permitted: hasPlanPermission(record.scopes) &&
    Boolean(record.accessToken && record.refreshToken && record.expiresAt > Date.now()) };
}

export async function signOut(dir, request = fetch) {
  const saved = await readAccount(dir);
  if (!saved?.refreshToken) return true;
  let revoked = false;
  try {
    const oidc = await metadata(request);
    await form(authorityUrl(oidc.revocation_endpoint), { token: saved.refreshToken,
      token_type_hint: "refresh_token", client_id: saved.clientId }, request);
    revoked = true;
  } catch { /* The owner can also revoke from ChatGPT settings. */ }
  await writeAccount(dir, withoutTokens(saved));
  return revoked;
}
