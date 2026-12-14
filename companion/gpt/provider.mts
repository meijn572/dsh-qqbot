import { attributionHeaders, CONTEXT_WINDOW_EXCEEDED_CODE, LlmAdapter, LlmError, resolveRetryPolicy } from "@deepseek-ai/dsh-llm";
import { appendFile } from "node:fs/promises";
import { join } from "node:path";
import { api, catalog, events, provider, requestBody, requestPurpose, usage } from "./responses.mjs";
import { openAccount, tokenError } from "./account.mjs";

export const name = "companion-chatgpt";
export const inject = ["llm"];
const quota = "subscription_sharing_usage_limit_exceeded";
const usagePage = "https://chatgpt.com/settings/usage";
const remedy = {
  [quota]: "ChatGPT plan limit reached. Check " + usagePage + " and restart the Companion host when ready.",
  subscription_sharing_user_not_eligible: "ChatGPT plan usage is unavailable for this account or workspace.",
  subscription_sharing_usage_unavailable: "ChatGPT plan usage could not be checked. Try later.",
  subscription_sharing_unsupported_capability: "ChatGPT plan usage rejected a request capability.",
};
const safeCode = (code: unknown) => typeof code === "string" && /^[a-zA-Z0-9_-]{1,120}$/.test(code) ? code : undefined;

