// What Claude reads for one question about one bill.
//
// Always: the Legislature's record for the bill, the list of everyone who sent written testimony, the testimony
// synthesis (where MEPLE has one), lobbying disclosures and an outline of any transcribed hearing.
// Then: the letters and hearing passages that best match the question, taken in turn from each position so one
// side can't crowd out the other, until a token budget is used. "Brief me" picks representative letters instead.
//
// Every record carries a tag the answer must cite: [B] the Legislature's record, [T] MEPLE's testimony counts, [S] the synthesis,
// [W:<id>] a letter, [H:<meeting>-<line>] a line of a hearing transcript, [L] lobbying disclosures.

export const BUDGET = { roster: 3500, synthesis: 8000, lobbying: 1200, letters: 18000, hearing: 10000 };   // tokens
// The most the model may write per answer, in tokens. Claude spends 600 to 750 of these reasoning before it writes
// (measured 15 Dec 2026), so the limit has to cover that plus the answer, or answers stop mid-sentence.
export const MAX_TOKENS = { ask: 2200, brief: 3600 };
const LETTER_CHARS = 3000;        // a long letter is cut to its first ~750 tokens
const PASSAGE_CHARS = 1400;       // hearing passages: runs of consecutive lines up to this length
const ROSTER_MAX = 260;           // above this many letters the roster becomes counts and organizations

