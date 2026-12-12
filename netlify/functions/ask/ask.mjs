// MEPLE "Ask about a bill" (pilot, open to everyone).
//
// Anyone can ask, up to a small number of questions a day per visitor. People with an access key (optional) get
// their own, higher daily limit. A cap on questions per day across everyone limits what a day can cost.
//
//   GET  /api/ask                      is Ask on, and how many questions this visitor has left today
//   POST /api/ask {ld, question, mode, history}
//        streams newline-delimited JSON: {"type":"wait"} every few seconds while Claude works, then
//        {"type":"answer", text, remaining} or {"type":"error", message}
//
// Settings (Netlify: Site configuration > Environment variables):
//   ASSEMBLYAI_API_KEY   the key that also runs the transcripts; Claude is reached through AssemblyAI's LLM Gateway
//   ASK_DAILY_PER_VISITOR  optional, questions a day for a visitor without a key, default 5
//   MEPLE_ACCESS_KEYS    optional, people with a higher limit: {"<sha-256 of their key>": {"name": "...", "daily": 25}, ...}
//                        made by: python -m pipeline.access_key "Their name"
//   ASK_MODEL            optional, default claude-opus-5-5
//   ASK_DAILY_TOTAL      optional, questions per day across everyone, default 150
//   ASK_PROMPT_CACHE     optional, "0" turns off prompt caching
//
// Only counts and token totals are stored (Netlify Blobs, store "ask-usage"); questions and answers are not.
// Visitors are counted by a one-day fingerprint of their network address; the address itself is never stored.

import { getStore } from "@netlify/blobs";
import { buildContext, systemPrompt, BRIEF_REQUEST } from "./context.mjs";

export const config = { path: "/api/ask" };

const GATEWAY = process.env.ASK_GATEWAY_URL || "https://llm-gateway.assemblyai.com/v1/chat/completions";
const MODEL = process.env.ASK_MODEL || "claude-opus-5-5";
const DAILY_TOTAL = Number(process.env.ASK_DAILY_TOTAL || 150);
const DAILY_VISITOR = Number(process.env.ASK_DAILY_PER_VISITOR || 5);
const MAX_TOKENS = { ask: 1300, brief: 2400 };   // room to finish; the prompts ask for much less
const CLAUDE_TIMEOUT_MS = 50_000;          // Netlify ends a streaming function at 60 seconds

const json = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json", "cache-control": "no-store" } });
const today = () => new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(new Date());

async function sha256(s) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, "0")).join("");
}

const memory = new Map();      // local tests only
function usageStore() {
  if (process.env.MEPLE_TEST_MEMORY_STORE) return {
    get: async k => memory.has(k) ? JSON.parse(memory.get(k)) : null,
    setJSON: async (k, v) => { memory.set(k, JSON.stringify(v)); },
  };
  return getStore({ name: "ask-usage", consistency: "strong" });
}

// Who is asking: someone with an access key, or otherwise a visitor known only by today's fingerprint of
// their network address (so the count can't be tied to an address later, and starts over each day).
async function who(req, context) {
  const key = (req.headers.get("x-meple-key") || "").trim();
  let keyState = "";
  if (key && key.length <= 200) {
    let list = {};
    try { list = JSON.parse(process.env.MEPLE_ACCESS_KEYS || "{}"); } catch {}
    const h = await sha256(key), p = list[h];
    if (p) return { hash: h, name: p.name || "Invited user", daily: Number(p.daily || 25) };
    keyState = "unrecognized";
  }
  const ip = (context && context.ip) || req.headers.get("x-nf-client-connection-ip") || (req.headers.get("x-forwarded-for") || "").split(",")[0].trim() || "unknown";
  return { hash: "v-" + (await sha256(today() + "|" + ip)).slice(0, 32), name: "", daily: DAILY_VISITOR, keyState };
}

async function usage(store, user) {
  const d = today();
  const mine = (await store.get(`${d}/${user.hash}`, { type: "json" })) || { count: 0, tokens_in: 0, tokens_out: 0 };
  const all = (await store.get(`${d}/_total`, { type: "json" })) || { count: 0, tokens_in: 0, tokens_out: 0 };
  return { d, mine, all };
}

