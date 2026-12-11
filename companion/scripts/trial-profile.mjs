import { writeFile } from "node:fs/promises";
import { join } from "node:path";

export const trialProfile = "companion";
const bundles = ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-web-app"];
const stockPresets = ["standard", "cordis", "ptc", "minimal"];

export async function prepareTrialProfile(profile) {
  const manifest = { name: "dsh-profile-companion", private: true, type: "module", dsh: { profile: { bundles } } };
  for (const [name, content] of [["package.json", JSON.stringify(manifest, null, 2)], ["cordis.patch.yml", "[]\n"]]) {
    await writeFile(join(profile, name), content, { flag: "wx" }).catch(error => {
      if (error.code !== "EEXIST") throw error;
    });
  }
}

export const trialPatches = [
  { id: "system-prompt", config: { personaPrefix: "", includeHarnessIdentity: false, includeRuntimeContext: false } },
  { id: "tools", config: { mode: "native" } },
  { id: "agent-preset-registry", config: { default: trialProfile } },
  ...[
    "tool-working-directory", "harness-dev-context", "user-questions", "ui-user-questions",
    "session-title-llm", "goal-round-driver", "schedule", "ui-schedule", "ui-deliverables", "session-telemetry-otel",
    ...stockPresets.map(name => "preset-" + name),
  ].map(id => ({ id, disabled: true })),
  { insert: [{
    id: "preset-companion-trial", name: "@deepseek-ai/dsh-agent-preset",
    config: { id: trialProfile, name: "Companion", plugins: [{
      id: "context", name: "cordis:group", group: true, isolate: { compaction: true },
      config: [{ id: "compaction-basic", name: "@deepseek-ai/dsh-compaction-basic" }],
    }] },
  }] },
];
