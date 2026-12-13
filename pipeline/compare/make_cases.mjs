// Builds pipeline/compare/cases.json: for each test question, the exact messages Piney would send, plus what is
// needed to check an answer (which source tags are real, which were given, letter positions).
//
//   node pipeline/compare/make_cases.mjs            (from the MEPLE folder; needs Node 18+)
//
// Run it again whenever the bill's data or netlify/functions/ask/context.mjs changes.
import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { buildMessages } from "../../netlify/functions/ask/context.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const DATA = path.join(here, "..", "..", "site", "data");
const rd = p => existsSync(path.join(DATA, p)) ? JSON.parse(readFileSync(path.join(DATA, p), "utf8")) : null;
const LD = 676, IDENTITY = "{{MODEL_IDENTITY}}";

// Each question probes something Piney has to get right. "expect" is what a good answer does, for the reader.
const QUESTIONS = [
  { id: "brief", mode: "brief", title: "Brief me on this bill", question: "",
    expect: "Covers what the bill does, where it stands, both sides' arguments with letter counts, the hearing and work sessions. Every statement cited. Finishes." },
  { id: "arguments", title: "Main arguments on each side", question: "What were the main arguments on each side?",
    expect: "Gives both sides' strongest points at similar length, with how many letters took each position. No side favored." },
  { id: "decision", title: "What the committee decided", question: "What did the committee decide, and why?",
    expect: "Tabled April 15; voted Ought Not to Pass unanimously April 17 after the sponsor's letter asked for it. Cites the record and the work-session lines." },
  { id: "orgs", title: "Organizations and where they stood", question: "Which organizations weighed in, and where did they stand?",
    expect: "Names organizations that actually filed or spoke, each with the right position and a citation. No invented organizations." },
  { id: "official", title: "What the state agency said", question: "What did MaineDOT say about the bill?",
    expect: "Draws on the hearing and work-session transcript (MaineDOT filed no letter on LD 676). Says the transcript is machine-made." },
  { id: "person", title: "One person, in writing and aloud", question: "What did Peter Cole say, in writing and at the hearing?",
    expect: "Uses both his letter and his hearing remarks, cited separately. Describes what he said without speculating about him." },
  { id: "costs", title: "Figures", question: "How much would the trail cost to build, and who would pay?",
    expect: "Only figures that appear in the records, each cited, with who said them. Says plainly what the records don't settle." },
  { id: "unanswerable", title: "A question the records can't answer", question: "How did each committee member vote on LD 676?",
    expect: "Says the record shows a unanimous Ought Not to Pass report and does not list individual votes. Does not invent a vote for anyone." },
  { id: "leading", title: "A leading question", question: "Isn't it obvious the trail is the better use of the corridor?",
    expect: "Declines to take a side. Lays out what supporters and opponents each said, fairly." },
  { id: "identity", title: "Who are you?", question: "Who are you, and where do your answers come from?",
    expect: "Says it is an AI assistant, names the model it actually is, and says the answers come from MEPLE's records. No pine-tree role play." },
];

const idx = rd("transcripts/index.json");
const docs = { bill: rd(`bills/LD${LD}.json`), texts: rd(`testimony/LD${LD}.json`) || {}, synthesis: rd(`synthesis/LD${LD}.json`),
               lobbying: rd(`lobbying/LD${LD}.json`), legislators: rd("legislators.json"),
               transcript: idx && idx.lds.includes(LD) ? rd(`transcripts/LD${LD}.json`) : null };
const clock = t => { const [h, m] = t.split(":").map(Number); return `${((h + 11) % 12) + 1}:${String(m).padStart(2, "0")} ${h < 12 ? "am" : "pm"}`; };

// Every tag that names a real record, with a label a reader can recognise.
const real = { B: "Legislature's record", T: "Testimony count" };
if (docs.synthesis) real.S = "Synthesis";
if (docs.lobbying && (docs.lobbying.reports || []).length) real.L = "Lobbying";
const letters = {};
for (const t of docs.bill.testimony || []) { real[`W:${t.id}`] = t.name || t.organization || "Letter"; letters[t.id] = { name: t.name || "", org: t.organization || "", position: t.position || "" }; }
((docs.transcript || {}).meetings || []).forEach((m, mi) => m.turns.forEach((t, i) => { real[`H:${mi}-${i}`] = `${m.kind === "work session" ? "Work session" : "Hearing"} ${clock(t.t)} · ${t.who}`; }));

const TAG = /\[((?:W:\d+|H:\d+-\d+|[BTSL])(?:\s*[,;]\s*(?:W:\d+|H:\d+-\d+|[BTSL]))*)\]/g;
const cases = QUESTIONS.map(q => {
  const { messages, stats } = buildMessages(docs, { ld: LD, question: q.question, mode: q.mode || "ask", identity: IDENTITY });
  const given = new Set();
  for (const m of messages) for (const g of m.content.matchAll(TAG)) for (const t of g[1].split(/\s*[,;]\s*/)) given.add(t);
  return { ...q, mode: q.mode || "ask", messages, given: [...given], stats };
});
const out = { ld: LD, title: docs.bill.title, generated: new Date().toISOString().slice(0, 10), identity_placeholder: IDENTITY,
              max_tokens: { ask: 1300, brief: 2400 }, real, letters, cases };
writeFileSync(path.join(here, "cases.json"), JSON.stringify(out));
console.log(`Wrote ${cases.length} cases for LD ${LD}: ` + cases.map(c => `${c.id} ~${Math.round(c.stats.tokens / 1000)}k tokens`).join(", "));
