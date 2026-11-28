const $=(s)=>document.querySelector(s);
const DOMINANT_LABEL={importance:'重要',emotion:'情绪',distinctiveness:'独特',self_relevance:'自我',relationship:'关系',none:'无'};
const INSIGHT_KIND_LABEL={me:'关于我',us:'关于我们',none:'想法'};
const insightKindLabel=(kind)=>String(kind||'').split(',').map(x=>INSIGHT_KIND_LABEL[x.trim()]||x.trim()).filter(Boolean).join('、');
function fmtUntil(ts){
  const d=new Date(Number(ts)*1000);
  const now=new Date();
  const hhmm=d.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'});
  const same=(a,b)=>a.getFullYear()===b.getFullYear()&&a.getMonth()===b.getMonth()&&a.getDate()===b.getDate();
  if(same(d,now)) return hhmm;
  const t=new Date(now.getFullYear(),now.getMonth(),now.getDate()+1);
  if(same(d,t)) return '次日 '+hhmm;
  return d.toLocaleDateString('zh-CN',{month:'2-digit',day:'2-digit'})+' '+hhmm;
}
const esc=(s)=>String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;');
const attr=(s)=>esc(s).replace(/"/g,'&quot;');
function inlineMd(s){return esc(s).replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>');}
function mdToHtml(text){
  const lines=String(text||'').replace(/<!--[\s\S]*?-->/g,'').split(/\r?\n/);
  let html='', inList=false;
  const closeList=()=>{ if(inList){ html+='</ul>'; inList=false; } };
  for(const raw of lines){
    const line=raw.trim();
    if(!line){ closeList(); html+='<div style="height:8px"></div>'; continue; }
    if(line.startsWith('### ')){ closeList(); html+='<h3>'+inlineMd(line.slice(4))+'</h3>'; continue; }
    if(line.startsWith('## ')){ closeList(); html+='<h2>'+inlineMd(line.slice(3))+'</h2>'; continue; }
    if(line.startsWith('# ')){ closeList(); html+='<h2>'+inlineMd(line.slice(2))+'</h2>'; continue; }
    if(line.startsWith('> ')){ closeList(); html+='<blockquote>'+inlineMd(line.slice(2))+'</blockquote>'; continue; }
    if(line.startsWith('- ')){ if(!inList){ html+='<ul>'; inList=true; } html+='<li>'+inlineMd(line.slice(2))+'</li>'; continue; }
    closeList(); html+='<p>'+inlineMd(line)+'</p>';
  }
  closeList();
  return '<div class="md">'+html+'</div>';
}
const CATS={
  overview:{subs:[['overview','概览']]},
  inner:{subs:[['memory','记忆'],['persona','人格'],['guests','群友'],['notebook','小本子'],['mood','状态'],['proactive','主动']]},
  media:{subs:[['stickers','表情包'],['lexicon','词库']]},
  logs:{subs:[['logs','日志']]},
  bili:{subs:[['interests','兴趣'],['bili','B站']]}
};
let curCat='overview', curSub='overview';
function renderSubs(){
  const box=$('#subtabs'); const subs=CATS[curCat].subs;
  if(subs.length<2){ box.innerHTML=''; box.style.display='none'; return; }
  box.style.display='flex';
  box.innerHTML=subs.map(([id,label])=>`<div class="tab${id===curSub?' on':''}" data-sub="${id}">${label}</div>`).join('');
  box.querySelectorAll('.tab').forEach(el=>el.onclick=()=>showTab(curCat, el.dataset.sub));
}
function showTab(cat, sub){
  curCat=cat; curSub=sub;
  document.querySelectorAll('.tab[data-cat]').forEach(x=>x.classList.toggle('on', x.dataset.cat===cat));
  document.querySelectorAll('main section').forEach(s=>s.hidden=true);
  const target=$('#'+sub); if(target) target.hidden=false;
  renderSubs(); load();
}
document.querySelectorAll('.tab[data-cat]').forEach(el=>el.onclick=()=>showTab(el.dataset.cat, CATS[el.dataset.cat].subs[0][0]));
showTab('overview','overview');
async function j(u){const r=await fetch(u);return await r.json();}
function badge(ok,on='在线',off='离线'){return `<span class="badge ${ok?'ok':'bad'}">${ok?on:off}</span>`}
let logName='bridge';
let memTab='long';
let memTier='';
let memStatus='';
let memPerTier=150;
const MEM_TIER_LABEL={L0:'L0 原话',L1:'L1 总结',L2:'L2 判断',L3:'L3 事件',L4:'L4 核心'};
const MEM_STATUS_LABEL={open:'进行中',closed:'已结束',standalone:'片段',dormant:'沉睡',archived:'归档',legacy:'旧数据',hypothesis:'待验证',promoted:'已升 L1',rejected:'已否定',expired:'已过期',superseded:'被替代'};
function memBadgeClass(status){
  if(status==='open') return 'ok';
  if(status==='dormant') return 'warn';
  if(status==='closed') return 'tag';
  return 'tag';
}
/** 被门控拒掉的对话：人看一眼决定收不收。
 *
 * 这些是「服务端说不值得存」的轮次。多数是重复/寒暄，拒得对。
 * 但偶尔会拒掉真该留的 —— 典型是他重发同一条，她那 279 字回复因为
 * 和前一条重叠被判不值得存，于是「她怎么答的」就没了。
 */
async function loadCandidates(){
  const box=document.getElementById('memcand');
  if(!box) return;
  try{
    const d=await j('/api/l0-candidates?limit=20');
    const items=d.items||[];
    if(!items.length){ box.innerHTML=''; return; }
    let h=`<div class="card" style="border-color:#5a4a2f"><div class="k">被拒的对话 ${items.length} 条</div>
      <div class="mut" style="margin:4px 0 8px">服务端判「不值得存」，但可能有真东西。看一眼，要就收。</div>`;
    for(const it of items){
      const u=esc(it.user||''); const a=esc(it.assistant||'');
      h+=`<div style="margin:10px 0;padding:8px;border:1px solid #232a33;border-radius:8px">
        <div class="mut">${esc(it.time)} · ${esc(it.reason)}${it.score!=null?(' · 得分 '+Number(it.score).toFixed(2)):''}</div>
        ${u?`<div style="margin-top:4px"><span class="mut">他：</span>${u.slice(0,200)}</div>`:''}
        ${a?`<div style="margin-top:4px"><span class="mut">她：</span>${a.slice(0,200)}</div>`:'<div class="mut" style="margin-top:4px">（没有回复）</div>'}
        <div style="margin-top:6px">
          <button onclick="keepCand(${it.at})">收进记忆</button>
          <button onclick="dropCand(${it.at})">丢掉</button>
        </div>
      </div>`;
    }
    h+=`</div>`;
    box.innerHTML=h;
  }catch(e){ box.innerHTML=''; }
}
async function keepCand(at){
  try{
    const r=await fetch('/api/l0-candidates/keep',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({at})});
    const d=await r.json();
    if(!d.ok){ memMsg('收不进去：'+(d.error||''), true); return; }
    memMsg(d.mode==='filled'?'补进了已有的那条 #'+d.id:'新存了一条 #'+d.id);
    await load();
  }catch(e){ memMsg('收不进去：'+e, true); }
}
async function dropCand(at){
  try{
    await fetch('/api/l0-candidates/drop',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({at})});
    await loadCandidates();
  }catch(e){ /* 忽略 */ }
}

