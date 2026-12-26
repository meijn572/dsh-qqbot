// No network or sign-in. Initialize a dedicated GPT profile, never open a database.
import { mkdir, writeFile, lstat } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { acquireDataDirectory } from "../../scripts/host.mjs";
import { prepareTrialProfile, trialProfile } from "../../scripts/trial-profile.mjs";

const root = fileURLToPath(new URL("../../.state/real-trial-002/", import.meta.url));
for (const path of [root, join(root,"inbox"), join(root,"run")]) {
  await mkdir(path,{recursive:true});
  if ((await lstat(path)).isSymbolicLink()) throw Error("Linked state directory");
}
await writeFile(join(root,".gitignore"),"*\n",{flag:"wx"}).catch(err=>{
  if (err.code !== "EEXIST") throw err;
});
const {data,release}=await acquireDataDirectory({dataDir:join(root,"run"),trial:true,chatgpt:true});
try {
  const profile=join(data,"dsh","profiles",trialProfile);
  for (const dir of [profile,join(data,"agents"),join(data,"workspace")]) await mkdir(dir,{recursive:true});
  await prepareTrialProfile(profile);
  console.log("Isolated profile ready. No login or generation attempted.");
} finally {
  await release();
}