export function createProvider({ account, reviewEffort = "medium", send = (body, options) => fetch(api + "/responses", options),
                                 loadCatalog = async headers => {
                                   const response = await fetch(api + "/models", { headers, redirect: "error",
                                     signal: AbortSignal.timeout(15_000) });
                                   return response;
                                 },
                                 record = async () => {}, timeoutMs = 120_000 }) {
  let models;
  let pausedCode;
  function problem(raw, status?: number, requestId?: string) {
    const code = safeCode(raw?.code) ?? (status === 429 ? "CHATGPT_RATE_LIMIT" : "CHATGPT_REQUEST_FAILED");
    if (code === quota || status === 429) pausedCode = code;
    const instructions = remedy[code] ?? (status === 401 ? "Check the ChatGPT permission or sign in again."
      : status === 403 ? "ChatGPT plan usage is not allowed for this account, workspace, or region."
      : status === 429 ? "ChatGPT rate limit reached. Check " + usagePage + " and restart the Companion host when ready."
      : "ChatGPT Responses request failed.");
    // Never put arbitrary response body text, prompts or credentials in host logs.
    const param = safeCode(raw?.param);
    const detail = [code, param && "field " + param, status && "HTTP " + status, requestId && "request " + requestId].filter(Boolean).join(", ");
    return new LlmError(instructions + " (" + detail + ")", code === "context_length_exceeded"
      ? CONTEXT_WINDOW_EXCEEDED_CODE : code, { status, requestId });
  }
  function headers(accessToken) {
    return { ...attributionHeaders(), authorization: "Bearer " + accessToken, "content-type": "application/json" };
  }
  return new class extends LlmAdapter {
    providerInfo() { return { id: provider, name: "ChatGPT plan (Companion)" }; }
    providerRetryPolicy() { return resolveRetryPolicy({ mode: "normal", maxRetries: 0 }); }
    async listModels() {
      if (!models) {
        const auth = await account();
        const response = await loadCatalog(headers(auth.accessToken));
        if (!response.ok) throw problem((await response.json().catch(() => null))?.error, response.status);
        models = catalog(await response.json());
      }
      return models;
    }
    async resolveModel(_provider, id) {
      const model = (await this.listModels()).find(entry => entry.id === id);
      if (!model) throw new LlmError("This model is not listed for the selected ChatGPT plan.", "UNKNOWN_MODEL");
      return model;
    }
    async *stream(request) {
      if (pausedCode) throw problem({ code: pausedCode }, 429);
      const deadline = AbortSignal.timeout(timeoutMs);
      const signal = request.signal ? AbortSignal.any([request.signal, deadline]) : deadline;
      const model = await this.resolveModel(provider, request.model);
      let auth;
      try { auth = await account(); }
      catch (error) { throw new LlmError(tokenError(error), "CHATGPT_AUTH_REQUIRED"); }
      signal.throwIfAborted();
      if (pausedCode) throw problem({ code: pausedCode }, 429);
      const body = requestBody(request, model, auth.accountId, reviewEffort);
      let requestId;
      let outcome = "transport";
      let tokens;
      try {
        const response = await send(body, {
          method: "POST", headers: headers(auth.accessToken), body: JSON.stringify(body),
          redirect: "error", signal,
        }, request);
        requestId = safeCode(response.headers.get("x-request-id"));
        if (!response.ok) throw problem((await response.json().catch(() => null))?.error, response.status, requestId);
        const streamed = new Set();
        for await (const event of events(response)) {
          signal.throwIfAborted();
          if (event.type === "response.output_text.delta" || event.type === "response.refusal.delta") {
            streamed.add(event.output_index);
            yield { type: "text-delta", index: event.output_index * 2, text: event.delta };
          } else if (event.type === "response.reasoning_summary_text.delta" || event.type === "response.reasoning_text.delta") {
            yield { type: "reasoning-delta", index: event.output_index * 2 + 1, text: event.delta };
          } else if (["response.failed", "response.incomplete", "error"].includes(event.type)) {
            tokens = usage(event.response?.usage);
            if (tokens) yield { type: "usage", usage: tokens };
            if (event.response?.incomplete_details?.reason === "max_output_tokens") {
              outcome = "max-tokens";
              yield { type: "finish", reason: { kind: "max-tokens" } };
              return;
            }
            throw problem(event.response?.error ?? event, undefined, requestId);
          } else if (event.type === "response.completed") {
            // Only release tool calls after a successful terminal event. Failed
            // or truncated streams cannot cause durable writes.
            const responseItems = event.response.output;
            const calls = responseItems.filter(item => item.type === "function_call");
            const offered = new Set(request.tools?.map(tool => tool.name));
            if (calls.some(call => !offered.has(call.name) || !/^[\w-]{1,64}$/.test(call.call_id) ||
                (call.namespace !== undefined && call.namespace !== "companion")) ||
                calls.some(call => typeof call.arguments !== "string") ||
                new Set(calls.map(call => call.call_id)).size !== calls.length) {
              throw new LlmError("ChatGPT returned an invalid or unavailable function call.", "CHATGPT_INVALID_TOOL_CALL");
            }
            for (const [index, item] of responseItems.entries()) {
              if (item.type !== "message" || streamed.has(index)) continue;
              const text = item.content.map(part => part.text ?? part.refusal ?? "").join("");
              if (text) yield { type: "text-delta", index: index * 2, text };
            }
            for (const [index, call] of calls.entries()) {
              yield { type: "tool-call-delta", index: responseItems.length * 2 + index,
                id: call.call_id, name: call.name, argumentsDelta: call.arguments };
            }
            tokens = usage(event.response.usage);
            if (tokens) yield { type: "usage", usage: tokens };
            const replay = responseItems.flatMap(item => {
              if (item.type === "reasoning") return item.encrypted_content && item.id
                ? [{ type: "reasoning", id: item.id, summary: item.summary ?? [], encrypted_content: item.encrypted_content }] : [];
              if (item.type === "function_call") {
                const { type, id, call_id, name, arguments: args, namespace } = item;
                return [{ type, call_id, name, arguments: args,
                  ...(id ? { id } : {}), ...(namespace ? { namespace } : {}) }];
              }
              if (item.type === "message") return [{ role: "assistant", content: item.content.map(part => part.text ?? part.refusal ?? "").join("") }];
              return [];
            });
            outcome = "completed";
            yield { type: "finish", reason: { kind: calls.length ? "tool-calls" : "stop" },
              replayState: { response: { format: "companion-openai-responses", account: auth.accountId, output: replay } } };
            return;
          }
        }
        throw new LlmError("ChatGPT stream ended before response.completed.", "CHATGPT_INCOMPLETE_STREAM");
      } catch (error) {
        if (request.signal?.aborted) {
          outcome = "aborted";
          throw request.signal.reason;
        }
        if (deadline.aborted) {
          outcome = "timeout";
          throw new LlmError("ChatGPT request timed out.", "CHATGPT_TIMEOUT");
        }
        if (error instanceof LlmError) {
          outcome = error.code;
          throw error;
        }
        throw new LlmError("ChatGPT connection or response stream failed.", "CHATGPT_TRANSPORT");
      } finally {
        await record({ time: new Date().toISOString(), model: request.model, session: request.sessionId,
          purpose: requestPurpose(request), effort: body.reasoning?.effort, outcome, tokens, requestId });
      }
    }
  };
}

export function apply(ctx, config) {
  const account = openAccount(config.accountDir);
  ctx.llm.registerAdapter([provider], createProvider({
    account, reviewEffort: config.reviewEffort,
    async record(row) {
      try { await appendFile(join(config.accountDir, "usage.jsonl"), JSON.stringify(row) + "\n", { mode: 0o600 }); }
      catch { ctx.logger.warn("Could not append Companion ChatGPT usage."); }
    },
  }));
}