function renderMem(){
  const q=(document.getElementById('memq')?.value||'').trim().toLowerCase();
  const items=(window.__memItems||[]).filter(it=>{
    if(memTier && it.type!==memTier) return false;
    if(memStatus && it.status!==memStatus) return false;
    if(!memStatus && it.status==='archived') return false;
    if(q){
      const hay=(String(it.title||'')+' '+String(it.content||'')).toLowerCase();
      if(!hay.includes(q)) return false;
    }
    return true;
  }).sort((a,b)=>Number(b.last_seen||b.time||0)-Number(a.last_seen||a.time||0));
  let h='';
  for(const it of items){
    const ts=Number(it.last_seen||it.time||0);
    const t=ts?new Date(ts*1000).toLocaleString('zh-CN',{hour12:false}):'';
    const status=it.status?`<span class="badge ${memBadgeClass(it.status)}">${esc(MEM_STATUS_LABEL[it.status]||it.status)}</span>`:'';
    const title=it.title?`<b>${esc(it.title)}</b> `:'';
    const stale=it.stale?`<span class="badge warn">已过期</span> `:'';
    const src=it.source_count?`<span class="mut">来源 ${it.source_count} 条</span> `:'';
    const l2=it.type==='L2'?`<div class="mut" style="margin-top:3px">${it.confidence!=null?`置信 ${(Number(it.confidence)*100).toFixed(0)}%`:''}${it.expires_at?` · 过期 ${new Date(Number(it.expires_at)*1000).toLocaleDateString('zh-CN')}`:''}</div>`:'';
    const memo=it.type==='L3'?`<div class="mut" style="margin-top:3px">难忘 ${it.memorability!=null?(Number(it.memorability)*100).toFixed(0)+'%':'—'}${it.dominant&&it.dominant!=='none'?`（${esc(DOMINANT_LABEL[it.dominant]||it.dominant)}）`:''}${it.stability_days?(' · 稳定 '+Math.round(Number(it.stability_days))+' 天'):''}${it.recall_count?(' · 召回 '+it.recall_count+' 次'):''}${it.active_until&&Number(it.active_until)>Date.now()/1000?(' · 活跃至 '+fmtUntil(it.active_until)):''}</div>`:'';
    const ik=insightKindLabel(it.insight_target);
    const insight=ik?`<div class="mut" style="margin-top:3px">感悟类型：${esc(ik)}</div>`:'';
    // 情绪：L0 用她自己报的（mood_actual / mood_shown），其它层还是 L1 抽的标签。
    // 两段分开显示 —— 实际情绪和怎么表现的常常不一样，那个差别才是重点。
    const emo = it.mood_actual
      ? `<div class="moodline"><span class="k">情绪</span>`
        + `<span class="a">${esc(it.mood_actual)}</span>`
        + (it.mood_shown
          ? `<span class="arrow">→</span><span class="s">${esc(it.mood_shown)}</span>`
          : '')
        + `</div>`
      : (it.emotion_label
        ? `<span class="badge" style="background:#1f6feb;color:#fff">${esc(it.emotion_label)}</span> `
        : '');
    const id=Number(it.id)||0;
    // 身体变动：只在她这一轮真报了 [[state:...]] 且数值有变化时才显示。
    // 以前是状态页单独一张「最近的变动」表 —— 离开那一轮的原话就看不懂
    // 「0.40→0.42」是在说什么，挪到这里，有变化的那条 L0 自己带着。
    let bodyLine='';
    // 她报「无」等于这一轮没动身体 —— 后端也不会记，这里再挡一次老数据
    const _bt=String(it.body_text||'').trim();
    if((_bt && _bt!=='无')||it.body_delta){
      let d=null;
      try{ d=it.body_delta?JSON.parse(it.body_delta):null; }catch(_e){ d=null; }
      const bits=[];
      if(d&&d.fatigue) bits.push(`疲劳 <span class="mut">${Number(d.fatigue.before).toFixed(2)}→</span>${esc(d.fatigue.level||'')}${d.fatigue.why?`（${esc(d.fatigue.why)}）`:''}`);
      if(d&&d.wake) bits.push(`精神 <span class="mut">${Number(d.wake.before).toFixed(2)}→</span>${esc(d.wake.level||'')}`);
      if(d&&d.libido) bits.push(`性欲 <span class="mut">${Number(d.libido.before).toFixed(2)}→</span>${esc(d.libido.level||'')}`);
      bodyLine=`<div class="moodline"><span class="k">身体</span>`
        + `<span class="a">${esc(_bt)}</span>`
        + (bits.length?`<span class="arrow">·</span><span class="s">${bits.join('　')}</span>`:'')
        + `</div>`;
    }
    const editing=window.__memEdit===id;
    // 操作收进一个下拉，不再并排按钮。
    // 2026-11-26：以前只有 L3 有下拉（它还有状态可改），L0/L1 什么都动不了。
    // 手动清理和改字是通用的，所有层都给。
    const statusOpts=it.type==='L3'?`<option value="open">标 open</option><option value="dormant">标 dormant</option><option value="standalone">标 standalone</option><option value="closed">标 closed</option>`:'';
    const ops=id?`<span style="float:right"><select onchange="memAction(${id},this.value);this.value=''" style="background:#0b0f13;border:1px solid #232a33;color:#8b949e;border-radius:6px;padding:2px 4px;font-size:12px"><option value="">操作…</option><option value="edit">改字</option>${statusOpts}<option value="del">删除</option></select></span>`:'';
    // 删除确认条：只在这一条被选中时出现
    const delBar = (window.__memDel===id && id)
      ? `<div style="margin-top:6px;padding:8px 10px;background:#2d1417;border:1px solid #5a2a2f;border-radius:8px">
           <span style="color:#f85149">删了就没了，不能撤销。</span>
           <button onclick="deleteMemConfirm(${id})" style="margin-left:10px;background:#5a2a2f;border-color:#8b3a42">确认删</button>
           <button onclick="deleteMemCancel()">取消</button>
         </div>`
      : '';
    const content=editing?`<div style="margin-top:6px"><textarea id="memEditText" style="width:100%;height:160px;background:#0b0f13;border:1px solid #232a33;color:#e6edf3;border-radius:8px;padding:10px;font-size:13px;line-height:1.6">${esc(it.content)}</textarea><div style="margin-top:6px"><button onclick="saveMemText(${id})">保存</button> <button onclick="cancelMemText()">取消</button></div></div>`:`<div class="mem-content" style="margin-top:3px">${esc(it.content)}</div>`;
    h+=`<div id="mem-${id}" style="margin:8px 0;border-bottom:1px solid #1e252e;padding-bottom:8px"><span class="badge ok">${esc(MEM_TIER_LABEL[it.type]||it.type)}</span> ${status} ${stale}${title}<span class="mut">${esc(t)}</span>${ops}${delBar}${content}${emo}${bodyLine}${memo}${insight}${l2}<div style="margin-top:3px">${src}</div></div>`;
  }
  const statusRow=document.getElementById('memstatus');
  if(statusRow) statusRow.style.display=memTier==='L3'?'block':'none';
  // 提示画在列表最上面，不用弹窗
  const msg=window.__memMsg;
  const msgHtml=msg?`<div style="margin:0 0 8px;padding:6px 10px;border-radius:8px;background:${msg.bad?'#2d1417':'#12261a'};border:1px solid ${msg.bad?'#5a2a2f':'#1f6f3d'};color:${msg.bad?'#f85149':'#3fb950'}">${esc(msg.text)}</div>`:'';
  const box=document.getElementById('memlist'); if(box) box.innerHTML=msgHtml+(h||'<div class="mut">没有匹配的记忆</div>');
}
function editMemText(id){
  window.__memEdit=Number(id)||0;
  renderMem();
  setTimeout(()=>{ const el=document.getElementById('memEditText'); if(el){ el.focus(); el.setSelectionRange(el.value.length,el.value.length); } },0);
}
function cancelMemText(){
  window.__memEdit=0;
  renderMem();
}
async function saveMemText(id){
  const el=document.getElementById('memEditText');
  const text=(el?.value||'').trim();
  if(!text){ memMsg('文字不能为空', true); return; }
  try{
    const r=await fetch('/api/memory/update_text',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,text})});
    const d=await r.json();
    if(!d.ok){ memMsg('保存失败：'+(d.error||'服务端拒绝了'), true); return; }
    const item=(window.__memItems||[]).find(x=>Number(x.id)===Number(id));
    if(item) item.content=text;
    window.__memEdit=0;
    memMsg('已保存 #'+id);
  }catch(e){
    memMsg('保存失败：'+e, true);
  }
}
/** 记忆页的提示：不用 alert。
 *
 * 内嵌浏览器里 native dialog 可能被挡（confirm 直接返回 false，
 * 表现成「点了没反应」）。所以这里把提示画进页面，不依赖任何弹窗。
 */
