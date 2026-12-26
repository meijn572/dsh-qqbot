// Trial-only hooks for createProvider. The caller supplies the actual transport and usage writer.
import { appendFile, readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { performance } from "node:perf_hooks";

export function sol(models) {
  const allowed=models.filter(m=>m.name==="GPT-6.2 Sol" && m.provider==="chatgpt-plan" &&
    m.id && !/astra|6[.-]3/i.test(m.id) && m.reasoning?.efforts?.some(e=>e.id==="low"));
  if(allowed.length!==1) throw Error("No unique Sol low route");
  return allowed[0].id;
}

// Single host, single session. Slots persist across process exits. An interrupted attempt burns a slot.
export function guard({dir,model,session,transport,usage}) {
  if(!dir || !model || !session) throw Error("Trial not bound");
  let active,stopped=false;
  return {
    async send(body,options,request) {
      if(stopped || active || request.sessionId!==session || body.model!==model ||
          request.model!==model || body.reasoning?.effort!=="low" || options.body!==JSON.stringify(body))
        throw Error("Trial gate closed");
      active={};
      try {
        const ready=JSON.parse(await readFile(join(dir,"vector.json"),"utf8"));
        if(ready.vector!=="ready" || ready.pendingCount!==0 || !(ready.readyCount>0) ||
            ready.vectorVersion!=="354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026")
          throw Error("Missing BGE proof");
        const ledger=join(dir,"attempts.jsonl");
        const data=await readFile(ledger,"utf8").catch(e=>{if(e.code==="ENOENT")return "";throw e;});
        const attempts=data.split("\n").filter(Boolean).map(line=>JSON.parse(line));
        const n=attempts.length+1;
        if(n>12 || attempts.some((a,i)=>a.n!==i+1 || a.model!==model || a.session!==session))
          throw Error("Trial exhausted or changed");
        options.signal?.throwIfAborted();
        await writeFile(join(dir,"slot-"+n),String(n),{flag:"wx"});
        await appendFile(ledger,JSON.stringify({n,model,session,effort:"low",time:Date.now()})+"\n");
        active={n,start:performance.now()};
        return await transport(body,options,request);
      } catch(e) {
        stopped=true;
        throw e;
      }
    },
    async record(row) {
      if(!active?.n) { stopped=true; return; }
      const {n,start}=active;
      if(row.outcome!=="completed" || row.model!==model || row.effort!=="low") stopped=true;
      await usage({...row,n,elapsedMs:performance.now()-start});
      active=undefined;
    }
  };
}