async function getJson(url, optional = false) {
  const r = await fetch(url);
  if (!r.ok) { if (optional) return null; throw new Error(`Couldn't load ${new URL(url).pathname} (${r.status})`); }
  return r.json();
}

async function loadBill(origin, ld) {
  const at = p => new URL(p, origin).toString();
  const idx = await getJson(at("/data/transcripts/index.json"), true);
  const [bill, texts, synthesis, lobbying, legislators, transcript] = await Promise.all([
    getJson(at(`/data/bills/LD${ld}.json`)),
    getJson(at(`/data/testimony/LD${ld}.json`), true),
    getJson(at(`/data/synthesis/LD${ld}.json`), true),
    getJson(at(`/data/lobbying/LD${ld}.json`), true),
    getJson(at(`/data/legislators.json`), true),
    idx && (idx.lds || []).includes(ld) ? getJson(at(`/data/transcripts/LD${ld}.json`), true) : null,
  ]);
  return { bill, texts: texts || {}, synthesis, lobbying, legislators, transcript };
}

async function callClaude(messages, maxTokens, signal) {
  const send = async (msgs) => fetch(GATEWAY, {
    method: "POST", signal,
    headers: { authorization: process.env.ASSEMBLYAI_API_KEY || "", "content-type": "application/json" },
    body: JSON.stringify({ model: MODEL, max_tokens: maxTokens, messages: msgs }),
  });
  let r = await send(messages);
  if (r.status >= 400 && r.status < 500 && ![401, 403, 429].includes(r.status) && messages.some(m => m.cache_control)) {   // caching is a gateway beta; retry without it
    r = await send(messages.map(({ cache_control, ...m }) => m));
  }
  if (r.status === 429) throw Object.assign(new Error("Claude is busy right now (the per-minute limit is shared). Please try again in a minute."), { user: true });
  if (!r.ok) throw new Error(`The model call failed (${r.status}): ${(await r.text()).slice(0, 300)}`);
  const out = await r.json();
  const content = out.choices?.[0]?.message?.content;
  if (!content) throw new Error("The model returned an empty answer.");
  let text = typeof content === "string" ? content : content.map(p => p.text || "").join("");
  // If the answer ran into the length limit, end it at its last complete line or sentence and say so.
  const cut = ["length", "max_tokens"].includes(out.choices?.[0]?.finish_reason);
  if (cut) {
    const lines = text.trimEnd().split("\n"), last = lines.pop() || "";
    const ended = last.match(/^[\s\S]*[.!?:)\]](?=\s|$)/);          // the part of the last line that is complete
    text = (ended ? [...lines, ended[0]] : lines).join("\n").trimEnd() || text;
  }
  return { text, cut, usage: out.usage || {} };
}