function memMsg(text, bad){
  window.__memMsg = text ? {text, bad: !!bad} : null;
  renderMem();
}

function memAction(id, act){
  if(!act) return;
  if(act==='edit'){ editMemText(id); return; }
  if(act==='del'){ deleteMem(id); return; }
  changeStatus(id, act);
}

/** 选「删除」时只标记，让那一行自己出现确认按钮。
 *
 * 不用 confirm()：整个 app.js 其它地方都没用它，而且内嵌浏览器里
 * native dialog 常被挡掉 —— confirm() 直接返回 false，
 * 于是「点了完全没反应」，连提示都没有。
 * 表情包删除用的是同一套「点两下」的做法，跟着它。
 */
function deleteMem(id){
  window.__memDel=Number(id)||0;
  renderMem();
}

/** 真删。 */
async function deleteMemConfirm(id){
  try{
    const r=await fetch('/api/memory/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
    const d=await r.json();
    if(!d.ok){ memMsg('删除失败：'+(d.error||'服务端拒绝了'), true); return; }
    window.__memItems=(window.__memItems||[]).filter(x=>Number(x.id)!==Number(id));
    window.__memDel=0;
    memMsg('已删除 #'+id);
  }catch(e){ memMsg('删除失败：'+e, true); }
}

function deleteMemCancel(){
  window.__memDel=0;
  renderMem();
}
async function changeStatus(id, status){
  if(!['open','dormant','standalone','closed'].includes(status)) return;
  try{
    const r=await fetch('/api/threads/status',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,status})});
    const d=await r.json();
    if(!d.ok){ alert(d.error||'改状态失败'); return; }
    const item=(window.__memItems||[]).find(x=>Number(x.id)===Number(id));
    if(item) item.status=status;
    renderMem();
  }catch(e){ alert('改状态失败：'+e); }
}
async function closeThread(id,btn){
  if(!id){ alert('没有识别到这件事的 id'); return; }
  if(btn){ btn.disabled=true; btn.textContent='结束中…'; }
  try{
    const r=await fetch('/api/threads/close',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
    const d=await r.json();
    if(!d.ok){
      if(btn){ btn.disabled=false; btn.textContent='结束'; }
      alert(d.error||'结束失败');
      return;
    }
    await load();
  }catch(e){
    if(btn){ btn.disabled=false; btn.textContent='结束'; }
    alert('结束失败：'+e);
  }
}

const LEX_KIND={slang:'群黑话',meme:'网络梗',buzzword:'热门词',fandom:'角色/IP',abbreviation:'缩写',emoji:'表情用法',event:'事件'};
const LEX_STATUS={fresh:'新词',hot:'热门',stable:'稳定',archived:'过气'};
function renderLex(){
  const items=(window.__lexEntries||[]).filter(it=>lexFilter==='all'||it.kind===lexFilter);
  let h='';
  for(const it of items){
    const kind=LEX_KIND[it.kind]||it.kind||'词条';
    const scope=it.category==='group'?`群 ${esc(it.scope)}`:'全局';
    const aliases=(it.aliases||[]).length?` <span class="mut">别名：${(it.aliases||[]).map(esc).join('、')}</span>`:'';
    h+=`<div style="margin:8px 0;border-bottom:1px solid #1e252e;padding-bottom:8px"><span class="badge ok">${kind} · ${scope}</span> <b>${esc(it.term)}</b>${aliases} <span class="tag">${LEX_STATUS[it.status]||it.status}</span> <span class="mut">×${it.count||1}</span> <button style="float:right" onclick="lexDel('${encodeURIComponent(it.id||'')}', this)">删</button><div>${esc(it.meaning||'')}</div></div>`;
  }
  const box=document.getElementById('lexlist'); if(box) box.innerHTML=h||'<div class="mut">还没有词条</div>';
}
async function editCore(){
  window.__coreLock=true;
  const preview=document.getElementById('corePreview');
  const wrap=document.getElementById('coreEditWrap');
  if(preview) preview.hidden=true;
  if(wrap) wrap.hidden=false;
  document.getElementById('coreText')?.focus();
}
function cancelCore(){
  window.__coreLock=false;
  const preview=document.getElementById('corePreview');
  const wrap=document.getElementById('coreEditWrap');
  if(wrap) wrap.hidden=true;
  if(preview) preview.hidden=false;
  load();
}
async function saveCore(){
  const text=document.getElementById('coreText')?.value||'';
  const msg=document.getElementById('coreMsg');
  if(msg) msg.textContent='保存中…';
  const r=await fetch('/api/persona/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({constitution:text})});
  const data=await r.json();
  if(!data.ok){ if(msg) msg.textContent=data.error||'保存失败'; return; }
  window.__coreLock=false;
  alert('核心设定已保存');
  load();
}
const PERSONA_FIELDS={
  user_profile:{preview:'profilePreview',wrap:'profileEditWrap',text:'profileText',msg:'profileMsg'}
};
function editPersonaField(field){
  const f=PERSONA_FIELDS[field]; if(!f) return;
  window.__coreLock=true;
  const preview=document.getElementById(f.preview);
  const wrap=document.getElementById(f.wrap);
  if(preview) preview.hidden=true;
  if(wrap) wrap.hidden=false;
  document.getElementById(f.text)?.focus();
}
function cancelPersonaField(field){
  const f=PERSONA_FIELDS[field]; if(!f) return;
  window.__coreLock=false;
  const preview=document.getElementById(f.preview);
  const wrap=document.getElementById(f.wrap);
  if(wrap) wrap.hidden=true;
  if(preview) preview.hidden=false;
  load();
}
async function savePersonaField(field){
  const f=PERSONA_FIELDS[field]; if(!f) return;
  const text=document.getElementById(f.text)?.value||'';
  const msg=document.getElementById(f.msg);
  if(msg) msg.textContent='保存中…';
  const r=await fetch('/api/persona/field',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({field,text})});
  const data=await r.json();
  if(!data.ok){ if(msg) msg.textContent=data.error||'保存失败'; return; }
  window.__coreLock=false;
  alert('已保存');
  load();
}
async function lexAdd(){
  const term=document.getElementById('lexTerm')?.value||'';
  const meaning=document.getElementById('lexMeaning')?.value||'';
  const kind=document.getElementById('lexCat')?.value||'meme';
  const aliases=document.getElementById('lexAliases')?.value||'';
  const status=document.getElementById('lexStatus')?.value||'stable';
  if(!term.trim()) return alert('先填词');
  const r=await fetch('/api/lexicon/add',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({term,meaning,kind,aliases,status})});
  const data=await r.json(); if(!data.ok) alert(data.error||'失败'); load();
}
async function lexDel(id,btn){
  id=decodeURIComponent(id);
  if(!id){ alert('没有识别到词条 id'); return; }
  if(btn){ btn.disabled=true; btn.textContent='删除中…'; }
  try{
    const r=await fetch('/api/lexicon/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
    const j=await r.json();
    if(!j.ok){
      if(btn){ btn.disabled=false; btn.textContent='删'; }
      alert(j.error||'删除失败');
      return;
    }
    await load();
  }catch(e){
    if(btn){ btn.disabled=false; btn.textContent='删'; }
    alert('删除失败：'+e);
  }
}
// 手动设某一档。只传一个轴，另一个不动。
async function setBody(axis, value){
  try{
    const body={};
    body[axis]=Number(value);
    const r=await fetch('/api/body',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body)}).then(x=>x.json());
    if(!r.ok){ alert(r.error||'设置失败'); return; }
    load();
  }catch(err){ alert('设置失败：'+err); }
}

