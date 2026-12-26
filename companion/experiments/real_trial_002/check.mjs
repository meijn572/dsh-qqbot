// Local integration smoke only. No login, HTTP client, user conversation or paid model.
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { startHost, acquireDataDirectory } from "../../scripts/host.mjs";
import assert from "node:assert/strict";

const here=fileURLToPath(new URL(".",import.meta.url));
const root=resolve(here,"../..");
const install=process.env.COMPANION_TEST_DSH;
const python=process.env.COMPANION_TEST_PYTHON;
assert.ok(install && python && process.env.COMPANION_BGE_DIR);
const dir=await mkdtemp(join(root,".state","offline-"));
const opts={dataDir:dir,install,python,trial:true,subject:"companion",
  coreEntry:join(here,"observed_core.py"),fixture:join(root,"tests","native-fixture.mts"),
  initialPersona:"fixture",reviewEffort:"low",mockActivity:"silence"};
let host;
try {
  await (await acquireDataDirectory(opts)).release();
  const script = [
    "import sys", "from pathlib import Path", "from main import Core", "from store import open_store",
    "db=open_store(Path(sys.argv[1]))","c=Core(db,'companion','fixture','',None)",
    "with db: c.memory.record('fixture','offline','user','fixture',[],10000,1,0)",
    "c.close()", "db.close()"
  ].join("\n");
  const result=spawnSync(python,["-B","-c",script,join(dir,"companion.sqlite3")],{cwd:join(root,"core")});
  assert.equal(result.status,0);
  host=await startHost(opts);
  host.processHandle.stdin.on("error",()=>{});
  host.processHandle.stdout.resume();
  host.processHandle.stderr.resume();
  let status;
  for (let i=0;i<300;i++) {
    if(host.processHandle.exitCode!==null) break;
    try {status=JSON.parse(await readFile(join(dir,"vector.json"),"utf8"));break;}
    catch(e){if(e.code!=="ENOENT") throw e;}
    await delay(100);
  }
  assert.equal(status?.vector,"ready");
  assert.equal(status.readyCount,1);
  assert.equal(status.pendingCount,0);
  console.log("Offline disposable DSH Core",status.vector,status.readyCount,status.pendingCount,status.seconds);
} finally {
  if(host){
    host.processHandle.stdin.end("stop\n");
    if(!await Promise.race([host.finished,delay(5000,null,{ref:false})])){
      host.processHandle.kill();
      await host.finished;
    }
  }
  await rm(dir,{recursive:true,force:true,maxRetries:3});
}
