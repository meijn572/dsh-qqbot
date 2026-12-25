import { createInterface } from "node:readline";
import { dirname } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import type { Context } from "@deepseek-ai/cordis";
import type {} from "@deepseek-ai/dsh-subprocess";

type Pending = { resolve: (value: unknown) => void; reject: (error: Error) => void; timeout: NodeJS.Timeout };

export class CoreTimeout extends Error {}

export interface CoreConfig {
  python: string;
  corePath: string;
  database: string;
  subject: string;
  initialPersona: string;
  initialProfile: string;
  trustedOwnerProfile: boolean;
  coreArgs: string[];
  enableNativeReview: boolean;
  trial: boolean;
  reviewTimeoutMs: number;
  recallNodes: number;
  recallEvents: number;
  recallGraph: number;
  originalBudget: number;
  originalCandidateLimit: number;
  originalTokenCap: number;
}

export interface RunRequest {
  id: string;
  kind: "followup" | "internal";
  prompt: string;
  delaySeconds: number;
}

interface CoreReply<Result> {
  result: Result;
  runs: RunRequest[];
}

export async function startCore(ctx: Context, config: CoreConfig) {
  const executable = await ctx.subprocess.resolveExecutable(config.python, process.env);
  const args = [
    "-B", "-u", config.corePath, "--database=" + config.database,
    "--subject=" + config.subject, "--initial-persona=" + config.initialPersona,
    "--initial-profile=" + config.initialProfile, ...config.coreArgs,
  ];
  const child = ctx.subprocess.spawn({
    argv: [executable, ...args],
    cwd: dirname(config.corePath),
    stdio: { stdin: "pipe", stdout: "pipe", stderr: { maxBytes: 4096 } },
    graceMs: 1000,
  });
  if (!child.stdin || !child.stdout) {
    child.terminate();
    throw new Error("Core pipes are unavailable");
  }
  const input = child.stdin;
  const lines = createInterface({ input: child.stdout });
  const pending = new Map<number, Pending>();
  const ready = Promise.withResolvers<void>();
  let count = 0;
  let failure: Error | undefined;

  function fail(error: Error) {
    failure ??= error;
    ready.reject(error);
    for (const request of pending.values()) {
      clearTimeout(request.timeout);
      request.reject(error);
    }
    pending.clear();
  }

  lines.on("line", (line) => {
    try {
      const reply = JSON.parse(line);
      if (reply.ready === true) {
        if (reply.version !== 4) fail(new Error("Companion requires Core protocol 4. Update Adapter and Core together."));
        else ready.resolve();
        return;
      }
      const request = pending.get(reply.id);
      if (!request) return;
      pending.delete(reply.id);
      clearTimeout(request.timeout);
      if (typeof reply.error === "string") request.reject(new Error(reply.error));
      else request.resolve({ result: reply.result, runs: reply.runs ?? [] });
    } catch {
      fail(new Error("Core emitted invalid protocol data"));
      child.terminate();
    }
  });
  input.on("error", fail);
  child.done.then(
    (outcome) => fail(new Error("Core exited with code " + outcome.exitCode)),
    () => fail(new Error("Core process failed to start or stopped unexpectedly")),
  );

  async function close() {
    input.end();
    const stopped = await Promise.race([child.done.then(() => true, () => true), delay(1500, false, { ref: false })]);
    if (!stopped) child.terminate();
    if (!await child.waitForExit(AbortSignal.timeout(3000))) {
      ctx.logger.warn("Companion Core process did not stop before teardown deadline");
    }
    lines.close();
  }

  const startupTimeout = setTimeout(() => fail(new Error("Core readiness timed out")), 8000).unref();
  try {
    await ready.promise;
  } catch (error) {
    await close();
    throw error;
  } finally {
    clearTimeout(startupTimeout);
  }

  return {
    close,
    request<Result>(method: string, params: object = {}): Promise<CoreReply<Result>> {
      if (failure) return Promise.reject(failure);
      const id = ++count;
      const line = JSON.stringify({ id, method, params }) + "\n";
      return new Promise<CoreReply<Result>>((resolve, reject) => {
        const timeout = setTimeout(() => {
          pending.delete(id);
          reject(new CoreTimeout("Core request timed out: " + method));
        }, 8000).unref();
        pending.set(id, { timeout, resolve: (value) => resolve(value as CoreReply<Result>), reject });
        input.write(line);
      });
    },
  };
}

export type CoreClient = Awaited<ReturnType<typeof startCore>>;