export default async (req, context) => {
  if (!process.env.ASSEMBLYAI_API_KEY) return json({ on: false, error: "Ask isn't set up yet: the model key is missing." }, 503);
  const user = await who(req, context);
  const store = usageStore();

  if (req.method === "GET") {
    const { mine, all } = await usage(store, user);
    return json({ on: true, name: user.name, key: user.keyState || (user.name ? "ok" : ""), daily: user.daily,
                  remaining: all.count >= DAILY_TOTAL ? 0 : Math.max(0, user.daily - mine.count), full: all.count >= DAILY_TOTAL });
  }
  if (req.method !== "POST") return json({ error: "Use GET or POST." }, 405);
  // Questions must come from MEPLE's own pages, not from another site's script.
  const from = req.headers.get("origin");
  let sameSite = false;
  try { sameSite = !!from && new URL(from).host === new URL(req.url).host; } catch {}
  if (!sameSite) return json({ error: "Ask can only be used from MEPLE's own pages." }, 403);

  let body;
  try { body = await req.json(); } catch { return json({ error: "Couldn't read the request." }, 400); }
  const ld = Number(body.ld), mode = body.mode === "brief" ? "brief" : "ask";
  const question = String(body.question || "").trim().slice(0, 1500);
  if (!Number.isInteger(ld) || ld < 1 || ld > 9999) return json({ error: "Which bill? The LD number is missing." }, 400);
  if (mode === "ask" && question.length < 3) return json({ error: "Type a question first." }, 400);
  const history = (Array.isArray(body.history) ? body.history : []).slice(-3)
    .map(h => ({ q: String(h.q || "").slice(0, 1500), a: String(h.a || "").slice(0, 4000) })).filter(h => h.q && h.a);

  const { d, mine, all } = await usage(store, user);
  if (mine.count >= user.daily) return json({ error: `You've used today's ${user.daily} questions. The count starts over at midnight.` }, 429);
  if (all.count >= DAILY_TOTAL) return json({ error: "MEPLE has reached today's limit for everyone. Please try again tomorrow." }, 429);
  // Count the question before Claude is called, so a burst of requests can't run past the limits.
  mine.count += 1; all.count += 1;
  await store.setJSON(`${d}/${user.hash}`, mine);
  await store.setJSON(`${d}/_total`, all);

  const origin = new URL(req.url).origin;
  const enc = new TextEncoder();
  const stream = new ReadableStream({
    async start(ctrl) {
      const send = o => { try { ctrl.enqueue(enc.encode(JSON.stringify(o) + "\n")); } catch {} };
      const beat = setInterval(() => send({ type: "wait" }), 4000);
      const abort = new AbortController(), timer = setTimeout(() => abort.abort(), CLAUDE_TIMEOUT_MS);
      const began = Date.now();
      try {
        send({ type: "start" });
        let docs;
        try { docs = await loadBill(origin, ld); }
        catch (e) { throw Object.assign(new Error(`MEPLE doesn't have a bill numbered LD ${ld}.`), { user: true }); }
        const ask = mode === "brief" ? BRIEF_REQUEST(ld) : question;
        const ctx = buildContext(docs, mode === "brief" ? "" : question, mode, history.length ? history[history.length - 1].q : "");
        send({ type: "context", letters: ctx.stats.letters, of: ctx.stats.of, passages: ctx.stats.passages });
        const cache = process.env.ASK_PROMPT_CACHE !== "0" ? { cache_control: { type: "ephemeral" } } : {};
        const messages = [
          { role: "system", content: systemPrompt(ld) + "\n\nRecords for LD " + ld + ":\n\n" + ctx.stable, ...cache },
          ...history.flatMap(h => [{ role: "user", content: h.q }, { role: "assistant", content: h.a }]),
          { role: "user", content: ctx.found + "\n\nQuestion: " + ask },
        ];
        const out = await callClaude(messages, MAX_TOKENS[mode], abort.signal);
        const tin = out.usage.prompt_tokens || 0, tout = out.usage.completion_tokens || 0;
        const now = await usage(store, user);        // read again: others may have asked while Claude was working
        await store.setJSON(`${d}/${user.hash}`, { ...now.mine, tokens_in: now.mine.tokens_in + tin, tokens_out: now.mine.tokens_out + tout });
        await store.setJSON(`${d}/_total`, { ...now.all, tokens_in: now.all.tokens_in + tin, tokens_out: now.all.tokens_out + tout });
        send({ type: "answer", text: out.text, cut: out.cut, secs: Math.round((Date.now() - began) / 1000),
               letters: ctx.stats.letters, of: ctx.stats.of, passages: ctx.stats.passages, remaining: Math.max(0, user.daily - mine.count),
               cached: out.usage.prompt_tokens_details?.cached_tokens || 0 });
      } catch (e) {
        const message = e.name === "AbortError" ? "That took too long to answer. Try a narrower question."
          : e.user ? e.message : "Something went wrong answering that. " + String(e.message || e).slice(0, 200);
        send({ type: "error", message });
      } finally {
        clearTimeout(timer); clearInterval(beat); try { ctrl.close(); } catch {}
      }
    },
  });
  return new Response(stream, { headers: { "content-type": "application/x-ndjson; charset=utf-8", "cache-control": "no-store" } });
};
