import { spawn } from "node:child_process";
import { cp, mkdir, open, readFile, readdir, realpath, stat, unlink, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { prepareTrialProfile, trialPatches, trialProfile } from "./trial-profile.mjs";

const root = fileURLToPath(new URL("../", import.meta.url));
const hostMarker = "companion-dsh-state-version-1\n";
const trialMarker = "companion-dsh-trial-version-1\n";
const gptTrialMarker = "companion-dsh-chatgpt-trial-version-1\n";

export async function acquireDataDirectory(options) {
  const path = resolve(options.dataDir);
  await mkdir(path, { recursive: true });
  const data = await realpath(path);
  const marker = join(data, ".companion-state");
  const markerContent = options.chatgpt || options.chatgptFixture ? gptTrialMarker : options.trial ? trialMarker : hostMarker;
  const markerValue = await readFile(marker, "utf8").catch((error) => {
    if (error.code !== "ENOENT") throw error;
    return undefined;
  });
  if (markerValue !== markerContent) {
    if (markerValue !== undefined || (await readdir(data)).length > 0) {
      throw new Error("Choose an empty directory or a directory initialized by this Companion launcher.");
    }
    await writeFile(marker, markerContent, { flag: "wx" });
  }
  const lockPath = join(data, ".companion-host.lock");
  const lock = await open(lockPath, "wx").catch((error) => {
    if (error.code === "EEXIST") throw new Error("This data directory already has a Companion host lock.");
    throw error;
  });
  const release = async () => { try { await lock.close(); } finally { await unlink(lockPath); } };
  try {
    await lock.writeFile(String(process.pid));
    return { data, release };
  } catch (error) {
    await release();
    throw error;
  }
}

async function prepare(options, data) {
  const home = join(data, "dsh");
  const agents = join(data, "agents");
  const profileName = options.trial ? trialProfile : options.desktop ? "desktop" : "web";
  const profile = join(home, "profiles", profileName);
  const workspace = join(data, "workspace");
  const database = join(data, "companion.sqlite3");
  await Promise.all([profile, agents, workspace].map((dir) => mkdir(dir, { recursive: true })));
  if (options.desktop && (await readdir(profile)).length) {
    throw new Error("Use a new Desktop profile directory. Existing Desktop profiles are left intact.");
  }
  if (options.trial) {
    await prepareTrialProfile(profile);
    const initialized = await stat(database).then(() => true, error => {
      if (error.code === "ENOENT") return false;
      throw error;
    });
    if (!initialized && !options.initialPersona?.trim()) throw new Error("Provide --persona-file or --persona for a new trial.");
  }
  const adapter = join(profile, "companion-adapter");
  await cp(join(root, "adapter"), adapter, { recursive: true });
  const patch = options.desktop ? join(profile, "cordis.patch.yml") : join(data, "companion.patch.json");
  const reviewTimeoutMs = options.reviewTimeoutMs ?? (options.trial ? 300_000 : undefined);
  const config = {
    python: options.python,
    corePath: options.coreEntry ?? join(root, "core", "main.py"),
    recallNodes: options.recallNodes ?? 3,
    recallEvents: options.recallEvents ?? 3,
    recallGraph: options.recallGraph ?? 3,
    originalBudget: options.originalBudget ?? 0.25,
    originalCandidateLimit: options.originalCandidateLimit ?? 32,
    originalTokenCap: options.originalTokenCap ?? 4096,
    database,
    subject: options.subject,
    initialPersona: options.trial ? (options.initialPersona ?? "") : options.initialPersona,
    initialProfile: options.initialProfile ?? "",
    trustedOwnerProfile: options.trustedOwnerProfile ?? true,
    coreArgs: options.activity ? ["--activity-delay=" + options.activityDelay] : [],
    enableNativeReview: options.trial === true || options.nativeReview === true,
    trial: options.trial === true,
    ...(reviewTimeoutMs !== undefined ? { reviewTimeoutMs } : {}),
  };
  const entries = [{ id: "companion", name: join(adapter, "index.mts").replaceAll("\\", "/"), config }];
  const patches = [{ insert: entries }, ...(options.trial ? trialPatches : [])];
  if (options.chatgpt || options.chatgptFixture) {
    if (!options.trial || options.desktop || (options.fixture && !options.chatgptFixture)) {
      throw new Error("The ChatGPT plan provider uses the dedicated Companion Web trial.");
    }
    const gpt = join(profile, "companion-gpt");
    await cp(join(root, "gpt"), gpt, { recursive: true });
    if (!options.chatgptFixture) entries.push({
      id: "companion-chatgpt", name: join(gpt, "provider.mts").replaceAll("\\", "/"),
      config: { accountDir: join(data, "chatgpt"), reviewEffort: options.reviewEffort },
    });
  }
  if (options.fixture) {
    const fixture = join(profile, "native-fixture.mts");
    await cp(options.fixture, fixture);
    if (options.reviewProbe) {
      await cp(join(root, "tests", "review-probe.mts"), join(profile, "review-probe.mts"));
      if (!options.reviewProbeStock) entries.push({
        id: "preset-companion-review-probe", name: "@deepseek-ai/dsh-agent-preset",
        config: { id: "companion-review-probe", plugins: [] },
      });
    }
    entries.unshift({ id: "companion-fixture", name: fixture.replaceAll("\\", "/"),
      config: { trial: options.trial === true, chatgpt: options.chatgptFixture,
        ...(options.reviewProbe ? { reviewProbe: { ...config, coreArgs: [] } } : {}) } });
    patches.push(
      { id: "agent-default-model", config: { provider: options.chatgptFixture ? "chatgpt-plan" : "companion-test", model: "fixture" } },
      { id: "llm-deepseek", disabled: true },
      { id: "llm-deepseek-account", disabled: true },
      { id: "tool-web", disabled: true },
    );
  }
  if (options.desktop) {
    const manifest = {
      name: "dsh-profile-desktop", private: true, type: "module",
      dsh: { profile: { bundles: ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-web-app"] } },
    };
    await writeFile(join(profile, "package.json"), JSON.stringify(manifest, null, 2), { flag: "wx" });
  }
  await writeFile(patch, JSON.stringify(patches, null, 2), { flag: options.desktop ? "wx" : "w" });
  return { home, agents, profile, profileName, workspace, patch, database };
}

export async function prepareDesktop(options) {
  const { data, release } = await acquireDataDirectory(options);
  try {
    return await prepare({ ...options, desktop: true }, data);
  } finally {
    await release();
  }
}

export async function startHost(options) {
  const { data, release } = await acquireDataDirectory(options);
  try {
    const paths = await prepare(options, data);
    return launch(options, paths, release);
  } catch (error) {
    await release();
    throw error;
  }
}

function launch(options, paths, release) {
  const install = resolve(options.install);
  const support = join(install, "resources", "runtime");
  const runtime = join(install, "resources", "app.asar", "dsh");
  const entry = join(runtime, "node_modules", "@deepseek-ai", "dsh-desktop-host", "lib");
  const environment = options.fixture || options.trial
    ? Object.fromEntries(Object.entries(process.env).filter(([key]) =>
      /^(PATH|PATHEXT|SYSTEMROOT|WINDIR|COMSPEC|TEMP|TMP|APPDATA|LOCALAPPDATA|USERPROFILE|SYSTEMDRIVE|PROGRAMDATA)$/i.test(key)))
    : { ...process.env };
  let args;
  if (options.desktop) {
    // Test the same child and IPC used by the official Electron shell.
    const primary = join(support, "primary-runtime");
    args = [
      "--expose-internals", join(entry, "index.js"), runtime, paths.profile, primary,
      join(primary, "dependencies", "pnpm", "bin", "pnpm.mjs"), join(support, "bin"),
    ];
  } else {
    args = ["--expose-internals", join(entry, "cli.js"), "--profile", paths.profileName, "--patch", paths.patch];
    if (options.fixture || options.noOpen) args.push("--no-open");
    args.push("--host", "127.0.0.1", "--port", "0");
  }
  const processHandle = spawn(join(install, "DeepSeek Harness.exe"), args, {
    cwd: options.desktop ? paths.profile : paths.workspace,
    env: {
      ...environment,
      ...(process.env.COMPANION_BGE_DIR ? { COMPANION_BGE_DIR: process.env.COMPANION_BGE_DIR } : {}),
      ...(process.env.TIKTOKEN_CACHE_DIR ? { TIKTOKEN_CACHE_DIR: process.env.TIKTOKEN_CACHE_DIR } : {}),
      DSH_HOME: paths.home,
      DSH_AGENTS_HOME: paths.agents,
      DSH_TELEMETRY_DISABLED: "1",
      ELECTRON_RUN_AS_NODE: "1",
      ...(options.fixture ? { COMPANION_FIXTURE_ACTIVITY: options.mockActivity } : {}),
    },
    stdio: options.desktop ? ["pipe", "pipe", "pipe", "ipc"] : options.fixture || options.captureOutput ? ["pipe", "pipe", "pipe"] : "inherit",
    windowsHide: true,
  });
  const finished = new Promise((resolve, reject) => {
    let failure;
    processHandle.once("error", (error) => { failure = error; });
    processHandle.once("close", (code) => {
      release().then(() => resolve({ code, error: failure?.message }), reject);
    });
  });
  return { ...paths, processHandle, finished };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const { values } = parseArgs({
    options: {
      "data-dir": { type: "string" },
      install: { type: "string" },
      python: { type: "string", default: "python" },
      subject: { type: "string", default: "companion" },
      persona: { type: "string" },
      "persona-file": { type: "string" },
      "initial-profile-file": { type: "string" },
      trial: { type: "boolean" },
      chatgpt: { type: "boolean" },
      "review-effort": { type: "string", default: "medium" },
      "no-open": { type: "boolean" },
      "review-timeout": { type: "string" },
      "recall-nodes": { type: "string", default: "3" },
      "recall-events": { type: "string", default: "3" },
      "recall-graph": { type: "string", default: "3" },
      "original-budget": { type: "string", default: "0.25" },
      "original-candidate-limit": { type: "string", default: "32" },
      "original-token-cap": { type: "string", default: "4096" },
      "activity-delay": { type: "string" },
    },
  });
  if (!values["data-dir"] || !values.install) {
    throw new Error("Usage: node scripts/host.mjs --install <DSH directory> --data-dir <new data directory> [--python <executable>] [--activity-delay <seconds>]");
  }
  const activityDelay = values["activity-delay"] === undefined ? 60 : Number(values["activity-delay"]);
  if (!(activityDelay >= 0.01 && activityDelay <= 3600)) throw new Error("activity delay must be 0.01 to 3600 seconds");
  const trial = values.trial === true;
  if (values.chatgpt && !trial) throw new Error("--chatgpt requires --trial.");
  if (!["none", "minimal", "low", "medium", "high", "xhigh", "max"].includes(values["review-effort"])) {
    throw new Error("Unknown --review-effort.");
  }
  if (trial && values["activity-delay"] !== undefined) throw new Error("The Companion trial has no scheduled activity.");
  if (!trial && values["review-timeout"] !== undefined) throw new Error("--review-timeout is for --trial.");
  if (values.persona && values["persona-file"]) throw new Error("Choose either --persona or --persona-file.");
  const fromFile = async path => path === undefined ? undefined : (await readFile(path, "utf8")).replace(/^\uFEFF/, "");
  const reviewTimeout = Number(values["review-timeout"] ?? 300);
  if (trial && (!Number.isSafeInteger(reviewTimeout) || reviewTimeout < 30 || reviewTimeout > 1800)) {
    throw new Error("--review-timeout must be 30 to 1800 seconds.");
  }
  const [recallNodes, recallEvents, recallGraph] =
    [values["recall-nodes"],values["recall-events"],values["recall-graph"]].map(Number);
  const originalBudget = Number(values["original-budget"]);
  function bound(name) {
    const raw = values[name];
    if (!/^\d+$/.test(raw) || !Number.isSafeInteger(Number(raw))) throw new Error("Invalid " + name);
    return Number(raw);
  }
  const originalCandidateLimit = bound("original-candidate-limit");
  const originalTokenCap = bound("original-token-cap");
  if (![recallNodes,recallEvents,recallGraph].every(v => Number.isInteger(v) && v>=0 && v<=64)
      || ![0,.25,.5,1].includes(originalBudget)) throw new Error("Invalid recall limits or original budget");
  const { finished } = await startHost({
    recallNodes, recallEvents, recallGraph, originalBudget,
    originalCandidateLimit, originalTokenCap,
    install: values.install, dataDir: values["data-dir"], python: values.python, subject: values.subject,
    initialPersona: values.persona ?? await fromFile(values["persona-file"]),
    initialProfile: await fromFile(values["initial-profile-file"]), trial, noOpen: values["no-open"],
    chatgpt: values.chatgpt, reviewEffort: values["review-effort"],
    ...(trial ? { reviewTimeoutMs: reviewTimeout * 1000 } : {}),
    activity: values["activity-delay"] !== undefined, activityDelay,
  });
  // The child inherits the console and receives the same console interrupt.
  process.on("SIGINT", () => {});
  process.on("SIGBREAK", () => {});
  const exit = await finished;
  if (exit.error) console.error(exit.error);
  process.exitCode = exit.code ?? 1;
}
