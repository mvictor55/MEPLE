/* MEPLE for legislators. Runs on a copy of MEPLE's own page (index.html) and reads the 132nd Legislature's record from MEPLE.
   There is no sign-in yet: a legislator picks their name, and the list they make stays in their own browser.
   Members and committee seats are the 133rd Legislature's (office/session.json, made by rosters133.py).
   Uses the page's helpers (D, esc, fmtN, pl, billMini, tabsNav, statusChip, askMd, askState...), which index.html defines after this file. */
const OFFICE = (() => {
  const KEY = "meple-office-v1", DUE = "Thursday, January 7, 2027, at 4:00 p.m.";
  const CAL = "https://legislature.maine.gov/house/HouseActivities/HouseCalendarDetails/699";
  const REC = ld => `https://legislature.maine.gov/legis/bills/display_ps.asp?LD=${ld}&snum=132`;
  const GOES_BY = {"h-sayre-daniel":"Dan Sayre"};
  let s = {me:null, lists:{}, briefs:{}, coms:{}}, X = {ends:{}, members:[], mById:{}, coms:{}, comList:[]};
  try { s = {...s, ...JSON.parse(localStorage.getItem(KEY)||"{}")}; delete s.notes; } catch(e){}
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(s)); } catch(e){} };
  const me = () => s.me && s.me!=="new" ? X.mById[s.me] : null;          // the member, as seated in the 133rd
  const rec = () => { const M = me(); return M && M.old ? D.legById[M.old] : null; };   // their 2025-26 record, if they served then
  const list = () => s.lists[s.me||"new"] ||= [];
  const title = M => M.chamber==="Senate" ? "Sen." : "Rep.";
  const nm = M => GOES_BY[M.id] || M.name;
  const cname = c => (X.coms[c]||{}).name || comName(c);
  const seat = M => (M.district ? `${M.chamber} District ${M.district}` : M.position || M.chamber) + (M.position && M.district ? `, ${M.position}` : "");
  const clean = b => b.title.replace(/ \((TITLE CHANGE|EMERGENCY)\)/g,"");
  const passed = b => b.status==="enacted";
  const byTest = (a,b) => (b.testimony_count||0)-(a.testimony_count||0) || a.ld-b.ld;
  const setIf = (id, h) => { const e = document.getElementById(id); if(e) e.innerHTML = h; return e; };
  const out = (u, t) => `<a href="${esc(u)}" target="_blank" rel="noopener">${t} ↗</a>`;

  /* ---- who are you ---- */
  function names(q){
    const w = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const l = !w.length ? [] : X.members.filter(M=>w.every(x=>M.name.toLowerCase().includes(x))).sort((a,b)=>a.name.localeCompare(b.name)).slice(0,8);
    setIf("o-names", l.map(M=>`<button type="button" class="d-pk" onclick="OFFICE.be('${esc(M.id)}')"><b>${esc(M.name)}</b> ${esc(seat(M))} · ${M.party==="T" ? esc(M.place) : `${esc(M.party)}${M.place?`, ${esc(M.place)}`:""}`}${M.old?"":" · new this session"}</button>`).join("")
      || (w.length ? `<p class="src" style="margin:8px 0 0">No member of the 133rd Legislature matches that. You can still use the search and briefings with the button below.</p>` : ""));
  }
  function be(id){ s.me = id; save(); find = ""; com = ""; view = "mine"; show = "all"; location.hash==="#/office" ? render() : (location.hash = "#/office"); window.scrollTo(0,0); }
  function pickView(){
    setTitle("Your office");
    return `<div class="wrap"><div class="d-form wide"><h1>Your office on MEPLE</h1>
      <p class="d-lead">For Maine legislators getting ready for the 2027 session. See which of your bills you could bring back and how each one ended, check whether an idea has been tried, and get a briefing on any bill from 2025–26. Bill requests are due ${DUE}</p>
      <label class="d-f">Find your name<input id="o-name" type="search" autocomplete="off" placeholder="Start typing your name" oninput="OFFICE.names(this.value)"></label>
      <div id="o-names" class="d-picks" aria-live="polite"></div>
      <p style="margin-top:18px"><button class="btn ghost" type="button" onclick="OFFICE.be('new')">Continue without a name</button></p>
      <p class="src">The names and committee seats are the 133rd Legislature's, from the Legislature's website on December 29, 2026. There is no sign-in yet. Everything here comes from the public record, and the list you make is saved only in this browser.</p></div></div>`;
  }

  /* ---- the office ---- */
  function office(params){
    if(!s.me || (s.me!=="new" && !me())) return pickView();
    const M = me(), tab = params.get("tab")==="brief" ? "brief" : "overview";
    setTitle(tab==="brief" ? "Brief me on a bill" : "Before you file");
    const chairs = M ? M.coms.filter(c=>/chair/i.test(c.role)).map(c=>`${c.role} of ${cname(c.code)}`) : [];
    const line = M ? [seat(M), ...chairs].join(". ") : "No name chosen";
    return `<div class="wrap d-office" style="padding-bottom:56px"><div class="d-offhead"><div><h1>${M ? `${esc(title(M))} ${esc(nm(M))}'s office` : "Your office"}</h1><div class="src" style="margin:0">${esc(line)}. Your list is saved in this browser only.</div></div><div class="d-acts"><a class="btn primary sm" id="o-count" href="#/office" onclick="OFFICE.showList()">${countLabel()}</a><button class="btn ghost sm" type="button" onclick="OFFICE.be(null)">Not you? Change</button></div></div>
      ${tabsNav("/office", [["overview","Before you file"],["brief","Brief me on a bill"]], tab)}
      ${tab==="brief" ? brief(params) : file()}</div>`;
  }

  /* ---- before you file: what to bring back, and whether it has been tried ---- */
  // How a bill that didn't pass ended, in a few words. The sentence beside each bill comes from its own record (build.py).
  const how = b => { const l = b.status_label||"", e = (X.ends[b.ld]||{}).e||"";
    return /Joint Rule 310/i.test(l) ? "died in committee" : /ONTP/i.test(l) ? "were defeated on a committee report" : /Appropriations Table/.test(e) ? "died on the Appropriations Table"
      : /Study Table/.test(e) ? "died on the Study Table" : /Adjournment/i.test(l) ? "died on adjournment" : /Between/i.test(l) ? "died between the chambers" : /Veto/i.test(l) ? "were vetoed" : /Withdraw/i.test(l) ? "were withdrawn" : "ended another way"; };
  function row(b){
    if(passed(b)) return `<div class="o-bill">${billMini(b)}</div>`;
    const on = list().includes(b.ld), e = X.ends[b.ld]||{};
    const votes = (e.v||[]).map(v=>`${v[1]==="S"?"Senate":"House"} ${v[3]} to ${v[4]}${v[5]?` (${esc(v[5].toLowerCase())})`:""} on ${esc(plainMotion(v[2]).replace(/\s*\(roll call \d+\)/i,"").trim())}`);
    return `<div class="o-bill"><div class="d-back">${billMini(b)}<button type="button" class="btn ${on?"primary":"ghost"} sm" aria-pressed="${on}" onclick="OFFICE.back(${b.ld})">${on?"On your list":"Bring back"}</button></div>
      <div class="o-why">${esc(e.e||"")}${e.c?` The committee split: ${esc(e.c)}.`:""}${votes.length?` Floor votes: ${votes.join("; ")}.`:""}</div>
      <div class="o-links"><a href="#/office?tab=brief&ld=${b.ld}">Brief me on it</a> · ${out(REC(b.ld), "Official record")}</div></div>`;
  }
  function mine(){
    const L = rec(); if(!L) return `<p style="font-size:15.5px">${me() ? "You are new this session, so there are no bills of yours from 2025–26." : "Pick your name to see your own bills from 2025–26."} Use your committee tabs or the search to see what has been tried, and add any bill to your list.</p>`;
    const l = D.index.filter(b=>b.sponsor_id===L.id), lost = l.filter(b=>!passed(b)).sort(byTest);
    const co = D.index.filter(b=>(b.cosponsor_ids||[]).includes(L.id) && !passed(b)).sort(byTest);
    return (!l.length ? `<p style="font-size:15.5px">The record shows no bills with you as lead sponsor in 2025–26.</p>`
      : `<p style="font-size:15.5px;margin-bottom:6px">You sponsored <b>${pl(l.length,"bill")}</b> in 2025–26. <b>${l.length-lost.length}</b> passed. ${lost.length ? `${lost.length===1?"This one":`These ${lost.length}`} didn't.` : "None are left to bring back."}</p>${lost.map(row).join("")}`)
      + (co.length ? `<details class="o-co"><summary>${pl(co.length,"bill")} you cosponsored that didn't pass</summary>${co.map(row).join("")}</details>` : "");
  }
  function listText(){
    const L = me(), l = list().map(ld=>D.idxByLd[ld]).filter(Boolean);
    return `Bills to bring back in 2027${L?`\n${title(L)} ${nm(L)}`:""}\nFrom the 132nd Legislature (2025-26)\n\n`
      + l.map(b=>`LD ${b.ld}, ${clean(b)}\nHow it ended: ${(X.ends[b.ld]||{}).e || "Passed."}\nRecord: ${REC(b.ld)}`).join("\n\n")
      + `\n\nBill requests are due ${DUE}\nFrom MEPLE's record of the Maine Legislature. Nothing was filed with the Revisor's Office.`;
  }
  const countLabel = () => `Your list for 2027 · ${list().length}`;
  function listPanel(){
    const l = list().map(ld=>D.idxByLd[ld]).filter(Boolean);
    if(!l.length) return `<p class="src" style="margin:0">Nothing here yet. Press <b>Bring back</b> beside any bill and it lands on this list.</p>`;
    return `<ol class="o-list">${l.map(b=>`<li><a href="#/office?tab=brief&ld=${b.ld}" title="${esc(b.title)}"><b>LD ${b.ld}</b> <span class="clamp2">${esc(clean(b))}</span></a><button type="button" class="o-x" aria-label="Remove LD ${b.ld} from your list" title="Remove" onclick="OFFICE.back(${b.ld})">×</button></li>`).join("")}</ol>
      <div class="d-acts" style="margin-top:4px"><button class="btn primary sm" type="button" onclick="OFFICE.copy(this)">Copy the list</button><a class="btn ghost sm" href="mailto:" onclick="this.href=OFFICE.mailto()">Email it to myself</a></div>
      <p class="src">Each bill goes out with how it ended and a link to its official record. Nothing is filed with the Revisor's Office from here.</p>`;
  }
  function back(ld){ const l = list(), i = l.indexOf(ld); if(i<0) l.push(ld); else l.splice(i,1); save();
    document.querySelectorAll(`.o-bill button[onclick="OFFICE.back(${ld})"]`).forEach(b=>{ const on = l.includes(ld); b.className = `btn ${on?"primary":"ghost"} sm`; b.setAttribute("aria-pressed", on); b.textContent = on ? "On your list" : "Bring back"; });
    setIf("o-list", listPanel()); setIf("o-count", countLabel()); setIf("o-barn", pl(l.length, "bill"));
    const side = document.getElementById("o-side"); if(side && i<0){ side.classList.remove("o-flash"); void side.offsetWidth; side.classList.add("o-flash"); } }
  function showList(){ setTimeout(()=>{ const e = document.getElementById("o-side"); if(e){ e.scrollIntoView({behavior:"smooth", block:"start"}); e.classList.remove("o-flash"); void e.offsetWidth; e.classList.add("o-flash"); } }, 350); }
  async function copy(btn){ try { await navigator.clipboard.writeText(listText()); btn.textContent = "Copied"; } catch(e){ btn.textContent = "Couldn't copy. Use the email button."; } setTimeout(()=>{ btn.textContent = "Copy the list"; }, 2500); }
  const mailto = () => `mailto:?subject=${encodeURIComponent("Bills to bring back in 2027")}&body=${encodeURIComponent(listText())}`;

  let find = "", com = "", shown = 15, HAY = null, turn = 0, view = "mine", show = "all";
  const scope = () => view!=="mine" && view!=="search" ? ((X.coms[view]||{}).from || []) : com ? [com] : null;   // 2025-26 committees whose bills are in play
  const scopeName = () => scope().map(comName).join(" and ");
  const hay = () => HAY ||= fetch("office/summaries.json").then(r=>{ if(!r.ok) throw new Error(r.status); return r.json(); }).then(S=>Object.fromEntries(D.index.map(b=>[b.ld, (b.title+" "+(S[b.ld]||"")).toLowerCase()])));
  async function results(){
    const my = ++turn, w = find.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const sc = scope();
    if(!w.length && !sc){ setIf("o-res", `<p class="src">Type a few words, or pick a committee, to see every bill on it from 2025–26 and how each one ended.</p>`); return; }
    let H; try { H = w.length ? await hay() : {}; } catch(e){ setIf("o-res", `<p>Couldn't load the bill summaries. Check your connection and try again.</p>`); HAY = null; return; }
    if(my!==turn) return;
    const l = D.index.filter(b=>(!sc || sc.includes(b.committee_code)) && w.every(x=>H[b.ld].includes(x))).sort(byTest), n = l.filter(passed).length;
    const what = w.length ? `mention${l.length===1?"s":""} "${esc(find.trim())}"` : `went to ${esc(scopeName())}`;
    if(!l.length){ setIf("o-res", `<p class="src">No bill${sc?` in ${esc(scopeName())}`:""} has all of those words in its title or summary. Try fewer words, or the official term.</p>`); return; }
    const by = {}; l.filter(b=>!passed(b)).forEach(b=>{ const k = how(b); by[k] = (by[k]||0)+1; });
    const rest = Object.entries(by).sort((a,b)=>b[1]-a[1]).map(([k,v])=>`${v} ${v===1 ? k.replace(/^were /,"was ") : k}`).join(", ");
    const seg = [["all","All",l.length],["lost","Didn't pass",l.length-n],["passed","Passed",n]].map(([k,t,c])=>`<button type="button" aria-pressed="${show===k}" onclick="OFFICE.show('${k}')">${t} <span>${fmtN(c)}</span></button>`).join("");
    const pick = show==="lost" ? l.filter(b=>!passed(b)) : show==="passed" ? l.filter(passed) : l;
    setIf("o-res", `<p style="font-size:16px;margin:14px 0 10px"><b>${pl(l.length,"bill")}</b> ${w.length&&sc?`in ${esc(scopeName())} `:""}${what}. <b>${n}</b> passed${rest?`; ${rest}`:""}. People sent <b>${fmtN(l.reduce((t,b)=>t+(b.testimony_count||0),0))}</b> pieces of testimony.</p>
      <div class="o-seg" role="group" aria-label="Which bills to show">${seg}</div>
      ${pick.slice(0,shown).map(row).join("") || `<p class="src">None.</p>`}${pick.length>shown ? `<div style="margin-top:12px"><button class="btn ghost block" type="button" onclick="OFFICE.more()">Show 15 more <span style="font-weight:400;color:var(--ink-3)">· ${fmtN(pick.length-shown)} remaining</span></button></div>` : ""}`);
  }
  let wait = null;
  function setFind(q, fill){ find = q; shown = 15; if(fill){ const f = document.getElementById("o-find"); if(f) f.value = q; }
    document.querySelectorAll(".d-chips button").forEach(b=>b.setAttribute("aria-pressed", b.dataset.q===q));
    clearTimeout(wait); wait = setTimeout(results, fill ? 0 : 180); }
  // Committees: the member's seats in the 133rd, unless they have changed the list themselves.
  const myComs = () => { const M = me(), own = s.coms[s.me||"new"]; return (own || (M ? M.coms.map(c=>c.code) : [])).filter(c=>X.coms[c]); };
  function setCom(code, on){ const l = myComs().filter(c=>c!==code); if(on) l.push(code); s.coms[s.me||"new"] = l; save(); if(view===code && !on) view = "mine"; paneAll(); }
  function setView(v){ view = v; find = ""; shown = 15; com = ""; show = v==="mine" || v==="search" ? "all" : "lost"; paneAll(); }
  function subNav(){
    const L = rec(), lost = L ? D.index.filter(b=>b.sponsor_id===L.id && !passed(b)).length : 0, n = c => D.index.filter(b=>X.coms[c].from.includes(b.committee_code)).length;
    const tab = (k, t, n) => `<button type="button" role="tab" aria-selected="${view===k}" onclick="OFFICE.view('${k}')">${esc(t)}${n!=null?` <span>${fmtN(n)}</span>`:""}</button>`;
    return `<div class="o-sub" role="tablist" aria-label="Which bills">${tab("mine","My bills", L ? lost : null)}${myComs().map(c=>tab(c, cname(c), n(c))).join("")}${tab("search","Search all bills")}</div>
      <details class="o-pickcom"><summary>Change my committees</summary><p class="src" style="margin:8px 0">These start as your joint standing committee seats for 2027. Each one gets a tab with the bills on its subjects from 2025–26.</p><div class="o-coms">${X.comList.map(c=>`<label><input type="checkbox" ${myComs().includes(c.code)?"checked":""} onchange="OFFICE.setCom('${esc(c.code)}', this.checked)"> ${esc(c.name)}</label>`).join("")}</div></details>`;
  }
  function pane(){
    if(view==="mine") return `<div class="panel"><h2>Your bills from last session</h2><div id="o-mine">${mine()}</div></div>`;
    const c = view==="search" ? "" : view; setTimeout(results, 0);
    return `<div class="panel"><h2>${c ? `${esc(cname(c))}: bills from last session` : "Has this been tried?"}</h2>${c && X.coms[c].note ? `<p class="o-note">${esc(X.coms[c].note)}</p>` : ""}
      <div class="d-find o-find"><input id="o-find" type="search" aria-label="Words to look for in bill titles and summaries" placeholder="${c ? "Narrow by words, such as solar or broadband" : "Words from the idea, such as heat pumps or school lunch"}" value="${esc(find)}" oninput="OFFICE.find(this.value)">
        ${c ? "" : `<select aria-label="Committee" onchange="OFFICE.com(this.value)"><option value="">All committees</option>${[...D.committees].sort((a,b)=>a.name.localeCompare(b.name)).map(x=>`<option value="${esc(x.code)}"${x.code===com?" selected":""}>${esc(x.name)}</option>`).join("")}</select>`}</div>
      ${c ? "" : `<div class="d-chips">${["property tax","child care","housing","PFAS","broadband","net energy billing"].map(q=>`<button type="button" data-q="${q}" aria-pressed="${q===find}" onclick="OFFICE.find('${q}',1)">${q[0].toUpperCase()+q.slice(1)}</button>`).join("")}</div>`}
      <div id="o-res" aria-live="polite"></div>
      <div class="src">${c ? `Every bill referred to ${esc(X.coms[c].from.map(comName).join(" and "))} in the 132nd Legislature, most testimony first. Words` : `Looks through all ${fmtN(D.index.length)} bills of the 132nd Legislature. Words`} are matched against each bill's title and official summary, so a bill that describes the idea another way won't show.</div></div>`;
  }
  function paneAll(){ setIf("o-subnav", subNav()); setIf("o-pane", pane()); }
  function file(){
    if(view!=="mine" && view!=="search" && !myComs().includes(view)) view = "mine";
    return `<div class="d-real"><b>Bill requests are due ${DUE}</b> ${out(CAL, "House calendar")}</div>
      <div class="o-cols"><div class="o-main"><div id="o-subnav">${subNav()}</div><div id="o-pane">${pane()}</div></div>
        <aside class="o-side panel" id="o-side" aria-label="Your list for 2027"><h2>Your list for 2027</h2><div id="o-list" aria-live="polite">${listPanel()}</div></aside></div>
      <div class="o-bar"><span>Your list for 2027: <b id="o-barn">${pl(list().length, "bill")}</b></span><button class="btn primary sm" type="button" onclick="OFFICE.showList()">View list</button></div>`;
  }

  /* ---- brief me on a bill: the record, then Piney's reading of it ---- */
  const made = {};
  async function docsFor(ld){
    const [bill, lobbying] = await Promise.all([getJSON(`bills/LD${ld}.json`), loadOptional(`lobbying/LD${ld}.json`)]);
    return {bill, lobbying};
  }
  async function piney(ld, mode, question, history, onFound){
    const r = await fetch("/api/ask", {method:"POST", headers:{"content-type":"application/json", "x-meple-key": askKey()||""}, body: JSON.stringify({ld, question, mode, history})});
    if(!r.ok || !r.body){ const j = await r.json().catch(()=>({})); if(r.status===429) askStateP = null; throw new Error(j.error || (r.status===404 ? "Briefings aren't switched on for this site yet." : `Error ${r.status}`)); }
    const reader = r.body.getReader(), dec = new TextDecoder(); let buf = "", ans = null;
    for(;;){
      const {value, done} = await reader.read(); if(done) break;
      buf += dec.decode(value, {stream:true}); let nl;
      while((nl = buf.indexOf("\n")) >= 0){
        const line = buf.slice(0, nl).trim(); buf = buf.slice(nl+1); if(!line) continue;
        const ev = JSON.parse(line);
        if(ev.type==="context" && onFound) onFound(ev);
        if(ev.type==="answer") ans = ev;
        if(ev.type==="error") throw new Error(ev.message);
      }
    }
    if(!ans) throw new Error("The answer didn't arrive. Please try again.");
    if(ASK_ME) ASK_ME.remaining = ans.remaining;
    return ans;
  }
  const checked = q => !q || !q.found ? "" : q.missing ? ` <b>${q.missing} of ${pl(q.found,"quote")} could not be found word for word in the records.</b> Check before using.` : ` ${q.found===1 ? "The one quote was" : `All ${q.found} quotes were`} found word for word in the records.`;
  const waiting = g => `<p class="ask-wait"><span class="ask-dot"></span> <span>${esc(g.found || "Piney is reading the record")}… ${Math.round((Date.now()-g.t0)/1000)} s.</span> This usually takes under a minute.</p>`;
  function paint(ld){
    const g = made[ld]; if(!g || !document.getElementById("o-gen")) return;
    const left = ASK_ME && ASK_ME.on ? ASK_ME.remaining : null;
    const start = on => on===false ? `<p>Briefings aren't switched on for this site yet. The record above is complete without them.</p>`
      : `<p style="margin-bottom:8px"><button class="btn primary" type="button" onclick="OFFICE.write(${ld})"${left===0?" disabled":""}>Write the briefing</button></p><p class="src" style="margin:0">${left===0 ? "You've used today's questions. The count starts over at midnight." : `Piney reads the bill's record and its letters, then writes about 350 words with a source on each statement.${left!=null ? ` Uses one of your ${left} questions left today.` : ""}`}</p>`;
    setIf("o-gen", g.busy && !g.fu ? waiting(g) : g.text ? askMd(g.text, g.bill, null) : g.err ? `<p>${esc(g.err)}</p>${start()}` : start(g.off ? false : undefined));
    setIf("o-genmeta", g.text ? `Written ${esc(g.at||"")}${g.model?` by ${esc(g.model)}`:""}. Read ${fmtN(g.letters||0)} of ${pl(g.of||0,"letter")} in full.${checked(g.quotes)}${g.cut?" The answer was cut short.":""}${left===0?" You've used today's questions, so follow-ups and rewrites start again at midnight.":""}` : "");
    setIf("o-genacts", g.text && !g.busy ? `<button class="btn ghost sm" type="button" onclick="OFFICE.write(${ld})"${left===0?" disabled":""}>Write it again</button>` : "");
    setIf("o-fu", g.qa.map(x=>`<div style="margin-top:14px"><span class="ask-q">${esc(x.q)}</span></div><div class="ask-a">${x.a ? askMd(x.a, g.bill, null) + (x.quotes ? `<p class="src">${checked(x.quotes)}</p>` : "") : x.err ? `<p>${esc(x.err)}</p>` : waiting(g)}</div>`).join(""));
    const f = document.getElementById("o-fuform"); if(f) f.hidden = !g.text || left===0;
  }
  const today = () => new Date().toLocaleDateString("en-US", {month:"long", day:"numeric", year:"numeric"});
  function keep(ld, g){ s.briefs[ld] = {text:g.text, at:g.at, model:g.model, letters:g.letters, of:g.of, quotes:g.quotes, cut:g.cut, n:Date.now()};
    Object.entries(s.briefs).sort((a,b)=>b[1].n-a[1].n).slice(12).forEach(([k])=>delete s.briefs[k]); save(); }
  async function run(ld, g, job){
    g.busy = true; g.t0 = Date.now(); g.found = ""; paint(ld);
    const tick = setInterval(()=>paint(ld), 1000);
    try { await job(); } finally { clearInterval(tick); g.busy = false; g.fu = false; paint(ld); }
  }
  async function write(ld){
    const g = made[ld]; if(!g || g.busy) return;
    g.err = ""; const old = g.text; g.text = "";
    await run(ld, g, async () => {
      try { const a = await piney(ld, "brief", "", [], ev=>{ g.found = `Piney is reading ${fmtN(ev.letters)} of ${fmtN(ev.of)} letters`; });
        Object.assign(g, {text:a.text, model:a.model, letters:a.letters, of:a.of, quotes:a.quotes, cut:a.cut, at:today(), qa:[]}); keep(ld, g);
      } catch(e){ g.text = old; g.err = e.message || "Couldn't write this just now. Try again."; }
    });
  }
  async function more(e, ld){
    e.preventDefault(); const f = document.getElementById("o-fuq"), q = f.value.trim(), g = made[ld]; if(q.length<3 || !g || g.busy) return; f.value = "";
    const x = {q, a:"", err:""}; g.qa.push(x); g.fu = true;
    const history = [{q:"Brief me on this bill", a:g.text}, ...g.qa.filter(y=>y!==x && y.a).map(y=>({q:y.q, a:y.a}))].slice(-3);
    await run(ld, g, async () => { try { const a = await piney(ld, "ask", q, history, ev=>{ g.found = `Piney is reading ${fmtN(ev.letters)} of ${fmtN(ev.of)} letters`; }); x.a = a.text; x.quotes = a.quotes; } catch(err){ x.err = err.message || "Couldn't answer just now."; } });
  }
  const hits = q => { q = q.trim().toLowerCase(); const n = (q.match(/^(?:ld\s*)?(\d+)$/)||[])[1], L = rec();
    const first = (L ? D.index.filter(b=>b.sponsor_id===L.id && !passed(b)) : []).sort(byTest).slice(0,6);
    return (!q ? (first.length ? first : (D.meta.featured||[]).map(l=>D.idxByLd[l]).filter(Boolean))
      : n ? D.index.filter(b=>String(b.ld).startsWith(n)).sort((a,b)=>a.ld-b.ld)
      : D.index.filter(b=>q.split(/\s+/).every(w=>b.title.toLowerCase().includes(w))).sort(byTest)).slice(0,8); };
  const picks = q => { const l = hits(q); return l.length ? l.map(b=>`<a class="d-pk" href="#/office?tab=brief&ld=${b.ld}"><b>LD ${b.ld}</b> ${esc(clean(b))}</a>`).join("") : `<p class="src" style="margin:8px 0 0">No bill from 2025–26 matches. Try the LD number, or a word from the title.</p>`; };
  function picker(){
    return `<div class="panel d-pick" style="margin-top:14px"><h2>Brief me on a bill</h2>
      <div class="d-find"><input id="o-pick" type="search" aria-label="Bill number or words from its title" placeholder="Type an LD number, or words from the title" oninput="OFFICE.pick(this.value)" onkeydown="if(event.key==='Enter'){const a=document.querySelector('#o-picks a');if(a)a.click()}"></div>
      <div id="o-picks" class="d-picks" aria-live="polite">${picks("")}</div>
      <p class="src">Any of the ${fmtN(D.index.length)} bills of the 132nd Legislature (2025–26). Each briefing starts with the bill's record. Then, if you ask, Piney writes a short reading of the record and the letters.</p></div>`;
  }
  function record(d){
    const b = d.bill, rc = b.roll_calls||[], am = b.amendments||[], lob = [...new Set(((d.lobbying||{}).reports||[]).map(r=>r.client).filter(Boolean))];
    const tr = (k, v) => v ? `<tr><td>${k}</td><td>${v}</td></tr>` : "";
    return `<table>${tr("Sponsor", esc(legName(b.sponsor_id, false)) + ((b.cosponsor_ids||[]).length ? `, with ${pl(b.cosponsor_ids.length,"cosponsor")}` : ""))}
      ${tr("Committee", esc(b.committee_name||comName(b.committee_code)))}
      ${tr("Hearing", b.hearing && b.hearing.date ? `${fmtDate(b.hearing.date)}. ${pl((b.testimony||[]).length,"letter")} on file.` : "None on record.")}
      ${tr("Committee vote", (b.committee_reports||[]).map(r=>`${esc(r.label)}: ${esc(r.recommendation)}${r.signer_count?` (${r.signer_count})`:""}`).join("<br>"))}
      ${tr("Floor votes", rc.slice(0,4).map(r=>`${fmtDate(r.date)}, ${r.chamber==="S"?"Senate":"House"}: ${esc(plainMotion(r.motion))}, ${r.yea} to ${r.nay}`).join("<br>") + (rc.length>4?`<br>and ${rc.length-4} more`:""))}
      ${tr("Amendments", am.slice(0,5).map(x=>x.url?out(x.url, esc(x.id)):esc(x.id)).join(" &nbsp;") + (am.length>5?` and ${am.length-5} more`:""))}
      ${tr("Outcome", esc(plainStatus(b.status_label||"")) + (b.final_disposition && b.final_disposition.date ? `, ${fmtDate(b.final_disposition.date)}` : ""))}
      ${tr("How it ended", esc((X.ends[b.ld]||{}).e||""))}
      ${tr("Lobbying", lob.length ? `${pl(lob.length,"organization")} named this bill in lobbying reports.` : "")}</table>`;
  }
  function briefing(ld){
    const b = D.idxByLd[ld]; if(!b) return `<div class="empty">There is no LD ${esc(ld)} in the 132nd Legislature. <a href="#/office?tab=brief">Pick another bill</a></div>`;
    setTitle(`Briefing: LD ${ld}`);
    const g = made[ld] ||= {qa:[], ...(s.briefs[ld]||{})};
    setTimeout(async () => { try { const d = await docsFor(ld); g.bill = d.bill; setIf("o-rec", record(d)); } catch(e){ setIf("o-rec", `<p>Couldn't load this bill's record. ${esc(String(e.message||e))}</p>`); }
      g.off = !(await askState()).on; paint(ld); }, 0);
    const on = list().includes(ld);
    return `<p style="margin:14px 0 0"><a href="#/office?tab=brief">← Another bill</a></p><div class="panel d-brief o-bill" style="margin-top:10px"><h2>Briefing</h2>
      <h1 style="font-size:25px">LD ${ld}: ${esc(clean(b))}</h1>
      <p class="d-acts" style="margin:8px 0 12px">${statusChip(b)} <a href="#/bill/${ld}">Open the full bill page</a> ${out(REC(ld), "Official record")}${passed(b) ? "" : `<button type="button" class="btn ${on?"primary":"ghost"} sm" aria-pressed="${on}" onclick="OFFICE.back(${ld})">${on?"On your list":"Bring back"}</button>`}</p>
      <h3>From the record</h3><div id="o-rec"><p class="src">Loading.</p></div>
      <h3>What Piney found <span class="d-ai">AI</span></h3>
      <div id="o-gen" class="ask-a" aria-live="polite"><p class="src">Loading.</p></div>
      <p id="o-genmeta" class="src"></p><div id="o-genacts" class="d-acts"></div>
      <div id="o-fu" aria-live="polite"></div>
      <form id="o-fuform" class="ask-form" style="margin-top:16px" hidden onsubmit="OFFICE.fu(event, ${ld})"><h3 style="margin-top:8px">Ask a follow-up</h3><div class="ask-row"><textarea id="o-fuq" rows="2" aria-label="Your question about this bill" placeholder="Who opposed it, and why? What would it cost?" onkeydown="if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();this.form.requestSubmit()}"></textarea><button class="btn-main" type="submit">Ask</button></div></form>
      <p class="src">The briefing is written by AI from MEPLE's records. It can be wrong, and no person has checked it. Follow the source on each statement before relying on it.</p></div>`;
  }
  const brief = params => { const ld = Number(params.get("ld")); return ld ? briefing(ld) : picker(); };

  /* ---- wiring ---- */
  function chrome(){
    document.getElementById("ribbon").innerHTML = `<div class="d-ribbon"><span><strong>Early test for Maine legislators.</strong> Not an official site of the Legislature. The record is the 132nd Legislature, 2025–2026.</span></div>`;
    const c = document.getElementById("hdr-cta"); c.removeAttribute("target"); c.removeAttribute("title"); c.href = "#/office"; c.textContent = "My office";
  }
  async function load(){
    try { X.ends = await fetch("office/ends.json").then(r=>r.json()); } catch(e){ X.ends = {}; }
    try { const S = await fetch("office/session.json").then(r=>r.json()); X.members = S.members; X.comList = S.committees;
      X.mById = Object.fromEntries(S.members.map(M=>[M.id, M])); X.coms = Object.fromEntries(S.committees.map(c=>[c.code, c])); } catch(e){}
    if(!/^#\/./.test(location.hash)) location.hash = "#/office";
  }
  return {load, chrome, routes:{office}, names, be, back, copy, mailto, find:setFind, com:c=>{ com = c; shown = 15; results(); }, more:()=>{ shown += 15; results(); }, show:k=>{ show = k; shown = 15; results(); }, view:setView, setCom, showList,
          pick:q=>setIf("o-picks", picks(q)), write, fu:more};
})();
