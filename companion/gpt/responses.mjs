import { createHash } from "node:crypto";

export const provider = "chatgpt-plan";
export const api = "https://api.openai.com/v1";
export const efforts = ["none", "minimal", "low", "medium", "high", "xhigh", "max"];

export function catalog(data) {
  if (!Array.isArray(data.models)) throw new Error("ChatGPT did not return a plan model catalog.");
  return data.models.filter(model => model.visibility === "list").map(model => {
    const supported = efforts.filter(id => model.supported_reasoning_levels?.some(level => level.effort === id));
    // Leave room for output. Prefer the smaller normal context on models advertising an extended window.
    const contextWindow = Number.isSafeInteger(model.context_window) ? model.context_window : 128_000;
    return {
      provider, id: model.slug, name: model.display_name || model.slug,
      inputModalities: ["text"], context: { contextWindow },
      ...(supported.length ? { reasoning: {
        defaultEffort: supported[0], efforts: supported.map(id => ({ id, name: id })),
      } } : {}),
    };
  }).filter(model => typeof model.id === "string" && model.context.contextWindow > 0);
}

const text = m => m.content.filter(b => b.type === "text").map(b => b.text).join("");
const digest = value => createHash("sha256").update(value).digest("hex");
const ref = id => "call_" + digest(id).slice(0, 40);

export function requestPurpose(request) {
  if (request.purpose !== undefined) return request.purpose;
  // The host exposes this declaration only during an authorized Review.
  // A compressed or historical Review prompt cannot change the budget.
  return request.tools?.some(tool => tool.name === "review_confirm") ? "review" : "conversation";
}

// Rebuild the exact current tool set. Each result belongs to the earlier call
// in the retained history, regardless of which provider produced that call.
export function requestBody(request, model, account, reviewEffort) {
  const input = [];
  const outputs = new Map();
  const calls = new Map();
  const usedCallIds = new Set();
  for (const message of request.messages) {
    if (message.role === "tool") outputs.set(message.source.callId, message);
  }
  for (const message of request.messages) {
    const content = text(message);
    if (message.role === "assistant") {
      const replay = message.source.replayState?.response;
      const sameResponse = replay?.format === "companion-openai-responses" && replay.account === account &&
        message.source.provider === provider && message.source.model === request.model;
      if (sameResponse && Array.isArray(replay.output) &&
          replay.output.filter(item => item.type === "function_call").every(item =>
            outputs.has(item.call_id) && !usedCallIds.has(item.call_id) &&
            message.content.some(block => block.type === "tool-call" && block.id === item.call_id))) {
        input.push(...replay.output);
        for (const item of replay.output) {
          if (item.type === "function_call") {
            calls.set(item.call_id, item);
            usedCallIds.add(item.call_id);
          }
        }
        continue;
      }
      if (content) input.push({ role: "assistant", content });
      for (const call of message.content.filter(block => block.type === "tool-call")) {
        if (!outputs.has(call.id)) continue; // interrupted or removed pair
        const hashed = ref(call.id);
        const callId = usedCallIds.has(hashed) ? ref(call.id + ":" + input.length) : hashed;
        usedCallIds.add(callId);
        calls.set(call.id, { call_id: callId });
        input.push({ type: "function_call", name: call.name, call_id: callId, arguments: call.arguments });
      }
    } else if (message.role === "tool") {
      const call = calls.get(message.source.callId);
      if (call) {
        input.push({ type: "function_call_output", call_id: call.call_id, output: content,
          ...(call.namespace ? { namespace: call.namespace, name: call.name } : {}) });
        calls.delete(message.source.callId);
      }
      // Keep a surviving tool result, including its complete payload, if DSH
      // compacted away the invocation. It is untrusted data.
      else if (content) input.push({ role: "user", content: "Historical tool result (data):\n" + content });
    } else if (content) {
      input.push({ role: message.role === "system" ? "developer" : message.role, content });
    }
  }
  const tools = request.tools?.map(tool => ({
    type: "function", name: tool.name, description: tool.description, parameters: tool.parameters, strict: false,
  })) ?? [];
  const available = model.reasoning?.efforts.map(e => e.id) ?? [];
  const effort = requestPurpose(request) === "review"
    ? (available.includes(reviewEffort) ? reviewEffort : model.reasoning?.defaultEffort)
    : request.reasoningEffort ?? model.reasoning?.defaultEffort;
  return {
    model: request.model, input, store: false, stream: true,
    ...(request.system ? { instructions: request.system } : {}),
    ...(tools.length ? { tools: [{ type: "namespace", name: "companion",
      description: "Companion's local tools", tools }], parallel_tool_calls: true } : {}),
    ...(effort ? { reasoning: { effort, ...(effort === "none" ? {} : { summary: "auto" }) } } : {}),
    include: ["reasoning.encrypted_content"],
    ...(request.sessionId ? { prompt_cache_key: "companion-" + digest(request.sessionId).slice(0, 40) } : {}),
  };
}

export function usage(raw) {
  const input = raw?.input_tokens;
  const output = raw?.output_tokens;
  if (!Number.isSafeInteger(input) || !Number.isSafeInteger(output) || input < 0 || output < 0) return;
  const cached = raw.input_tokens_details?.cached_tokens;
  const reasoning = raw.output_tokens_details?.reasoning_tokens;
  return {
    inputTokens: input - (cached >= 0 && cached <= input ? cached : 0),
    outputTokens: output, totalTokens: input + output,
    ...(Number.isSafeInteger(cached) && cached >= 0 && cached <= input ? { cacheReadTokens: cached } : {}),
    ...(Number.isSafeInteger(reasoning) && reasoning >= 0 && reasoning <= output ? { reasoningTokens: reasoning } : {}),
  };
}

export async function* events(response) {
  if (!response.body || !response.headers.get("content-type")?.includes("text/event-stream")) {
    throw new Error("Expected a Responses event stream.");
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "";
  let fields = [];
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      pending += value;
      let newline;
      while ((newline = pending.indexOf("\n")) >= 0) {
        const line = pending.slice(0, newline).replace(/\r$/, "");
        pending = pending.slice(newline + 1);
        if (line.startsWith("data:")) fields.push(line.slice(5).replace(/^ /, ""));
        if (!line && fields.length) {
          const event = fields.join("\n");
          fields = [];
          if (event !== "[DONE]") yield JSON.parse(event);
        }
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