async function load(){
  const s=await j('/api/status');
  $('#clock').textContent=s.time;
  $('#alive').innerHTML=s.bridge.alive?`桥 ${badge(true)} <span class="mut">${s.bridge.age}s 前心跳</span>`:`桥 ${badge(false)}`;
  // 原来这里是「心情 X」，读的是 L1 抽取的情绪，数据源空了恒显示「?」。
  // 换成身体档位 —— 那个每轮在变。
  $('#quick').textContent = `困倦 ${s.fatigue_level||'—'} · 性欲 ${s.libido_level||'—'} · 记忆 ${s.memory_count} 条 · 收藏表情 ${s.stickers_user} 张 · B站 ${s.bili_logged_in?'已登录':'未登录'}`;
  if(!$('#overview').hidden){
    // 异常栏：只在有问题时出现。空的绿条没人看，久了连红条也一起忽略。
    let h='';
    const alerts=(s.alerts||[]);
    if(alerts.length){
      h+='<div class="card" style="border-color:#d29922"><div class="k">需要看一眼</div>';
      for(const a of alerts){
        const cls=a.level==='bad'?'bad':'warn';
        h+=`<div class="alert-row">`
          +`<span class="badge ${cls}">${a.level==='bad'?'异常':'注意'}</span> `
          +`<b>${esc(a.what||'')}</b> `
          +`<span>${esc(a.detail||'')}</span>`
          +(a.hint?` <span class="mut">（${esc(a.hint)}）</span>`:'')
          +`</div>`;
      }
      h+='</div>';
    }
    h+='<div class="card"><div class="k">服务端口</div><div class="grid" style="margin-top:8px">';
    for(const [k,v] of Object.entries(s.ports)) h+=`<div><div class="k">${k}</div><div class="v">${badge(v)}</div></div>`;
    h+='</div></div>';
    h+=`<div class="card"><div class="k">她现在的状态</div><div class="grid" style="margin-top:8px">
      <div><div class="k">记忆</div><div class="v">${s.memory_count} 条</div></div>
      <div><div class="k">主动唤醒</div><div class="v">${s.proactive?'<span class="badge ok">开</span>':'<span class="badge bad">关</span>'}</div></div>
    </div><div class="mut" style="margin-top:8px">${esc(s.activity||'')}</div></div>`;
    h+='<div class="card"><div class="k">操作</div><button onclick="restartBridge()">重启桥接</button> <span class="mut" style="margin-left:8px">重启后约 6 秒恢复</span></div>';
    $('#overview').innerHTML=h;
    // 会话变动单独拉一次：换会话、压缩这些是异步发生的，不跟 /api/status 一起走
    try{
      const se=await j('/api/session-events?limit=12');
      // 标签要分清「聊天会话」和「维护会话」——
      // 维护会话（表情/B站/空间）3w 就换，是设计如此；聊天会话 15w 才换。
      // 以前两者都叫「轮换」，看日志的人会以为聊天断了四次。
      const TAGS={compact:'聊天·压缩', rotate:'聊天·轮换',
                  'rotate-maint':'维护·轮换', miss:'漏存', rebuild:'重建',
                  skip:'她不说'};
      const rows=(se.events||[]).map(e=>{
        const tag=TAGS[e.kind]||e.kind||'变动';
        // 只有「聊天会话被重建 / L0 漏存」才算要留意的；
        // 维护轮换和 DSH 压缩都是正常机制。
        const bad=e.kind==='rebuild'||e.kind==='miss';
        // 她回 SKIP（选择不说）是正常行为，不算异常，灰显就行
        const dim=(e.is_maint||e.kind==='skip')?'opacity:.62':'';
        return `<div style="margin:5px 0;font-size:13px;${dim}">`
          +`<span class="badge ${bad?'bad':'ok'}">${tag}</span> `
          +`<span class="mut">${esc(e.time)}</span> `
          +`${esc(e.reason)}`
          +(e.detail?` <span class="mut">${esc(e.detail).slice(0,60)}</span>`:'')
          +`</div>`;
      }).join('');
      $('#overview').innerHTML += `<div class="card"><div class="k">会话变动（最近 ${(se.events||[]).length} 条）</div>`
        + (rows || '<div class="mut">还没有变动记录</div>')
        + `</div>`;
    }catch(err){ /* 面板老版本没有这个接口也不该白屏 */ }
  }
  if(!$('#mood').hidden){
    // 状态页：只给档位，不给数字。
    // 原来的「心情」那套读 emotion_recent，数据源早空了，一直显示「—」。
    const b=await j('/api/body');
    const bar=(v)=>`<div class="bar" style="height:8px"><i style="width:${Math.round((Number(v)||0)*100)}%"></i></div>`;
    // 每档取该档区间的中间值 —— 按钮点下去就是那个词对应的位置。
    // 疲劳四档（和后端 body_state.FATIGUE_BANDS 同源，改一边要改两边）
    const FATIGUE=[[0.20,'不累'],[0.55,'正常'],[0.81,'有点累了'],[0.95,'快撑不住了']];
    // 精神头四档。她自己填的，代码只负责衰减。
    const WAKE=[[0.20,'无聊'],[0.50,'平常'],[0.70,'有点兴奋'],[0.90,'很兴奋']];
    // 性欲五档（和后端 body_state.LIBIDO_BANDS 同源）。
    // 原来七档，前两档只差 1.5 天 —— 她感觉不到，收成五档。
    const LIBIDO=[[0.04,'没什么'],[0.16,'有点感觉'],[0.35,'很想要'],[0.58,'忍得很难受'],[0.85,'压不住了']];
    const picks=(axis,list,cur)=>`<div class="bpick">`+list.map(([v,name])=>
      `<button class="${name===cur?'on':''}" onclick="setBody('${axis}',${v})">${esc(name)}</button>`).join('')+`</div>`;
    let h=`<div class="card"><div class="k">身体</div>
      <div class="grid" style="margin-top:10px">
        <div><div class="k">疲劳</div>
          <div class="v" style="font-size:19px;margin:2px 0 6px">${esc(b.fatigue_level||'—')}</div>
          ${bar(b.fatigue)}${picks('fatigue',FATIGUE,b.fatigue_level)}</div>
        <div><div class="k">精神头</div>
          <div class="v" style="font-size:19px;margin:2px 0 6px">${esc(b.wake_level||'—')}</div>
          ${bar(b.wake)}${picks('wake',WAKE,b.wake_level)}</div>
        <div><div class="k">性欲</div>
          <div class="v" style="font-size:19px;margin:2px 0 6px">${esc(b.libido_level||'—')}</div>
          ${bar(b.libido)}${picks('libido',LIBIDO,b.libido_level)}</div>
      </div>
      ${b.body_line?`<div class="mut" style="margin-top:10px">${esc(b.body_line)}</div>`:''}
      <div class="mut" style="margin-top:8px">点档位直接设成那一档；她下次开口看到的就是这个词。</div>
    </div>`;

    // 变动明细不在这里列了 —— 挪到记忆页，跟着那一轮 L0 一起显示。
    // 脱离原话的「0.40→0.42」看不出发生了什么，留个指路就行。
    h+=`<div class="card"><div class="k">身体变动</div><div class="mut">她每报一次 <code>[[state:...]]</code>，就会记在那一轮 L0 上。去「记忆」页看某条 L0，下面会多一行「身体」。</div></div>`;
    h+=`<div class="card"><div class="k">她正在做什么</div><div>${esc(b.activity||'—')}</div></div>`;
    $('#mood').innerHTML=h;
  }
  if(!$('#memory').hidden){
    const m=await j('/api/memory?per_tier='+encodeURIComponent(memPerTier));
    const st=m.stats||{};
    const tiers=st.tiers||{};
    const l3=st.l3_status||{};
    const stat=(label,n)=>`<div><div class="k">${label}</div><div class="v">${n||0}</div></div>`;
    let h=`<div class="card"><div class="k">记忆 · ${m.count} 条</div>
      <div class="grid" style="margin-top:8px">${stat('L1 总结',tiers.L1)}${stat('L2 判断',tiers.L2)}${stat('L3 事件',tiers.L3)}${stat('进行中',l3.open)}${stat('已结束',l3.closed)}${stat('片段',l3.standalone)}${stat('沉睡',l3.dormant)}${stat('L4 核心',tiers.L4)}</div>
      <div id="memcand" style="margin:10px 0"></div>
      <div style="margin:10px 0"><input id="memq" placeholder="搜标题 / 内容…" style="background:#0b0f13;border:1px solid #232a33;color:#e6edf3;border-radius:8px;padding:7px 10px;width:260px" oninput="renderMem()"></div>
      <div style="margin:8px 0;display:flex;align-items:center;gap:8px">
        <span class="mut">每层取</span>
        <input type="range" min="20" max="500" step="10" value="${memPerTier}"
          oninput="document.getElementById('memlimit').textContent=this.value"
          onchange="memPerTier=Number(this.value);load()" style="width:200px">
        <span id="memlimit">${memPerTier}</span>
        <span class="mut">条（共 ${m.count} 条）</span>
      </div>
      <div style="margin:6px 0">
        <button onclick="memTier='';memStatus='';renderMem()">全部</button>
        <button onclick="memTier='L0';memStatus='';renderMem()">L0 原话</button>
        <button onclick="memTier='L1';memStatus='';renderMem()">L1 总结</button>
        <button onclick="memTier='L2';memStatus='';renderMem()">L2 判断</button>
        <button onclick="memTier='L3';memStatus='';renderMem()">L3 事件</button>
        <button onclick="memTier='L4';memStatus='';renderMem()">L4 核心</button>
      </div>
      <div id="memstatus" style="margin:6px 0;display:${memTier==='L3'?'block':'none'}">
        <button onclick="memTier='L3';memStatus='open';renderMem()">进行中</button>
        <button onclick="memTier='L3';memStatus='closed';renderMem()">已结束</button>
        <button onclick="memTier='L3';memStatus='standalone';renderMem()">片段</button>
        <button onclick="memTier='L3';memStatus='dormant';renderMem()">沉睡</button>
        <button onclick="memTier='L3';memStatus='archived';renderMem()">归档</button>
      </div>
      <div id="memlist"></div></div>`;
    $('#memory').innerHTML=h;
    window.__memItems=m.items||[];
    renderMem();
    void loadCandidates();
  }
  if(!$('#persona').hidden && !window.__coreLock){
    const p=await j('/api/persona');
    const st=await j('/api/style');
    const _b=(p.blocks||{});
    const _chars=(a)=>((a||[]).reduce((n,x)=>n+String(x.body||"").length,0)||0);
    let h=`<div class="card"><div class="k">人格设定</div>
      <div class="pstat">
        <div><div class="k">我自己</div>
          <div class="v">${(_b.self||[]).length}<small>小节 · ${_chars(_b.self)} 字</small></div></div>
        <div><div class="k">我眼中的他</div>
          <div class="v">${_chars(_b.him)}<small>字</small></div></div>
        <div><div class="k">关系</div>
          <div class="v">${(_b.us||[]).length}<small>小块 · ${_chars(_b.us)} 字</small></div></div>
      </div></div>`;
    if(st.proposal && st.proposal.style){
      h+=`<div class="card" style="border-color:#d29922"><div class="k">风格提议（待确认）</div>
        <div class="mut" style="margin:6px 0">${esc(st.proposal.reason||'')}</div>
        <div class="section-title">现在</div>${mdToHtml(st.current||'')}
        <div class="section-title">提议</div>${mdToHtml(st.proposal.style||'')}
        <button onclick="applyStyle()">应用</button> <button onclick="dismissStyle()">忽略</button></div>`;
    }
    const blk=(p.blocks||{});
    const secHtml=(list)=>(list||[]).map(x=>`<div class="psec"><div class="psec-title">${esc(x.title)}</div><div class="psec-body">${x.body?mdToHtml(x.body):'<span class="mut">（空）</span>'}</div></div>`).join('');
    h+=`<div class="pcard self">
      <div class="pcard-head"><span class="bar3"></span><span class="t">我自己</span>
        <span class="sub">${_chars(blk.self)} 字</span>
        <button onclick="editCore()">编辑</button></div>
      <div class="pcard-body">
      ${secHtml(blk.self)||'<div class="mut">（空）</div>'}
      <div id="coreEditWrap" hidden>
        <textarea id="coreText" onfocus="window.__coreLock=true" oninput="window.__coreLock=true" style="width:100%;height:340px;background:#0b0f13;border:1px solid #232a33;color:#e6edf3;border-radius:8px;padding:10px;font-family:ui-monospace,Consolas,monospace;font-size:13px;line-height:1.6">${esc(p.constitution||'')}</textarea>
        <div style="margin-top:8px"><button onclick="saveCore()">保存</button> <button onclick="cancelCore()">取消</button> <span id="coreMsg" class="mut"></span></div>
        <div class="mut" style="margin-top:6px">只改这几节，关系两节不在这里。</div>
      </div></div></div>`;
    // 第二块：我眼中的他
    h+=`<div class="pcard him">
      <div class="pcard-head"><span class="bar3"></span><span class="t">我眼中的他</span>
        <span class="sub">${String(p.user_profile||"").length} 字</span>
        <button onclick="editPersonaField('user_profile')">编辑</button></div>
      <div class="pcard-body">
      <div class="psec">
      <div id="profilePreview" class="psec-body">${p.user_profile?mdToHtml(p.user_profile):'<span class="mut">（还没形成）</span>'}</div>
      </div>
      <div id="profileEditWrap" hidden>
        <textarea id="profileText" style="width:100%;height:280px;background:#0b0f13;border:1px solid #232a33;color:#e6edf3;border-radius:8px;padding:10px;font-family:ui-monospace,Consolas,monospace;font-size:13px;line-height:1.6">${esc(p.user_profile||'')}</textarea>
        <div style="margin-top:8px"><button onclick="savePersonaField('user_profile')">保存</button> <button onclick="cancelPersonaField('user_profile')">取消</button> <span id="profileMsg" class="mut"></span></div>
        <div class="mut" style="margin-top:6px">只改「我眼中的他」，不会动核心设定。</div>
      </div></div></div>`;
    // 第三块：关系（最近关系 + 我们之间）。只从 blocks.us 取，不要另读一份旧字段。
    h+=`<div class="pcard us">
      <div class="pcard-head"><span class="bar3"></span><span class="t">关系</span>
        <span class="sub">${_chars(blk.us)} 字</span></div>
      <div class="pcard-body">
      ${secHtml(blk.us)||'<div class="mut">（还没复盘）</div>'}
      </div></div>`;
    const rv=await j('/api/review');
    if((rv.items||[]).length){
      h+=`<div class="card" style="border-color:#d29922"><div class="k">人格复盘 · ${rv.count} 条待确认</div>`;
      for(const it of rv.items){
        h+=`<div style="margin:8px 0;border-bottom:1px solid #1e252e;padding-bottom:8px">
          <span class="badge ok">${esc(it.target)}</span> <b>${esc(it.op)}</b>
          ${it.from?`<div class="mut">旧：${esc(it.from)}</div>`:''}
          <div>新：${esc(it.text)}</div>
          <div class="mut">${esc(it.reason||'')}</div>
          <div style="margin-top:6px"><button onclick="reviewApply('${encodeURIComponent(it.id)}')">应用</button>
          <button onclick="reviewReject('${encodeURIComponent(it.id)}')">忽略</button></div>
        </div>`;
      }
      h+='</div>';
    }
    // 复盘会话的思考过程：只有 raw 日志里有（会话文件不存 reasoning）。
    // 排查「它为什么这么写」就靠这个。
    h+=`<div class="card"><div class="k">复盘思考过程</div>
      <div class="mut" style="margin:6px 0">点任务名，看它最近一次是怎么想的。</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        ${[['style','风格'],['relationship','关系'],['profile','画像'],['review','人格']]
          .map(([t,cn])=>`<button onclick="showThinking('${t}')">${cn}</button>`).join('')}
        <button onclick="showChatThinking()">日常对话</button>
      </div>
      <div id="thinkingBox" class="mut" style="margin-top:10px">${
        window.__thinking ? thinkingHtml(window.__thinking.d) : ''
      }</div>
    </div>`;
    $('#persona').innerHTML=h;
  }
  if(!$('#guests').hidden){
    const g=await j('/api/guests');
    let h=`<div class="card"><div class="k">群友 · ${g.profiles.length} 人</div><div class="mut" style="margin-top:4px">按亲密度/消息数排序</div></div>`;
    if(!g.profiles.length) h+='<div class="card"><div class="mut">还没有群友记录</div></div>';
    for(const p of g.profiles){
      h+=`<div class="card"><div class="grid"><div><div class="k">称呼</div><div class="v">${esc(p.name||'（没名字）')}</div></div>
        <div><div class="k">QQ</div><div class="v">${esc(p.user_id)}</div></div>
        <div><div class="k">消息</div><div class="v">${p.msg_count}</div></div>
        <div><div class="k">亲密度</div><div class="v">${p.affinity.toFixed(1)}</div></div></div>
        ${p.profile?`<div class="mut" style="margin-top:8px">${esc(p.profile)}</div>`:''}</div>`;
    }
    $('#guests').innerHTML=h;
  }
  if(!$('#notebook').hidden){
    const n=await j('/api/notebook');
    const threads=Array.isArray(n.open_threads)?n.open_threads:[];
    const statusCn={open:'进行中',closed:'已结束',standalone:'片段',dormant:'沉睡'};
    let h='';
    if(threads.length){
      h+=`<div class="card"><div class="k">还没完的事（${threads.length}）</div>`;
      for(const t of threads.slice(0,8)){
        const ts=Number(t.last_seen_at||0);
        const day=ts?new Date(ts*1000).toLocaleDateString('zh-CN'):'';
        h+=`<div style="margin:8px 0;border-bottom:1px solid #1e252e;padding-bottom:6px"><span class="badge ok">${esc(statusCn[t.status]||t.status||'')}</span> <b>${esc(t.title||'')}</b> <span class="mut">${esc(day)}</span> <button style="float:right" onclick="closeThread(${Number(t.id)||0}, this)">结束</button></div>`;
      }
      h+='</div>';
    }
    h+=`<div class="card"><div class="k">她的便签（${n.notes.length}）</div>`;
    if(!n.notes.length) h+='<div class="mut">还没有便签</div>';
    for(const note of n.notes) h+=`<div style="margin:8px 0;border-bottom:1px solid #1e252e;padding-bottom:6px"><span class="mut">${esc(note.date||'')}</span> ${esc(note.text||'')}</div>`;
    h+='</div>';
    h+=`<div class="card"><div class="k">日记（${n.diary.length}）</div>`;
    if(!n.diary.length) h+='<div class="mut">今天还没写</div>';
    for(const d of n.diary){
      h+=`<div style="margin:10px 0"><span class="mut">${esc(d.date||'')}</span>`;
      // 用服务端渲染好的连贯叙述（正文 + 变化 + 没想清 + 关系）
      if(d.line) h+=`<div style="margin-top:3px">${esc(d.line)}</div>`;
      else if(d.text) h+=`<div style="margin-top:3px">${esc(d.text)}</div>`;
      h+='</div>';
    }
    h+='</div>';
    $('#notebook').innerHTML=h;
  }
  if(!$('#proactive').hidden){
    const p=await j('/api/proactive');
    let h=`<div class="card"><div class="k">主动唤醒 · ${p.enabled?'<span class="badge ok">开</span>':'<span class="badge bad">关</span>'}</div>
      <div class="grid" style="margin-top:10px">
        <div><div class="k">时间窗</div><div class="v">${p.startHour ?? 8}:00 – ${p.endHour ?? 23}:00</div></div>
        <div><div class="k">间隔</div><div class="v">${p.minGapMinutes ?? 30} – ${p.maxGapMinutes ?? 180} 分钟</div></div>
        <div><div class="k">静默比例</div><div class="v">${p.silentRatio ?? 40}%</div></div>
        <div><div class="k">允许发言</div><div class="v">${p.talkEnabled?'是':'否'}</div></div>
      </div>
      <div style="margin-top:12px">
        <button onclick="setProactive({enabled:true,talkEnabled:true})">开</button>
        <button onclick="setProactive({enabled:false})">关</button>
        <button onclick="setProactive({startHour:8,endHour:24})">8–24 点</button>
        <button onclick="setProactive({startHour:8,endHour:23})">8–23 点</button>
      </div>
      <div class="mut" style="margin-top:8px">到点由记忆服务写唤醒事件，桥接生成一句话；静默事件不发。</div></div>`;
    $('#proactive').innerHTML=h;
  }
  if(!$('#stickers').hidden){
    const st=await j('/api/stickers');
    const items=st.items||st.user_items||[];
    window.__stickerData=Object.fromEntries(items.map(it=>[it.file,it]));
    let h='<div class="card"><div class="k">分类统计</div><div style="margin-top:8px">';
    for(const [k,v] of Object.entries(st.categories)) h+=`<span class="tag">${esc(k)} ${v.user}/${v.total}</span> `;
    h+='</div></div>';
    h+=`<div class="card"><div class="k">表情库（${items.length} 张）</div>${st.hidden_images?`<div class="mut" style="margin:4px 0">另有 ${st.hidden_images} 张旧图片没有表情标识，已隐藏。</div>`:''}
      <div class="sticker-toolbar">
        <button id="stickerSemanticsBtn" disabled onclick="stickerEditSemanticsSelected()">修改语义</button>
        <button id="stickerDeleteBtn" disabled onclick="stickerArmDelete()">删除</button>
        <span id="stickerSelHint" class="mut">先点一张表情</span>
      </div>
      <div class="items sticker-grid" style="margin-top:10px">`;
    for(let i=0;i<items.length;i++){
      const it=items[i];
      const shown=[it.label, it.caption].filter(Boolean).join(' · ');
      h+=`<div class="item sticker-item" data-file="${attr(it.file)}" data-name="${attr(shown || it.file)}" onclick="stickerSelect(this)">
        <img class="thumb" src="/api/sticker?file=${encodeURIComponent(it.file)}">
        <div class="sticker-label">${esc(it.label || '未命名')}</div>
        <div class="mut" style="font-size:12px">${it.meta_status === 'reviewed' ? '已整理' : '待整理'}</div>
        <div class="sticker-tags">${stickerFacetHtml(it)}</div>
        <button class="sticker-x" hidden onclick="stickerConfirmDelete(event,this)">×</button>
      </div>`;
    }
    h+='</div></div>';
    $('#stickers').innerHTML=h;
  }
  if(!$('#lexicon').hidden){
    const lx=await j('/api/lexicon');
    window.__lexEntries=lx.entries||[];
    let h=`<div class="card"><div class="k">词库 · ${window.__lexEntries.length} 条</div>
      <div style="margin:10px 0">
        <input id="lexTerm" placeholder="词" style="background:#0b0f13;border:1px solid #232a33;color:#e6edf3;border-radius:8px;padding:7px 10px;width:150px">
        <input id="lexMeaning" placeholder="意思" style="background:#0b0f13;border:1px solid #232a33;color:#e6edf3;border-radius:8px;padding:7px 10px;width:320px">
        <input id="lexAliases" placeholder="别名，逗号分隔（可选）" style="background:#0b0f13;border:1px solid #232a33;color:#e6edf3;border-radius:8px;padding:7px 10px;width:190px">
        <select id="lexCat" style="background:#0b0f13;border:1px solid #232a33;color:#e6edf3;border-radius:8px;padding:7px 10px"><option value="meme">网络梗</option><option value="buzzword">热门词</option><option value="fandom">角色/IP</option><option value="abbreviation">缩写</option><option value="slang">群黑话</option></select>
        <select id="lexStatus" style="background:#0b0f13;border:1px solid #232a33;color:#e6edf3;border-radius:8px;padding:7px 10px"><option value="stable">稳定</option><option value="hot">热门</option><option value="fresh">新词</option><option value="archived">过气</option></select>
        <button onclick="lexAdd()">添加</button>
      </div>
      <div style="margin:8px 0"><button onclick="lexFilter='all';renderLex()">全部</button> <button onclick="lexFilter='slang';renderLex()">群黑话</button> <button onclick="lexFilter='meme';renderLex()">网络梗</button> <button onclick="lexFilter='buzzword';renderLex()">热门词</button> <button onclick="lexFilter='fandom';renderLex()">角色/IP</button> <button onclick="lexFilter='abbreviation';renderLex()">缩写</button></div>
      <div id="lexlist"></div></div>`;
    $('#lexicon').innerHTML=h;
    renderLex();
  }
  if(!$('#logs').hidden){
    const data=await j('/api/logs?name='+logName);
    let h=`<div class="card"><div class="k">日志</div>
      <div style="margin:8px 0"><button onclick="setLog('bridge')">桥接</button> <button onclick="setLog('selfwake')">主动开口</button> <button onclick="setLog('bili')">B站值班</button> <button onclick="setLog('dsh')">DSH 错误</button></div>
      <pre id="logbox">${esc(data.text)}</pre></div>`;
    $('#logs').innerHTML=h;
  }
  if(!$('#interests').hidden){
    const it=await j('/api/interests');
    const s=it.state||{};
    let h=`<div class="card"><div class="k">自主刷 B 站</div><div class="v">今天 ${s.rounds||0} 轮 · 分享 ${s.shares||0} 次${s.last_run?(' · 上次 '+new Date(s.last_run*1000).toLocaleString('zh-CN',{hour12:false})):''}</div></div>`;
    h+=`<div class="card"><div class="k">兴趣清单（${it.interests.length}）</div>`;
    for(const i of it.interests) h+=`<div style="margin:6px 0"><span class="tag">${esc(i.topic)}</span> <span class="mut">权重 ${i.weight}${i.evidence?(' · '+esc(i.evidence)):''}</span></div>`;
    h+='</div>';
    $('#interests').innerHTML=h;
  }
  if(!$('#bili').hidden){
    const f=await j('/api/bili/feed'); const qr=await j('/api/bili/qr/status');
    const b=f.login;
    let h=`<div class="card"><div class="k">B 站</div><div class="v">${badge(b.logged_in,'已登录','未登录')} <span class="mut">${b.uid?('UID '+b.uid):''}</span></div>`;
    h+=`<div class="mut" style="margin-top:6px">看过的 ${f.seen.length} 条 · 自主刷笔记 ${f.notes.length} 轮</div></div>`;
    h+=`<div class="card"><div class="k">看过的视频</div>`;
    for(const v of f.seen){
      const mark = v.status==='挑了' ? '<span class="badge ok">挑了</span>' : '<span class="badge warn">跳过</span>';
      h+=`<div class="video-row">${mark} <a href="${v.url}" target="_blank">${esc(v.title)}</a><div class="video-meta">${esc(v.date)}${v.up?(' · '+esc(v.up)):''}</div></div>`;
    }
    if(!f.seen.length) h+='<div class="mut">还没有记录</div>';
    h+='</div>';
    if(f.activities && f.activities.length){
      h+=`<div class="card"><div class="k">刷完留下的记录（${f.activities.length}）</div>`;
      for(const a of f.activities){
        const t=Number(a.time||0)?new Date(Number(a.time)*1000).toLocaleString('zh-CN',{hour12:false}):'';
        h+=`<div style="margin:8px 0;border-bottom:1px solid #1e252e;padding-bottom:6px"><span class="mut">${esc(t)}</span> <span class="badge ok">B站</span> ${esc(a.detail||'')}`;
        if(a.summary) h+=`<div class="mut" style="margin-top:3px">讲了什么：${esc(a.summary)}</div>`;
        if(a.thought) h+=`<div class="mut" style="margin-top:3px">想法：${esc(a.thought)}</div>`;
if(a.insight) h+=`<div style="margin-top:3px">感悟：${esc(a.insight)}</div>`;
        if(a.l3_id) h+=`<div class="mut" style="margin-top:3px">已生成 L3 #${a.l3_id}</div>`;
        h+='</div>';
      }
      h+='</div>';
    }
    h+=`<div class="section-title">刷到并记下的</div>`;
    for(const n of f.notes){
      const parts = n.head.split(' · ');
      const when = parts[0] || '';
      const topic = parts.slice(1).join(' · ') || n.head;
      h+=`<div class="note"><div class="note-title">${esc(topic)}</div><div class="note-sub">${esc(when)} · ${n.videos.length} 个视频</div>`;
      for(const v of n.videos){
        h+=`<div class="video-item"><a href="${v.url}" target="_blank">${esc(v.title)}</a>${v.why?`<div class="why">${esc(v.why)}</div>`:''}</div>`;
      }
      if(n.thought) h+=`<div class="thought">${esc(n.thought)}</div>`;
      h+='</div>';
    }
    if(!f.notes.length) h+='<div class="mut">还没有笔记</div>';
    if(f.interests.length){
      h+=`<div class="card"><div class="k">关注方向</div><div style="margin-top:8px">`;
      for(const i of f.interests) h+=`<span class="tag">${esc(i.topic)} · ${i.weight}</span> `;
      h+='</div></div>';
    }
    const img = qr.qr_ready ? `<img src="/api/bili/qr.png?v=${qr.mtime}" style="width:220px;height:220px;background:#fff;border-radius:10px;padding:6px">` : '<span class="mut">还没有二维码</span>';
    h+=`<div class="card"><details><summary class="k">登录 / 扫码（当前：${esc(qr.state)}）</summary><div style="margin:10px 0">${img}</div><button onclick="startQr()">生成 / 刷新二维码</button></details></div>`;
    $('#bili').innerHTML=h;
  }
}
async function restartBridge(){ await fetch('/api/bridge/restart',{method:'POST'}); setTimeout(load,1500); }
async function setProactive(body){ const r=await fetch('/api/proactive',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}); const j=await r.json(); if(!j.ok&&j.error) alert(j.error); load(); }
async function applyStyle(){ const r=await fetch('/api/style/apply',{method:'POST'}); const j=await r.json(); alert(j.message||j.error||'已处理'); load(); }
async function dismissStyle(){ const r=await fetch('/api/style/dismiss',{method:'POST'}); const j=await r.json(); alert(j.message||'已忽略'); load(); }
// 思考过程渲染。抽成函数是因为面板每 10 秒整页重渲染一次，
// 内容要能从缓存里放回去 —— 否则看几秒就被刷掉。
function thinkingHtml(d){
  if(!d) return '';
  if(!d.ok){
    return `<span class="mut">${esc(d.error || '没有记录')}</span>`;
  }
  // 有 total 就说清「显示几段 / 一共几段」，不然会以为这就是全部
  const more = (d.total && d.total > (d.steps||0))
    ? `（显示最近 ${d.steps} 段，共 ${d.total} 段）`
    : `（共 ${d.steps||0} 段）`;
  return `<div class="mut" style="margin-bottom:6px">${esc(d.file||'')} · ${esc(d.when||'')} · ${more} · ${d.chars||0} 字</div>`
    + `<pre style="white-space:pre-wrap;font-size:12.5px;line-height:1.6;max-height:70vh;overflow:auto;background:#0b0f13;border:1px solid #232a33;border-radius:8px;padding:10px">${esc(d.text||'')}</pre>`
    + `<div style="margin-top:6px"><button onclick="closeThinking()">关闭</button></div>`;
}

