import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { prepareDesktop } from "./host.mjs";

const { values } = parseArgs({
  options: {
    "data-dir": { type: "string" },
    python: { type: "string", default: "python" },
    subject: { type: "string", default: "companion" },
    persona: { type: "string" },
    "initial-profile": { type: "string" },
    "activity-delay": { type: "string" },
    fixture: { type: "boolean", default: false },
  },
});
if (!values["data-dir"]) throw new Error("Usage: node scripts/prepare-desktop.mjs --data-dir <new test directory> [--python <executable>] [--fixture]");
if (!values.fixture && !values.persona?.trim()) throw new Error("Supply --persona for the new owner profile.");
const activityDelay = values["activity-delay"] === undefined ? 60 : Number(values["activity-delay"]);
if (!(activityDelay >= 0.01 && activityDelay <= 3600)) throw new Error("activity delay must be 0.01 to 3600 seconds");
const paths = await prepareDesktop({
  dataDir: values["data-dir"], python: values.python, subject: values.subject,
  initialPersona: values.persona ?? (values.fixture ? "FIXTURE_PERSONA_V1" : undefined),
  initialProfile: values["initial-profile"],
  activity: values["activity-delay"] !== undefined, activityDelay,
  fixture: values.fixture ? fileURLToPath(new URL("../tests/native-fixture.mts", import.meta.url)) : undefined,
});
console.log(JSON.stringify({ DSH_HOME: paths.home, DSH_AGENTS_HOME: paths.agents, workspace: paths.workspace }, null, 2));
