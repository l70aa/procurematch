"use strict";
const main = document.querySelector("#main");
const modal = document.querySelector("#modal");
const formArea = document.querySelector("#modalbody");
const el = id => document.getElementById(id);
const esc = val => String(val ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const title = val => String(val ?? "").replace(/[_-]/g, " ").replace(/^./, c => c.toUpperCase());
const money = (cents,currency="USD") => cents == null ? "—" : new Intl.NumberFormat("en-US",{style:"currency",currency:currency || "USD"}).format(Number(cents)/100);
const stamp = value => value ? new Date(value).toLocaleString("en-GB") : "—";
const badge = value => '<span class="badge '+(/ready|approved|resolved/i.test(value)?"ok":/open|held|hold|review|blocked/i.test(value)?"warn":"")+'">'+esc(title(value))+'</span>';
const state = {key:"", filters:{query:"",status:"",owner:"",reason:"",age:"",minimum:""}, invoices:[]};
let navigation = 0;
let noticeTimer;
function notify(text){el("notice").textContent=text;clearTimeout(noticeTimer);noticeTimer=setTimeout(()=>el("notice").textContent="",6000)}
async function api(path,options={}){
  const headers={...options.headers};
  if(state.key) headers["X-Reviewer-Key"]=state.key;
  const res=await fetch(path,{...options,headers});
  const body=await res.json();
  if(!res.ok) throw Error([body.error || body.detail || res.statusText,...(Array.isArray(body.errors)?body.errors.map(x=>typeof x==="string"?x:JSON.stringify(x)):[])].join("\n"));
  return body;
}
const pageTitle=(name,subtitle,act="")=>'<div class="heading"><div><h1>'+esc(name)+'</h1><p class="lead">'+esc(subtitle)+'</p></div>'+act+'</div>';
const metrics=items=>'<div class="metrics">'+items.map(([name,val])=>'<div class="metric"><small>'+esc(name)+'</small><strong>'+esc(val)+'</strong></div>').join("")+'</div>';
const field=(name,body)=>'<label class="field">'+esc(name)+body+'</label>';
function openModal(html){formArea.innerHTML=html;modal.showModal()}
el("access").onclick=()=>{
  openModal('<h2>Reviewer access</h2><p class="lead">Enter the reviewer key supplied by the demo operator.</p><form id="auth">'+field("Reviewer key",'<input id="credential" type="password" autocomplete="off" required>')+'<button class="primary">Use key</button> <button type="button" id="forget">Clear access</button></form>');
  el("auth").onsubmit=e=>{e.preventDefault();state.key=el("credential").value;el("access").textContent="Reviewer key set";modal.close();notify("Key set for this tab. Permissions are checked on each action.")};
  el("forget").onclick=()=>{state.key="";el("access").textContent="Reviewer access";modal.close()};
};
function options(values, selected){return '<option value="">All</option>'+[...new Set(values.filter(Boolean))].sort().map(v=>'<option value="'+esc(v)+'" '+(v===selected?"selected":"")+'>'+esc(title(v))+'</option>').join("")}
function queue(rows){
  state.invoices=rows;
  const f=state.filters;
  main.innerHTML=pageTitle("Invoice review","Compare supplier invoices with purchase orders and warehouse receipts.",'<a class="btn" href="/api/export">Export approved CSV ↓</a>')+
    metrics([["Invoices in scope",rows.length],["With open findings",rows.filter(r=>r.findings_count>0).length],["Approved",rows.filter(r=>r.status==="approved").length]])+
    '<section class="panel"><div class="paneltitle"><h2>Review queue</h2><span id="count" class="subtle"></span></div><div class="filters">'+
    field("Invoice or supplier",'<input id="query" placeholder="Search records" value="'+esc(f.query)+'">')+
    ["status","owner","reason"].map(k=>field(title(k),'<select id="'+k+'">'+options(rows.flatMap(r=>k==="status"?[r.status]:(r[k+"s"] || [])),f[k])+'</select>')).join("")+
    field("Minimum age (days)",'<input id="age" type="number" min="0" value="'+esc(f.age)+'">')+
    field("Minimum invoice amount",'<input id="minimum" type="number" min="0" step=".01" value="'+esc(f.minimum)+'">')+
    '<button id="clear">Reset filters</button></div><div class="scroll"><table><thead><tr><th>Invoice</th><th>Supplier</th><th>Invoice date</th><th class="num">Face value</th><th>Status</th><th class="num">Open findings</th></tr></thead><tbody id="rows"></tbody></table></div></section>';
  function draw(){
    const list=rows.filter(r=>[r.id,r.invoice_no,r.supplier].join(" ").toLowerCase().includes(f.query.toLowerCase())&&(!f.status||r.status===f.status)&&(!f.owner||(r.owners||[]).includes(f.owner))&&(!f.reason||(r.reasons||[]).includes(f.reason))&&(!f.minimum||r.total_cents>=Number(f.minimum)*100)&&(!f.age||(Date.now()-Date.parse(r.invoice_date))/86400000>=Number(f.age)));
    el("count").textContent=list.length+" of "+rows.length;
    el("rows").innerHTML=list.map(r=>'<tr><td><a href="#invoice/'+encodeURIComponent(r.id)+'">'+esc(r.invoice_no)+'</a> <small class="subtle">r'+esc(r.revision)+'</small></td><td>'+esc(r.supplier)+'</td><td>'+esc(r.invoice_date)+'</td><td class="num">'+esc(money(r.total_cents,r.currency))+'</td><td>'+badge(r.status)+'</td><td class="num">'+esc(r.findings_count)+'</td></tr>').join("")||'<tr><td colspan="6" class="empty">No invoices match these filters.</td></tr>';
  }
  Object.keys(f).forEach(k=>el(k).oninput=e=>{f[k]=e.target.value;draw()});
  el("clear").onclick=()=>{Object.keys(f).forEach(k=>f[k]="");queue(rows)};
  draw();
}
const pair=(label,value)=>'<div class="pair"><span>'+esc(label)+'</span><b>'+esc(value??"—")+'</b></div>';
const doc=(name,html)=>'<div class="doc"><h3>'+esc(name)+'</h3>'+html+'</div>';
function reviewAction(id,action,finding_id){
  openModal('<h2>'+esc(title(action))+'</h2><form id="decision">'+field("Decision reason",'<textarea id="reasonText" required></textarea>')+(!state.key?field("Reviewer key",'<input id="actionKey" type="password" autocomplete="off" required>'):"")+'<p class="message" id="decisionerror" role="alert"></p><button class="primary">Confirm '+esc(action)+'</button></form>');
  el("decision").onsubmit=async e=>{e.preventDefault();const button=e.submitter;button.disabled=true;
    try{if(el("actionKey"))state.key=el("actionKey").value;await api("/api/invoices/"+encodeURIComponent(id)+"/"+action,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({reason:el("reasonText").value,finding_id})});modal.close();await route();notify("Decision recorded.")}
    catch(err){el("decisionerror").textContent=err.message}finally{button.disabled=false}};
}
function evidence(data){
    const {invoice,lines,findings,history,revisions=[]}=data;
  const i = {...invoice, id:invoice.id||invoice.invoice_id,
    total_cents:lines.reduce((sum,line)=>sum+Number(line.invoice_cents??line.quantity*line.unit_cents),0),
    findings_count:findings.filter(f=>f.status==="open").length};
  const revisionLinks = revisions.map(r=>'<a class="btn" href="#invoice/'+encodeURIComponent(r.id||r.invoice_id)+'">Revision '+esc(r.revision)+'</a>').join(" ");
  const final=["approved","rejected","superseded"].includes(i.status);
  main.innerHTML='<a class="back" href="#queue">← Review queue</a>'+pageTitle(i.invoice_no,i.supplier+" · "+i.invoice_date+" · Revision "+i.revision,badge(i.status))+
    (revisionLinks&&revisions.length>1?'<div class="actions revisions" aria-label="Invoice revisions">'+revisionLinks+'</div>':"")+
    metrics([["Invoice face value",money(i.total_cents,i.currency)],["Invoice lines",lines.length],["Open findings",i.findings_count]])+
    '<section class="panel"><h2>Document comparison</h2>'+lines.map(l=>'<div class="docs">'+
      doc("Purchase order",pair("Reference",l.po_ref+" / "+l.po_line)+pair("Ordered units",l.ordered_qty)+pair("Agreed unit price",money(l.ordered_unit_cents,l.po_currency||i.currency)))+
      doc("Goods receipts",pair("Received units",l.received_qty)+pair("Previously approved units",l.approved_qty??l.previously_billed_qty)+pair("Receipt references",(l.receipt_ids||[]).join(", ")||"—"))+
      doc("Invoice line "+l.line_no,pair("Billed units",l.quantity)+pair("Billed unit price",money(l.unit_cents,i.currency))+pair("Line value",money(l.quantity*l.unit_cents,i.currency)))+'</div>').join("")+'</section>'+
    '<section class="panel"><h2>Findings</h2>'+findings.map((f,n)=>'<div class="finding"><div class="actions"><strong>'+esc(title(f.reason))+'</strong>'+badge(f.status)+'</div><p>'+esc(f.message||(f.reason==="Unit price mismatch"&&f.amount_cents!=null?money(f.amount_cents,i.currency)+" price difference":""))+'</p><small>Line '+esc(f.line_no)+' · '+esc(f.owner)+'</small> '+(!final&&f.status==="open"?'<button data-f="'+n+'">Review override</button>':"")+'</div>').join("")+(findings.length?"":'<p class="empty">No discrepancies recorded.</p>')+'</section>'+
    '<section class="panel"><div class="paneltitle"><h2>Decision history</h2>'+(!final?'<div class="actions"><button id="reject">Reject invoice</button><button class="primary" id="approve" '+(i.findings_count>0?"disabled":"")+'>Approve invoice</button></div>':"")+'</div>'+history.map(h=>'<div class="event"><strong>'+esc(title(h.action))+'</strong> · '+esc(h.reviewer||h.actor)+' <small>'+esc(stamp(h.created_at))+'</small><p>'+esc(h.reason||"")+'</p></div>').join("")+'</section>';
  main.querySelectorAll("[data-f]").forEach(b=>b.onclick=()=>reviewAction(i.id,"override",(findings[Number(b.dataset.f)].id||findings[Number(b.dataset.f)].finding_id)));
  for(const a of ["approve","reject"]){if(el(a))el(a).onclick=()=>reviewAction(i.id,a)}
}
function imports(){
  main.innerHTML=pageTitle("Import workspace","Upload one CSV batch at a time and review its validation result.")+'<section class="panel"><h2>New batch</h2><form id="upload">'+field("Source document",'<select id="kind"><option value="purchase_orders">Purchase orders</option><option value="receipts">Goods receipts</option><option value="invoice_lines">Supplier invoice lines</option></select>')+field("CSV file",'<input id="file" type="file" accept=".csv,text/csv" required>')+'<div class="actions"><button class="primary">Validate and import</button><a id="example" href="/data/purchase_orders.csv" download>Download sample CSV</a></div><p id="importresult" role="status"></p></form></section><section class="panel"><h2>Try invoice MC-5200</h2><p class="lead">Import the second receipt first, then upload the corrected invoice revision.</p><div class="actions"><a class="btn" href="/data/second_receipt.csv" download>Second receipt CSV</a><a class="btn" href="/data/corrected_invoice.csv" download>Corrected invoice CSV</a></div></section>';
  el("kind").oninput=()=>el("example").href="/data/"+el("kind").value+".csv";
  el("upload").onsubmit=async e=>{e.preventDefault();const b=e.submitter;b.disabled=true;const result=el("importresult");
    try{const res=await api("/api/imports/"+el("kind").value,{method:"POST",headers:{"Content-Type":"text/csv"},body:await el("file").files[0].text()});result.className="lead";result.textContent="Batch result · "+Object.entries(res).filter(([,v])=>["number","string","boolean"].includes(typeof v)).map(([k,v])=>title(k)+" "+v).join(" · ")}
    catch(err){result.className="message";result.textContent=err.message}finally{b.disabled=false}};
}
function inbox(rows){
  main.innerHTML=pageTitle("Team inbox","Assignments and reminders delivered by the reconciliation workflows.")+'<section class="panel"><h2>Local deliveries</h2>'+(!rows.length?'<p class="empty">No deliveries yet.</p>':'<div class="scroll"><table><thead><tr><th>Owner</th><th>Message</th><th>Invoice</th><th>Delivered</th></tr></thead><tbody>'+rows.map(r=>'<tr><td>'+esc(r.owner)+'</td><td>'+esc(r.subject||r.message||title(r.reason))+'</td><td><a href="#invoice/'+encodeURIComponent(r.invoice_id||r.document_id)+'">'+esc(r.invoice_id||r.document_id)+'</a></td><td>'+esc(stamp(r.delivered_at||r.created_at))+'</td></tr>').join("")+'</tbody></table></div>')+'</section>';
}
async function route(){
  const seq=++navigation;
  const [section,raw]=(location.hash.slice(1)||"queue").split("/");
  document.querySelectorAll("nav a").forEach(a=>{if(a.hash==="#"+(section==="invoice"?"queue":section))a.setAttribute("aria-current","page");else a.removeAttribute("aria-current")});
  try{if(section==="imports")return imports();
    const path=section==="inbox"?"/api/inbox/messages":section==="invoice"?"/api/invoices/"+encodeURIComponent(decodeURIComponent(raw)):"/api/invoices";
    const data=await api(path);
    if(seq!==navigation)return;
    if(section==="inbox")inbox(data);else if(section==="invoice")evidence(data);else queue(data);
  }catch(err){if(seq===navigation)main.innerHTML='<section class="panel error"><h2>Workspace unavailable</h2><p>'+esc(err.message)+'</p><button onclick="location.reload()">Retry</button></section>'}
}
window.addEventListener("hashchange",route);route();
