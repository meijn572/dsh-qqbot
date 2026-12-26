import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { sol, guard } from "./limit.mjs";

const route={name:"GPT-6.2 Sol",id:"fixture-sol",provider:"chatgpt-plan",reasoning:{efforts:[{id:"low"}]}};
const model=sol([route]);
assert.throws(()=>sol([{...route,name:"GPT-6.3 Astra"}]));
assert.throws(()=>sol([{...route,reasoning:null}]));
const dir=await mkdtemp(join(tmpdir(),"offline-guard-"));
try {
  let sent=0;
  const rows=[];
  const gate=()=>guard({dir,session:"fixture",model,transport:async()=>{sent++},usage:r=>rows.push(r)});
  const args=(effort="low")=>{
    const body={model,reasoning:{effort}};
    return [body,{body:JSON.stringify(body)},{model,sessionId:"fixture"}];
  };
  await assert.rejects(gate().send(...args()));
  await writeFile(join(dir,"vector.json"),JSON.stringify({readyCount:1,pendingCount:0,vector:"ready",
    vectorVersion:"354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026"}));
  await assert.rejects(gate().send(...args("high")));
  const g=gate();
  for(let n=1;n<=12;n++){
    await g.send(...args());
    await g.record({model,effort:"low",outcome:"completed"});
  }
  await assert.rejects(gate().send(...args()));
  assert.equal(sent,12);
  assert.equal(rows.length,12);
  console.log("Offline limit checks passed");
} finally {
  await rm(dir,{recursive:true,force:true});
}
