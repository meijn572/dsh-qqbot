import { readFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { parseArgs } from "node:util";
import { acquireDataDirectory } from "./host.mjs";
import { signIn, signOut, tokenError } from "../gpt/account.mjs";

const { positionals, values } = parseArgs({ allowPositionals: true, options: {
  "data-dir": { type: "string" }, consent: { type: "boolean" },
} });
const [command] = positionals;
if (!values["data-dir"] || positionals.length !== 1 || !["sign-in", "sign-out", "usage"].includes(command)) {
  throw new Error("Usage: node scripts/chatgpt.mjs <sign-in|sign-out|usage> --data-dir <dedicated trial directory> [--consent]");
}
const directory = resolve(values["data-dir"]);
if (command === "usage") {
  const log = await readFile(join(directory, "chatgpt", "usage.jsonl"), "utf8").catch(error => {
    if (error.code !== "ENOENT") throw error;
    return "";
  });
  const totals = new Map();
  // Follow a running host without parsing an append still in progress.
  for (const line of log.split("\n").slice(0, -1).filter(Boolean)) {
    const { model, effort, purpose, outcome, tokens } = JSON.parse(line);
    const key = JSON.stringify([model, effort, purpose]);
    const row = totals.get(key) ?? { model, effort, purpose, requests: 0, completed: 0, withoutUsage: 0,
      input: 0, cached: 0, output: 0, reasoning: 0 };
    totals.set(key, row);
    row.requests++;
    if (outcome === "completed") row.completed++;
    if (!tokens) row.withoutUsage++;
    else {
      row.input += tokens.inputTokens + (tokens.cacheReadTokens ?? 0);
      row.cached += tokens.cacheReadTokens ?? 0;
      row.output += tokens.outputTokens;
      row.reasoning += tokens.reasoningTokens ?? 0;
    }
  }
  console.table([...totals.values()]);
  console.log("ChatGPT plan limits: https://chatgpt.com/settings/usage");
} else {
  const { data, release } = await acquireDataDirectory({ dataDir: directory, trial: true, chatgpt: true });
  try {
    const accountDir = join(data, "chatgpt");
    if (command === "sign-out") {
      console.log(await signOut(accountDir) ? "Signed out." :
        "Signed out locally. Remote revocation was not confirmed. Check https://chatgpt.com/settings/usage.");
    } else {
      const result = await signIn(accountDir, url => console.log("Continue with ChatGPT in your browser:\n" + url),
        { consent: values.consent });
      if (!result.permitted) {
        console.error("Signed in, but ChatGPT plan usage is disabled. If eligible, rerun with --consent.");
        process.exitCode = 1;
      } else console.log("Signed in as " + (result.email ?? "your selected ChatGPT account") +
        ". GPT requests in this trial use your ChatGPT plan. View limits at https://chatgpt.com/settings/usage.");
    }
  } catch (error) {
    console.error(tokenError(error));
    process.exitCode = 1;
  } finally {
    await release();
  }
}
