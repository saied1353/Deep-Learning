'use strict';
const app = document.getElementById('app');
const route = location.pathname;
const isAdmin = route === '/admin';
const isDesk = route === '/desk';
const deskId = Number(new URLSearchParams(location.search).get('id') || 1);
const labels = {ready:'পরের টোকেনের অপেক্ষা',called:'শিক্ষার্থী আসার অপেক্ষা',serving:'সেবা চলছে',held:'সেবা সাময়িক স্থগিত'};
let state = null, updating = false, issuing = false, serverOffset = 0, messageTimer;
const uid = () => crypto.randomUUID ? crypto.randomUUID() : Date.now()+'-'+Math.random().toString(36).slice(2);
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function message(text) { document.getElementById('message').textContent=text; clearTimeout(messageTimer); messageTimer=setTimeout(()=>document.getElementById('message').textContent='',7000); }
async function api(path, body, role) {
  const headers={};
  if(body!==undefined) headers['Content-Type']='application/json';
  if(role && sessionStorage.getItem('aq-key-'+role)) headers.Authorization='Bearer '+sessionStorage.getItem('aq-key-'+role);
  const response=await fetch(path,{method:body===undefined?'GET':'POST',headers,body:body===undefined?undefined:JSON.stringify(body),signal:AbortSignal.timeout(12000)});
  const data=await response.json();
  if(!response.ok) { if(response.status===401 && role)sessionStorage.removeItem('aq-key-'+role); throw new Error(data.error || 'Request failed'); }
  return data;
}
function pairing(role) {
  return `<form class="pairing" data-role="${role}"><label for="key-${role}">${role} pairing key</label><input id="key-${role}" type="password" autocomplete="off" placeholder="স্থানীয় config-এর key"><button type="submit">সংযোগ করুন</button></form>`;
}
function cards(ids) {
  return `<div class="desks">${ids.map(id=>`<article class="desk" data-desk="${id}"><small>DESK ${id}</small><div class="token">—</div><div class="state">প্রস্তুত</div><div class="clock"></div>${isAdmin?`<div class="demo-controls" hidden><button data-sensor="arrived">শিক্ষার্থী এসেছে</button><button data-sensor="departed">শিক্ষার্থী চলে গেছে</button></div><div class="support"><button class="mini" data-action="pause">Pause</button><button class="mini" data-action="hold">Hold</button><button class="mini" data-action="no_show">No-show</button><button class="mini" data-action="resolve">সেবা শেষ নিশ্চিত করুন</button></div>`:''}${!isDesk?`<a href="/desk?id=${id}" target="_blank" rel="noopener">ডেস্কের display খুলুন ↗</a>`:''}</article>`).join('')}</div>`;
}
if(route==='/'){
  app.innerHTML='<section class="hero"><div class="eyebrow">University accounts office</div><h1>আপনার পালা, আপনার ডেস্ক।</h1><p>একটি টোকেন নিন। ডিসপ্লেতে আপনার নম্বর এলে নির্দিষ্ট ডেস্কে যান।</p></section><div class="tiles"><a class="tile" href="/kiosk"><span>01 / ENTRY</span><h2>টোকেন মেশিন</h2><p>প্রতি চাপে একটি slip। নম্বর 1 থেকে 500।</p></a><a class="tile" href="/board"><span>02 / WAITING AREA</span><h2>এক ডেস্কের ডিসপ্লে</h2><p>কোন টোকেন কোন ডেস্কে, একসঙ্গে দেখুন।</p></a><a class="tile" href="/admin"><span>03 / SUPPORT</span><h2>পরীক্ষা ও সহায়তা</h2><p>Demo camera events, ব্যতিক্রম ও history।</p></a></div>';
} else if(route==='/kiosk'){
  app.innerHTML='<section class="kiosk"><div class="eyebrow">Self-service token machine</div><h1>টোকেন নিতে button চাপুন</h1><p>একবার চাপুন, একটি slip নিন। ডাক এলে ৩০ সেকেন্ডের মধ্যে ডেস্কে যান।</p><div class="tag" id="batch">ব্যাচ 1 · 1–500</div><button class="issue" id="issue">টোকেন নিন</button><p id="issue-note" class="muted">সংযোগ হচ্ছে…</p><div class="receipt" id="receipt" hidden></div><div id="kiosk-pair" hidden>'+pairing('kiosk')+'</div></section>';
  document.getElementById('issue').addEventListener('click', issueTicket);
} else {
  if(isDesk && !(deskId>=1 && deskId<=1 && Number.isInteger(deskId))){app.textContent='শুধু ডেস্ক 1 ব্যবহার করুন।';throw new Error('Invalid desk');}
  if(isDesk) app.classList.add('single');
  app.innerHTML=`<div class="eyebrow">${isAdmin?'Operations & test console':'Now serving'}</div><h1>${isAdmin?'ডেস্কের অবস্থা ও সহায়তা':isDesk?'ডেস্ক '+deskId:'আপনার টোকেন কোন ডেস্কে?'}</h1><p class="lead muted">${isAdmin?'স্বাভাবিক সেবা স্বয়ংক্রিয়। নিচের controls পরীক্ষা ও ব্যতিক্রম সামলানোর জন্য।':'নিজের টোকেন নম্বর দেখে নির্দিষ্ট ডেস্কে যান।'}</p><div class="toolbar"><span class="tag" id="batch"></span><span class="tag" id="waiting-count"></span><span class="tag" id="served-count"></span></div><div id="access" hidden>${pairing(isAdmin?'admin':'display')}</div>${isAdmin?'<div class="notice" id="demo-notice" hidden>DEMO: button-গুলো camera event অনুকরণ করে। আসল camera সংযুক্ত নয়।</div>':''}${cards(isDesk?[deskId]:[1])}${isAdmin?'<button id="pair-depart" hidden>ডেস্ক 1 ও 2 একসঙ্গে খালি — Demo</button>':''}${!isDesk?'<section class="waiting"><h2>অপেক্ষমাণ টোকেন</h2><div class="waiting-list" id="waiting"></div></section>':''}${isAdmin?'<section><h2>ফিরে আসা শিক্ষার্থী / Printer সমস্যা</h2><div id="exceptions"></div></section><section><h2>সাম্প্রতিক history</h2><div class="table-wrap"><table><thead><tr><th>সময়</th><th>ঘটনা</th><th>ডেস্ক</th><th>টোকেন</th></tr></thead><tbody id="history"></tbody></table></div></section>':''}`;
}
document.addEventListener('submit', e=>{
  if(!e.target.matches('.pairing'))return;
  e.preventDefault(); const role=e.target.dataset.role;
  sessionStorage.setItem('aq-key-'+role,e.target.querySelector('input').value.trim());
  e.target.querySelector('input').value=''; message('Pairing key এই tab-এ রাখা হয়েছে।'); refresh();
});
document.addEventListener('keydown', e=>{
  if(e.target.id==='issue' && e.repeat && ['Enter',' '].includes(e.key))e.preventDefault();
});
document.addEventListener('click', async e=>{
  const button=e.target.closest('button'); if(!button)return;
  const card=button.closest('[data-desk]');
  try{
    if(button.id==='print-receipt'){window.print();return;}
    if(button.id==='pair-depart'){
      const events=[1,2].map(id=>({desk_id:id,call_id:state.desks.find(d=>d.id===id).call_id,kind:'departed',event_id:uid()}));
      await api('/api/demo/events',{events},'admin');
    } else if(button.dataset.sensor && card){
      const d=state.desks.find(d=>d.id===Number(card.dataset.desk));
      await api('/api/demo/events',{events:[{desk_id:d.id,call_id:d.call_id,kind:button.dataset.sensor,event_id:uid()}]},'admin');
    } else if(button.dataset.action){
      const d=card?state.desks.find(d=>d.id===Number(card.dataset.desk)):null;
      await api('/api/admin/action',{action:button.dataset.action,desk_id:d?.id,call_id:d?.call_id,ticket_id:Number(button.dataset.ticket)||undefined},'admin');
    } else return;
    await refresh();
  }catch(error){message(error.message);}
});
async function issueTicket(){
  if(issuing)return; issuing=true; const button=document.getElementById('issue');button.disabled=true;
  const requestId=sessionStorage.getItem('aq-pending-issue')||uid();sessionStorage.setItem('aq-pending-issue',requestId);
  try{
    const result=await api('/api/issue',{request_id:requestId},'kiosk');
    sessionStorage.removeItem('aq-pending-issue');
    const t=result.ticket, receipt=document.getElementById('receipt'); receipt.hidden=false;
    receipt.innerHTML=`<small>ACCOUNTS OFFICE</small><div class="token">${t.number}</div><p>ব্যাচ ${t.batch} · Ticket ID ${t.id}</p><p>${result.error?'Printer সমস্যা — সহায়তা নিন':state.demo?'DEMO SLIP · আসল printer সংযুক্ত নয়':'Slip সংগ্রহ করুন; না বের হলে সহায়তা নিন।'}</p>${state.demo?'<button id="print-receipt">Browser দিয়ে print</button>':''}`;
    if(result.error)message(result.error);
  }catch(error){message(error.message+' — আবার চাপলে একই request চেষ্টা হবে।');}
  finally{issuing=false;button.disabled=false;await refresh();}
}
function render(s){
  const batch=document.getElementById('batch');if(batch)batch.textContent=`ব্যাচ ${s.batch} · টোকেন 1–500`;
  const access=document.getElementById('access');if(access)access.hidden=s.demo || (!isAdmin && !isDesk) || Boolean(sessionStorage.getItem('aq-key-'+(isAdmin?'admin':'display')));
  document.getElementById('mode').textContent=s.demo?'LOCAL DEMO · Camera ও printer অনুকরণ করা হচ্ছে':'HARDWARE PILOT · স্থানীয় network';
  const kp=document.getElementById('kiosk-pair');if(kp)kp.hidden=s.demo || Boolean(sessionStorage.getItem('aq-key-kiosk'));
  const note=document.getElementById('issue-note');if(note)note.textContent=s.next_number<=500?`পরবর্তী slip: ${s.next_number}${s.demo?' · Demo-তে কাগজ স্বয়ংক্রিয় print হবে না':''}`:'500টি slip দেওয়া হয়েছে। ব্যাচের কাজ শেষ হলে আবার 1 শুরু হবে।';
  const wc=document.getElementById('waiting-count');if(wc)wc.textContent=`অপেক্ষমাণ: ${s.counts.waiting||0}`;
  const sc=document.getElementById('served-count');if(sc)sc.textContent=`সেবা শেষ: ${s.counts.completed||0}`;
  for(const d of s.desks){
    const card=document.querySelector(`[data-desk="${d.id}"]`);if(!card)continue;
    card.dataset.state=d.status;card.querySelector('.token').textContent=d.number??'—';
    card.querySelector('.state').textContent=(labels[d.status]||d.status)+(d.paused?' · Pause':'');
    if(isAdmin){
      card.querySelector('.demo-controls').hidden=!s.demo;
      card.querySelector('[data-sensor="arrived"]').disabled=d.status!=='called';
      card.querySelector('[data-sensor="departed"]').disabled=d.status!=='serving';
      const pause=card.querySelector('[data-action="pause"], [data-action="unpause"]');pause.dataset.action=d.paused?'unpause':'pause';pause.textContent=d.paused?'ডেস্ক চালু করুন':'পরের কল Pause';
      const hold=card.querySelector('[data-action="hold"], [data-action="resume"]');hold.dataset.action=d.status==='held'?'resume':'hold';hold.textContent=d.status==='held'?'সেবা আবার চালু':'Hold';hold.disabled=!['serving','held'].includes(d.status);
      card.querySelector('[data-action="no_show"]').disabled=d.status!=='called';
      card.querySelector('[data-action="resolve"]').disabled=!['serving','held'].includes(d.status);
    }
  }
  const waiting=document.getElementById('waiting');if(waiting)waiting.innerHTML=s.waiting.length?s.waiting.map(t=>`<span>${t.number}</span>`).join(''):'এখন কেউ অপেক্ষমাণ নেই।';
  if(isAdmin){
    document.getElementById('demo-notice').hidden=!s.demo;
    const pair=document.getElementById('pair-depart');pair.hidden=true;pair.disabled=!s.desks.slice(0,2).every(d=>d.status==='serving');
    document.getElementById('exceptions').innerHTML=(s.exceptions||[]).map(t=>`<div class="toolbar"><span>টোকেন ${t.number} · ${escapeHTML(t.status)}</span><button data-ticket="${t.id}" data-action="${t.status==='no_show'?'recall':'cancel_print'}">${t.status==='no_show'?'আবার অপেক্ষমাণ তালিকায় নিন':'Slip যাচাই করে বাতিল করুন'}</button></div>`).join('')||'<p class="muted">কোনো ব্যতিক্রম নেই।</p>';
    document.getElementById('history').innerHTML=(s.events||[]).map(e=>`<tr><td>${new Date(e.at*1000).toLocaleTimeString()}</td><td>${escapeHTML(e.kind)}</td><td>${e.desk_id??'—'}</td><td>${e.number??'—'}</td></tr>`).join('');
  }
  updateClocks();
}
function updateClocks(){if(!state)return;for(const d of state.desks){const el=document.querySelector(`[data-desk="${d.id}"] .clock`);if(!el)continue;el.textContent=d.deadline?Math.max(0,Math.ceil(d.deadline-(Date.now()/1000+serverOffset)))+' সেকেন্ড বাকি':d.status==='called'?'Display / camera প্রস্তুতির অপেক্ষা':'';}}
async function refresh(){
  if(updating)return;updating=true;
  try{
    state=await api('/api/state');serverOffset=state.now-Date.now()/1000;
    if(isAdmin){
      try{state=await api('/api/admin/state',undefined,'admin');}
      catch(error){message(error.message);}
    }
    render(state);document.body.classList.remove('offline');document.getElementById('connection').textContent='● Connected';
    // Only the actual desk page acknowledges its display in pilot mode.
    // Demo board/admin may stand in for all five physical monitors.
    const ackDesks=isDesk?state.desks.filter(d=>d.id===deskId):(state.demo && ['/board','/admin'].includes(route)?state.desks:[]);
    if(!document.hidden) await Promise.all(ackDesks.map(d=>api('/api/display',{desk_id:d.id,call_id:d.call_id},'display')));
  }catch(error){
    document.body.classList.add('offline');document.getElementById('connection').textContent='সংযোগ / pairing পরীক্ষা করুন';
  }finally{updating=false;}
}
refresh();setInterval(refresh,1000);setInterval(updateClocks,250);