async function showThinking(task){
  const box=document.getElementById('thinkingBox');
  if(!box) return;
  box.textContent='读取中…';
  try{
    const d=await j('/api/review/thinking?task='+encodeURIComponent(task));
    window.__thinking={task, d};
    // 这一块不重新 load()，就地更新；关掉之后才恢复自动刷新
    box.innerHTML=thinkingHtml(d);
  }catch(e){
    box.textContent='读取失败';
  }
}

async function showChatThinking(){
  const box=document.getElementById('thinkingBox');
  if(!box) return;
  box.textContent='读取中…';
  try{
    const d=await j('/api/chat/thinking?turns=30');
    if(!d.ok){ window.__thinking={task:'chat', d}; box.innerHTML=thinkingHtml(d); return; }
    d.file=`会话 ${d.session}`;
    window.__thinking={task:'chat', d};
    box.innerHTML=thinkingHtml(d);
  }catch(e){ box.textContent='读取失败'; }
}

function closeThinking(){
  window.__thinking=null;
  load();
}
async function reviewApply(id){ const r=await fetch('/api/review/apply',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:decodeURIComponent(id)})}); const j=await r.json(); alert(j.ok?'已应用':(j.error||'应用失败')); load(); }
async function reviewReject(id){ const r=await fetch('/api/review/reject',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:decodeURIComponent(id)})}); const j=await r.json(); if(!j.ok) alert(j.error||'操作失败'); load(); }
function setLog(n){ logName=n; load(); }
async function startQr(){ await fetch('/api/bili/qr/start',{method:'POST'}); setTimeout(load,1500); }
function stickerFacetHtml(it){
  const groups=[['identity',it.identity],['action',it.action],['expression',it.expression],['generic',it.generic]];
  const parts=[];
  for(const [kind,values] of groups){
    for(const value of (values||[]).slice(0,4)){
      parts.push(`<span class="tag facet-${kind}">${esc(value)}</span>`);
    }
  }
  return parts.length?parts.join(' '):'<span class="mut">未标注</span>';
}
let stickerSelected=null;
function stickerSelect(card){
  document.querySelectorAll('#stickers .sticker-item.selected').forEach(el=>el.classList.remove('selected'));
  document.querySelectorAll('#stickers .sticker-x').forEach(el=>el.hidden=true);
  card.classList.add('selected');
  stickerSelected={file:card.dataset.file,card};
  for(const id of ['stickerSemanticsBtn','stickerDeleteBtn']){
    const el=document.getElementById(id); if(el) el.disabled=false;
  }
  const hint=document.getElementById('stickerSelHint');
  if(hint) hint.textContent=`已选 ${card.dataset.name||card.dataset.file}`;
}
function stickerClearSelection(){
  document.querySelectorAll('#stickers .sticker-item.selected').forEach(el=>el.classList.remove('selected'));
  document.querySelectorAll('#stickers .sticker-x').forEach(el=>el.hidden=true);
  stickerSelected=null;
  for(const id of ['stickerSemanticsBtn','stickerDeleteBtn']){
    const el=document.getElementById(id); if(el) el.disabled=true;
  }
  const hint=document.getElementById('stickerSelHint');
  if(hint) hint.textContent='先点一张表情';
}
function stickerEditSemanticsSelected(){
  if(!stickerSelected){ alert('先点一张表情'); return; }
  const it=(window.__stickerData||{})[stickerSelected.file]||{};
  document.getElementById('stickerSemLabel').value=it.label||'';
  document.getElementById('stickerSemIdentity').value=(it.identity||[]).join(', ');
  document.getElementById('stickerSemAction').value=(it.action||[]).join(', ');
  document.getElementById('stickerSemExpression').value=(it.expression||[]).join(', ');
  document.getElementById('stickerSemGeneric').value=(it.generic||[]).join(', ');
  document.getElementById('stickerSemanticModal').hidden=false;
  setTimeout(()=>document.getElementById('stickerSemLabel').focus(),0);
}
function stickerSemanticClose(){
  document.getElementById('stickerSemanticModal').hidden=true;
}
async function stickerSemanticSave(){
  if(!stickerSelected) return;
  const split=(id)=>document.getElementById(id).value.split(/[,，、\s]+/).map(x=>x.trim()).filter(Boolean);
  const body={
    file:stickerSelected.file,
    label:document.getElementById('stickerSemLabel').value.trim(),
    identity:split('stickerSemIdentity'),
    action:split('stickerSemAction'),
    expression:split('stickerSemExpression'),
    generic:split('stickerSemGeneric'),
  };
  const r=await fetch('/api/stickers/semantics',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const j=await r.json();
  if(!j.ok){ alert(j.error||'保存失败'); return; }
  stickerSemanticClose();
  stickerClearSelection();
  load();
}
function stickerArmDelete(){
  if(!stickerSelected){ alert('先点一张表情'); return; }
  document.querySelectorAll('#stickers .sticker-x').forEach(el=>el.hidden=true);
  const x=stickerSelected.card.querySelector('.sticker-x');
  if(x) x.hidden=false;
  const hint=document.getElementById('stickerSelHint');
  if(hint) hint.textContent='再点 × 确认删除';
}
async function stickerConfirmDelete(ev,btn){
  if(ev) ev.stopPropagation();
  if(!stickerSelected) return;
  const file=stickerSelected.file;
  const r=await fetch('/api/stickers/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({file})});
  const j=await r.json();
  if(!j.ok){ alert(j.error||'删除失败'); return; }
  stickerClearSelection();
  load();
}
// 表情/词库有输入框，不参与 10 秒轮询，避免把正在输入的内容顶掉
setInterval(()=>{
  if(curSub==='stickers' || curSub==='lexicon') return;
  // 正在看复盘思考时不刷 —— 整页重渲染会把读一半的内容冲掉
  if(window.__thinking) return;
  const el=document.activeElement;
  if(el && ['INPUT','TEXTAREA','SELECT'].includes(el.tagName)) return;
  load();
},10000);
load();
