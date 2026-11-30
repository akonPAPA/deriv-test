'use strict';
const root = document.querySelector('#app');
const csrf = root?.dataset.csrf;
let isSupport = root?.dataset.support === 'true';
let selected = null, tickets = [], submitting = false, lastDetail = '', lastList = '';
const statusLabels = {submitted:'Received',generating:'In progress',awaiting_review:'With support',generation_failed:'Needs attention',published:'Replied'};
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function notify(message, error=false) {
 const el=document.querySelector('#notification'); if(el){el.className=`toast ${error?'error':''}`;el.textContent=message;}
}
async function api(url, options={}) {
 const response=await fetch(url,{...options,headers:{'Content-Type':'application/json','X-CSRF-Token':csrf||'',...options.headers}});
 const data=await response.json();
 if(!response.ok) throw new Error(typeof data.detail==='string'?data.detail:'The request could not be completed.');
 return data;
}
document.querySelector('#logout')?.addEventListener('click',async()=>{
 try {const data=await api('/auth/logout',{method:'POST'});window.location.assign(data.redirect);}catch(e){notify(e.message,true);}
});
function renderList() {
 const signature=JSON.stringify(tickets.map(t=>[t.id,t.status,t.version]))+selected;
 if(signature===lastList)return;lastList=signature;
 document.querySelector('#ticket-count').textContent=tickets.length;
 const container=document.querySelector('#ticket-list');
 container.innerHTML=tickets.length?tickets.map(t=>`<button class="ticket-row ${t.id===selected?'selected':''}" data-id="${escapeHTML(t.id)}"><strong>${escapeHTML(t.message)}</strong><small><span>${new Date(t.created*1000).toLocaleDateString()}</span><span class="status">${escapeHTML(statusLabels[t.status]||t.status)}</span></small></button>`).join(''):'<p class="empty">No tickets yet. Your requests will appear here.</p>';
 container.querySelectorAll('[data-id]').forEach(el=>el.addEventListener('click',()=>selectTicket(el.dataset.id)));
}
async function selectTicket(id) {selected=id;lastDetail='';renderList();await refreshDetail();}
async function refreshDetail() {
 if(!selected)return;
 const t=await api(`${isSupport?'/api/support/tickets':'/api/tickets'}/${encodeURIComponent(selected)}`);
 const signature=JSON.stringify(t);
 if(signature===lastDetail)return;
 lastDetail=signature;
 const el=document.querySelector('#detail');
 let content=`<div class="detail-top"><h2>Ticket <span class="mono">${escapeHTML(t.id.slice(0,8))}</span></h2><span class="status-label">${escapeHTML(statusLabels[t.status])}</span></div><h3>Your request</h3><p class="message">${escapeHTML(t.message)}</p>`;
 if(t.published_reply)content+=`<div class="reply"><h3>Reply from support</h3><p class="message">${escapeHTML(t.published_reply.text)}</p></div>`;
 else if(!isSupport)content+=`<div class="waiting"><h3>${t.status==='generation_failed'?'Our team will take a look.':'Your ticket is with us.'}</h3><p>A support agent will review your request before a reply appears here.</p></div>`;
 if(isSupport&&t.run?.result&&t.status!=='published') {
  const r=t.run.result,d=t.run.debug;
  content+=`<div class="metrics"><span>${escapeHTML(r.intent.replaceAll('_',' '))}</span><span>Confidence ${Math.round(r.confidence*100)}%</span><span>${r.grounded?'Evidence checks passed':'Grounding needs review'}</span><span>${escapeHTML(d.generation_mode.replaceAll('_',' '))}</span></div>`;
  if(r.needs_human_escalation)content+=`<div class="warning">${d.escalation_reasons.map(escapeHTML).join('<br>')}</div>`;
  content+=`<label for="reply-text">Reply draft</label><textarea id="reply-text" rows="8">${escapeHTML(r.reply_draft)}</textarea><p class="hint">Review factual claims and wording before publishing. Grounding checks are heuristic.</p><details class="evidence"><summary>Help-center evidence · ${d.retrieved.length} articles</summary>${d.retrieved.map(h=>`<div class="source"><h3>${escapeHTML(h.article_id)} · ${escapeHTML(h.title)}</h3><p>${h.snippets.map(escapeHTML).join(' ')||'No relevant supporting passage.'}</p><span class="mono">BM25 ${h.score.toFixed(2)} · query coverage ${Math.round(h.coverage*100)}%</span></div>`).join('')}</details><details class="evidence"><summary>Validation and escalation details</summary><pre>${escapeHTML(JSON.stringify({safety_flags:r.safety_flags,unsupported_claims:d.unsupported_claims,confidence_components:d.confidence_components,reply_sources:d.reply_sources},null,2))}</pre></details><label class="check-label"><input type="checkbox" id="acknowledge">I have reviewed any unresolved grounding warnings, including edits to this draft.</label><div class="review-actions"><button id="publish">Publish reply</button><button class="secondary" id="retry">Regenerate draft</button><button class="secondary" id="download">Download result JSON</button></div>`;
 } else if(isSupport&&t.status==='generation_failed')content+='<div class="warning">Generation did not complete. You can retry this ticket.</div><button id="retry">Retry generation</button>';
 else if(isSupport&&!t.published_reply)content+='<div class="waiting"><h3>Preparing the draft…</h3><p>This page updates automatically.</p></div>';
 el.innerHTML=content;
 document.querySelector('#retry')?.addEventListener('click',async()=>{
  try{await api(`/api/support/tickets/${t.id}/retry`,{method:'POST'});notify('A new draft has been requested.');await refresh();}catch(e){notify(e.message,true);}
 });
 document.querySelector('#publish')?.addEventListener('click',async()=>{
  const button=document.querySelector('#publish');button.disabled=true;
  try{await api(`/api/support/tickets/${t.id}/publish`,{method:'POST',body:JSON.stringify({reply_text:document.querySelector('#reply-text').value,expected_version:t.version,acknowledge_grounding_warning:document.querySelector('#acknowledge').checked})});notify('Reply published. The customer can now read it.');await refresh();}catch(e){notify(e.message,true);}finally{if(button.isConnected)button.disabled=false;}
 });
 document.querySelector('#download')?.addEventListener('click',()=>{
  const url=URL.createObjectURL(new Blob([JSON.stringify(t.run.result,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download=`ticket-${t.id}.json`;a.click();URL.revokeObjectURL(url);
 });
}
const initialCompose=document.querySelector('#detail')?.innerHTML;
function bindForm(){
 document.querySelector('#ticket-form')?.addEventListener('submit',async event=>{
  event.preventDefault();if(submitting)return;submitting=true;
  const button=document.querySelector('#submit-ticket');button.disabled=true;button.textContent='Sending…';
  const form=event.currentTarget;
  form.dataset.idempotency ||= crypto.randomUUID();
  try{const t=await api('/api/tickets',{method:'POST',headers:{'Idempotency-Key':form.dataset.idempotency},body:JSON.stringify({message:document.querySelector('#message').value,language:'en'})});selected=t.id;lastDetail='';notify('Ticket received. You can follow its status here.');await refresh();}catch(e){notify(e.message,true);button.disabled=false;button.textContent='Send ticket';}finally{submitting=false;}
 });
}
document.querySelector('#new-ticket')?.addEventListener('click',()=>{selected=null;lastDetail='';document.querySelector('#detail').innerHTML=initialCompose;renderList();bindForm();document.querySelector('#message').focus();});
async function refresh(){try{tickets=await api(isSupport?'/api/support/tickets':'/api/tickets');renderList();await refreshDetail();}catch(e){notify(e.message,true);}}
if(root){bindForm();refresh();setInterval(()=>{if(!document.hidden)refresh();},2500);}