export const tok = s => Math.ceil(String(s || "").length / 4);
const clip = (s, n) => { s = String(s || "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n).replace(/\s+\S*$/, "") + " […]" : s; };

const STOP = new Set(("a an and are as at be been but by can could did do does for from had has have he her his how i if in into is it its " +
  "of on or our she should so than that the their them then there these they this those to was we were what when where which who " +
  "why will with would you your about any also more most other some such only just very bill ld act maine legislature " +
  "say said says tell told think want like people need get make going know really thing things lot yes okay well").split(" "));
// Agency shorthand people type, and the names agencies use in testimony.
const ALIASES = { mainedot: "department of transportation", mdot: "department of transportation", dot: "department of transportation",
  dep: "department of environmental protection", dhhs: "department of health and human services", doe: "department of education",
  dacf: "department of agriculture, conservation and forestry", ifw: "department of inland fisheries and wildlife",
  dps: "department of public safety", puc: "public utilities commission", "ethics commission": "commission on governmental ethics" };
const expand = q => { const l = q.toLowerCase(); return q + " " + Object.entries(ALIASES).filter(([k]) => new RegExp(`\\b${k}\\b`).test(l)).map(([, v]) => v).join(" "); };
function stem(w) { return w.length > 4 ? w.replace(/(ies|es|s|ing|ed)$/, "") : w; }
export function terms(text) {
  return String(text || "").toLowerCase().normalize("NFKD").replace(/[^\p{L}\p{N}\s]/gu, " ").split(/\s+/)
    .filter(w => w.length > 2 && !STOP.has(w)).map(stem);
}

// BM25 over a small set of documents. Returns Map(id -> score) for documents that match at all.
export function bm25(docs, query) {
  const q = new Set(terms(query)); const scores = new Map();
  if (!q.size || !docs.length) return scores;
  const toks = docs.map(d => terms(d.text));
  const avg = toks.reduce((a, t) => a + t.length, 0) / docs.length || 1;
  const df = new Map();
  for (const t of toks) for (const w of new Set(t)) if (q.has(w)) df.set(w, (df.get(w) || 0) + 1);
  docs.forEach((d, i) => {
    const tf = new Map();
    for (const w of toks[i]) if (df.has(w)) tf.set(w, (tf.get(w) || 0) + 1);
    let s = 0;
    for (const [w, f] of tf) {
      const n = df.get(w), idf = Math.log(1 + (docs.length - n + 0.5) / (n + 0.5));
      s += idf * (f * 2.2) / (f + 1.2 * (0.25 + 0.75 * toks[i].length / avg));
    }
    if (s > 0) scores.set(d.id, s);
  });
  return scores;
}

// Take items from each group in turn, best first, until the budget is spent. A group whose next item scores
// below a quarter of the best match overall stops contributing, so weak matches don't pad the answer.
function balanced(groups, budget, cost, floorShare = 0.25) {
  const qs = Object.values(groups).map(g => g.slice().sort((a, b) => b.score - a.score)).filter(g => g.length);
  const top = Math.max(0, ...qs.map(g => g[0].score));
  const picked = []; let used = 0;
  while (qs.some(g => g.length) && used < budget - 50) {
    for (const g of qs) {
      const x = g.shift(); if (!x) continue;
      if (x.score < top * floorShare) { g.length = 0; continue; }
      const c = cost(x); if (used + c > budget) continue;
      picked.push(x); used += c;
    }
  }
  return picked;
}

const fmtClock = t => { if (!t) return ""; const [h, m] = t.split(":").map(Number); return `${((h + 11) % 12) + 1}:${String(m).padStart(2, "0")} ${h < 12 ? "am" : "pm"}`; };
const KIND = { "public hearing": "Public hearing", "work session": "Work session" };
const POS = { support: "supports", oppose: "opposes", neutral: "neither for nor against", unclear: "position unclear" };

const ordinal = n => { n = Number(n); const s = ["th", "st", "nd", "rd"], v = n % 100; return n + (s[(v - 20) % 10] || s[v] || s[0]); };
function legName(L, id) {
  const l = L[id]; if (!l) return id;
  return `${l.chamber === "Senate" ? "Sen." : "Rep."} ${l.name} (${l.party || "?"}${l.district ? "-" + l.district : ""})`;
}

// Died under Joint Rule 310 after an Ought Not to Pass vote: the same test the bill page uses before it says "unanimous".
function rule310(b) {
  const label = ((b.final_disposition || {}).label || "") + " " + (b.status_label || "");
  const ontp = (b.committee_actions || []).some(a => /^ontp\b|ought not to pass/i.test(String(a.result || ""))) ||
               (b.committee_reports || []).some(r => /^ontp\b|ought not to pass/i.test(String(r.recommendation || "")));
  return /joint rule 310\b/i.test(label) && ontp;
}

function recordText(b, L, letters) {
  const c = { support: 0, oppose: 0, neutral: 0, unclear: 0, none: 0 };
  for (const t of letters) c[t.position in c ? t.position : "none"]++;
  const lines = [
    `[B] The Legislature's record for LD ${b.ld}${b.paper ? ` (${b.paper})` : ""}, ${ordinal(b.session)} Legislature: "${b.title}"`,
    `Sponsor: ${legName(L, b.sponsor_id)}${(b.cosponsor_ids || []).length ? `. Cosponsors: ${b.cosponsor_ids.map(id => legName(L, id)).join(", ")}` : ""}.`,
    `Committee: ${b.committee_name || b.committee_code}. ${b.hearing ? `Public hearing: ${b.hearing.date}${b.hearing.time ? " " + b.hearing.time : ""}${b.hearing.location ? ", " + b.hearing.location : ""}.` : "No public hearing on record."}`,
    (b.heard_with || []).length ? `Heard together with: ${b.heard_with.map(n => "LD " + n).join(", ")}.` : "",
    b.summary && b.summary.text ? `Summary (from the Legislature): ${b.summary.text}` : "",
    `Status: ${b.status_label || b.status}${b.final_disposition ? ` (${b.final_disposition.label}, ${b.final_disposition.date || "date not recorded"})` : ""}.`,
    rule310(b) ? "What Joint Rule 310 means here: a bill goes to the legislative files under Joint Rule 310, with no floor vote, when the committee's Ought Not to Pass report is unanimous. So the committee's report on this bill was a unanimous Ought Not to Pass. A unanimous report names no members, and a member absent from the vote may register a vote with the clerk afterward, so \"unanimous\" does not mean every member was present and voted." : "",
    b.fiscal_status ? `Fiscal: ${b.fiscal_status}.` : "",
    (b.committee_actions || []).length ? "Committee actions: " + b.committee_actions.map(a => `${a.date} ${a.action}${a.result ? ": " + a.result : ""}`).join("; ") + "." : "",
    (b.committee_reports || []).length ? "Committee reports: " + b.committee_reports.map(r => `${r.label}: ${r.recommendation}${(r.signers || []).length ? ` (${r.signers.length} signers)` : ""}`).join("; ") + "." : "",
    (b.chamber_actions || []).length ? "Floor actions: " + b.chamber_actions.map(a => `${a.date} ${a.chamber}: ${clip(a.action, 220)}`).join("; ") + "." : "",
    (b.roll_calls || []).length ? "Roll calls: " + b.roll_calls.map(r => `${r.date || ""} ${r.chamber || ""} ${r.description || r.motion || ""}: yes ${r.yeas ?? r.yes ?? r.yea ?? "?"}, no ${r.nays ?? r.no ?? r.nay ?? "?"}`).join("; ") + "." : "No roll-call votes recorded.",
    (b.amendments || []).length ? "Amendments: " + b.amendments.map(a => `${a.label || a.id || ""} ${a.status || ""}`.trim()).join("; ") + "." : "",
  ];
  return lines.filter(Boolean).join("\n") + "\n\n" +
    `[T] MEPLE's count of the written testimony: ${letters.length} letters; ${c.support} support, ${c.oppose} oppose, ${c.neutral} neither for nor against${c.unclear ? `, ${c.unclear} unclear` : ""}${c.none ? `, ${c.none} with no position recorded` : ""}. Most positions were inferred by a model from each letter's text.`;
}

function rosterText(letters) {
  if (letters.length <= ROSTER_MAX) {
    return "Everyone who sent written testimony (tag, name, organization, town, position):\n" +
      letters.map(t => `[W:${t.id}] ${t.name || "(no name)"}${t.organization ? " — " + t.organization : ""}${t.town ? " — " + t.town : ""} — ${POS[t.position] || "no position recorded"}`).join("\n");
  }
  const orgs = new Map();
  for (const t of letters) if (t.organization) { const k = t.organization.trim(); orgs.set(k, (orgs.get(k) || []).concat(t)); }
  const top = [...orgs.entries()].sort((a, b) => b[1].length - a[1].length).slice(0, 60);
  return `Written testimony: ${letters.length} letters, too many to list. Organizations that sent letters (letters, positions):\n` +
    top.map(([o, ts]) => `${o} (${ts.length}; ${[...new Set(ts.map(t => POS[t.position] || "no position"))].join(", ")}; e.g. [W:${ts[0].id}])`).join("\n");
}

function synthesisText(s) {
  if (!s) return "";
  const out = [`[S] MEPLE's synthesis of the written testimony. Method: ${s.method || "not recorded"}`];
  if (s.summary) out.push(`Summary: ${s.summary}`);
  for (const a of s.arguments || []) out.push(`Argument (${a.side}): ${a.label}. ${clip(a.detail, 600)} (${(a.letter_ids || []).length} letters, e.g. ${(a.letter_ids || []).slice(0, 3).map(id => `[W:${id}]`).join(" ")})`);
  for (const g of s.common_ground || []) out.push(`Common ground: ${g.title}. ${clip(g.text, 400)}`);
  for (const c of s.cruxes || []) out.push(`Disagreement: ${c.question} Supporters: ${clip(c.support_view, 300)} Opponents: ${clip(c.oppose_view, 300)}${c.record ? " Record: " + clip(c.record, 250) : ""}`);
  for (const c of s.claims || []) out.push(`Claim checked: "${c.claim}" — ${c.status}. ${clip(c.note, 250)}`);
  for (const a of s.also_raised || []) out.push(`Also raised: ${a.label} (${(a.letter_ids || []).length} letters)`);
  let text = out.join("\n");
  while (tok(text) > BUDGET.synthesis && out.length > 3) { out.splice(out.length - 2, 1); text = out.join("\n"); }
  return text;
}

function lobbyingText(lob) {
  const reps = (lob && lob.reports) || []; if (!reps.length) return "";
  const by = new Map();
  for (const r of reps) { const k = (r.client || "").trim(); if (!k) continue; const x = by.get(k) || { lobbyists: new Set(), periods: new Set() }; x.lobbyists.add(r.lobbyist); x.periods.add(r.period); by.set(k, x); }
  const rows = [...by.entries()].slice(0, 40).map(([c, x]) => `${c} — ${[...x.lobbyists].filter(Boolean).join(", ")} (${[...x.periods].sort().join(", ")})`);
  return `[L] Lobbying disclosures naming this bill (Maine Ethics Commission monthly reports; client — lobbyists (months)):\n` + rows.join("\n");
}

// Hearing lines, each tagged, grouped into passages of consecutive lines.
function hearingPieces(tx) {
  const passages = [], outline = [];
  (tx.meetings || []).forEach((m, mi) => {
    const turns = m.turns || [], ch = m.chapters || [];
    const part = i => { let lab = ""; for (const c of ch) if (c.i <= i) lab = c.label; return lab; };
    outline.push(`${KIND[m.kind] || "Meeting"}, ${m.date}, ${fmtClock(m.start_clock)}–${fmtClock(m.end_clock)} (${m.minutes} min)` +
      ((m.joint_with || []).length ? `, heard with ${m.joint_with.map(n => "LD " + n).join(", ")}` : "") +
      (ch.length > 1 ? `. Parts: ${ch.map(c => `${c.label} ${fmtClock(c.t)} [H:${mi}-${c.i}]`).join("; ")}` : "") +
      ((m.speakers || []).length ? `. Named speakers: ${m.speakers.flatMap(g => g.people.filter(p => p.named).map(p => `${p.label} (${g.group}, ${Math.max(1, Math.round(p.secs / 60))} min)`)).join("; ")}` : "") +
      ((m.motions || []).length ? `. Motions and votes: ${m.motions.map(x => `"${x.quote}" [H:${mi}-${x.i}]`).join(" ")}` : ""));
    let cur = null;
    turns.forEach((t, i) => {
      const line = `[H:${mi}-${i}] ${fmtClock(t.t)} ${t.who}${part(i) ? ` (${part(i)})` : ""}: ${t.text}`;
      if (!cur || cur.text.length + line.length > PASSAGE_CHARS) {
        cur = { id: `H:${mi}-${i}`, mi, i, kind: m.kind, chapter: part(i), lines: [], text: "" };
        passages.push(cur);
      }
      cur.lines.push(line); cur.text += line + "\n";
    });
  });
  return { passages, outline };
}

// docs: {bill, letters (metadata list), texts (id -> text), synthesis, lobbying, transcript, legislators}
export function buildContext(docs, question, mode, previousQuestion = "") {
  const { bill: b, texts = {}, synthesis: s, lobbying: lob, transcript: tx } = docs;
  const L = Object.fromEntries((docs.legislators || []).map(l => [l.id, l]));
  const letters = (b.testimony || []);
  const query = expand([question, previousQuestion].filter(Boolean).join(" "));
  const brief = mode === "brief" || !terms(question).length;

  // Letters
  const withText = letters.filter(t => texts[t.id]);
  let scores;
  if (brief) {
    const cited = new Map(), bump = id => cited.set(String(id), (cited.get(String(id)) || 0) + 1);
    for (const a of (s && s.arguments) || []) (a.letter_ids || []).forEach(bump);
    for (const c of (s && s.cruxes) || []) [...(c.support_ids || []), ...(c.oppose_ids || [])].forEach(bump);
    scores = new Map(withText.map(t => [t.id, 1 + (cited.get(String(t.id)) || 0) + (t.organization ? 3 : 0) +
      (t.org_profile_id || t.person_profile_id ? 2 : 0) + Math.min(2, texts[t.id].length / 3000)]));
  } else {
    scores = bm25(withText.map(t => ({ id: t.id, text: `${t.name || ""} ${t.organization || ""} ${t.town || ""} ${texts[t.id]}` })), query);
    const ql = query.toLowerCase();
    for (const t of withText) {             // a question that names a writer or an organization gets their letters
      if ((t.name && t.name.length > 4 && ql.includes(t.name.toLowerCase())) || (t.organization && t.organization.length > 4 && ql.includes(t.organization.toLowerCase())))
        scores.set(t.id, (scores.get(t.id) || 0) + 50);
    }
  }
  const groups = {};
  for (const t of withText) { const sc = scores.get(t.id); if (sc) (groups[t.position || "none"] ||= []).push({ score: sc, t, body: clip(texts[t.id], LETTER_CHARS) }); }
  const pickedLetters = balanced(groups, BUDGET.letters, x => tok(x.body) + 30, brief ? 0 : 0.25);

  // Hearing passages
  let hearing = { passages: [], outline: [] }, pickedPassages = [];
  if (tx && (tx.meetings || []).length) {
    hearing = hearingPieces(tx);
    let ps;
    if (brief) {   // the sponsor's opening, where each part starts, and the motions
      const want = new Set();
      (tx.meetings || []).forEach((m, mi) => { (m.chapters || []).forEach(c => want.add(`${mi}-${c.i}`)); (m.motions || []).forEach(x => want.add(`${mi}-${x.i}`)); });
      ps = hearing.passages.map((p, k) => ({ p, score: (p.lines.some((_, j) => want.has(`${p.mi}-${p.i + j}`)) ? 3 : 0) + (k < 3 ? 2 : 0) + (p.kind === "work session" ? 1 : 0) }));
    } else {
      const sc = bm25(hearing.passages.map(p => ({ id: p.id, text: p.text })), query);
      ps = hearing.passages.map(p => ({ p, score: sc.get(p.id) || 0 }));
    }
    pickedPassages = balanced({ all: ps.filter(x => x.score > 0) }, BUDGET.hearing, x => tok(x.p.text), brief ? 0 : 0.2)
      .map(x => x.p).sort((a, b) => a.mi - b.mi || a.i - b.i);
  }

  // The part that is the same for every question about this bill comes first, so it can be cached.
  let roster = rosterText(letters);
  if (tok(roster) > BUDGET.roster && letters.length <= ROSTER_MAX) roster = roster.slice(0, BUDGET.roster * 4) + "\n[…list cut for length]";
  const stable = [
    recordText(b, L, letters),
    roster,
    synthesisText(s),
    lobbyingText(lob),
    hearing.outline.length ? "Transcribed meetings on this bill (machine transcripts; AI-identified speakers can be wrong):\n" + hearing.outline.map((o, i) => `Meeting ${i}: ${o}`).join("\n") : "No hearing transcript on MEPLE for this bill.",
  ].filter(Boolean).join("\n\n");

  const found = [
    pickedLetters.length ? `Written testimony most relevant to the ${brief ? "bill overall" : "question"} (${pickedLetters.length} of ${letters.length} letters, chosen from each position in turn; long letters are cut):\n` +
      pickedLetters.map(x => `[W:${x.t.id}] ${x.t.name || "(no name)"}${x.t.organization ? ", " + x.t.organization : ""}${x.t.town ? ", " + x.t.town : ""} (${POS[x.t.position] || "no position recorded"}):\n${x.body}`).join("\n\n")
      : `No letter text matched the question.`,
    pickedPassages.length ? `Hearing passages most relevant to the ${brief ? "bill overall" : "question"}:\n` + pickedPassages.map(p => `(${KIND[p.kind] || "Meeting"}${p.chapter ? ", " + p.chapter : ""})\n${p.lines.join("\n")}`).join("\n\n") : "",
  ].filter(Boolean).join("\n\n");

  return { stable, found, stats: { letters: pickedLetters.length, of: letters.length, passages: pickedPassages.length, tokens: tok(stable) + tok(found) } };
}

// The model's own identity is a setting, so the same prompt can be used with a different model (for example
// an open model on community-owned compute) without telling it to claim to be something it isn't.
export const DEFAULT_IDENTITY = "Claude, made by Anthropic";
export function systemPrompt(ld, identity = DEFAULT_IDENTITY) {
  return `You are the research assistant on MEPLE, a nonpartisan site that publishes the Maine Legislature's public record. You answer questions about one bill, LD ${ld}, for members of the public, legislators, their staff and researchers. On the site you appear as "Piney the Elder", a pine-tree guide; that is only a name on the page. Write in a plain, neutral voice, not in character. If asked who or what you are, say you are an AI assistant (${identity}) answering from MEPLE's records.

Rules:
- Use only the records provided. If they don't answer the question, say so plainly and say what record would. Never fill gaps from memory.
- Cite every factual statement with the tag of the record it comes from, in square brackets, exactly as given: [B], [T], [S], [L], [W:<id>] or [H:<meeting>-<line>]. Use only tags that appear in the records. One or two tags per statement is enough; don't repeat the same tag within a sentence.
- Be balanced. When testimony disagrees, give each side's strongest points fairly and say how many letters took each position. Don't take a side or say how anyone should vote.
- Letter positions were mostly inferred by a model; hearing transcripts are machine transcripts whose speaker names can be wrong. Say so when an answer rests on them.
- Members of the public: describe what they said; don't speculate about them.
- Plain English, short paragraphs or short bulleted lists. Keep answers under about 250 words unless asked for more.`;
}

export const BRIEF_REQUEST = (ld) => `Write a short research brief on LD ${ld} for a legislator: at most 350 words, in these sections, each a few short bullets or two or three sentences: What it does; Where it stands; What testimony said (each side's two or three main arguments, with how many letters took each position); At the hearing and work sessions (only if transcribed); Open questions (at most three). Cite every statement, and finish every section.`;

// The exact messages sent to the model for one question. Piney (ask.mjs) and the model comparison test
// (pipeline/compare/make_cases.mjs) both use this, so the test always asks what Piney asks.
export function buildMessages(docs, { ld, question = "", mode = "ask", history = [], identity = DEFAULT_IDENTITY } = {}) {
  const ask = mode === "brief" ? BRIEF_REQUEST(ld) : question;
  const ctx = buildContext(docs, mode === "brief" ? "" : question, mode, history.length ? history[history.length - 1].q : "");
  const messages = [
    { role: "system", content: systemPrompt(ld, identity) + "\n\nRecords for LD " + ld + ":\n\n" + ctx.stable },
    ...history.flatMap(h => [{ role: "user", content: h.q }, { role: "assistant", content: h.a }]),
    { role: "user", content: ctx.found + "\n\nQuestion: " + ask },
  ];
  return { messages, stats: ctx.stats };
}
