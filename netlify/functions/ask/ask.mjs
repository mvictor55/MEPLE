// MEPLE for legislators: "Ask about a bill". A copy of MEPLE's own function (github.com/mvictor55/MEPLE), made by build.py.
// It reads bill records from MEPLE (ASK_DATA_ORIGIN, default https://me-ple.netlify.app) and keeps its own daily counts.
//
// Anyone can ask, up to a small number of questions a day per visitor. People with an access key (optional) get
// their own, higher daily limit. A cap on questions per day across everyone limits what a day can cost.
//
//   GET  /api/ask                      is Ask on, and how many questions this visitor has left today
//   POST /api/ask {ld, question, mode, history}
//        streams newline-delimited JSON: {"type":"wait"} every few seconds while the model works, then
//        {"type":"answer", text, model, remaining} or {"type":"error", message}
//
// Settings (Netlify: Site configuration > Environment variables):
//   ASSEMBLYAI_API_KEY   the key that also runs the transcripts; Claude is reached through AssemblyAI's LLM Gateway
//   ASK_DAILY_PER_VISITOR  optional, questions a day for a visitor without a key, default 5
//   MEPLE_ACCESS_KEYS    optional, people with a higher limit: {"<sha-256 of their key>": {"name": "...", "daily": 25}, ...}
//                        made by: python -m pipeline.access_key "Their name"
//   ASK_MODEL            optional, default claude-opus-5-5
//   ASK_MODEL_IDENTITY   optional, what the model says it is if asked; default "Claude, made by Anthropic".
//                        Set it whenever ASK_MODEL is not a Claude model.
//   ASK_GATEWAY_URL      optional, any OpenAI-compatible chat endpoint; default AssemblyAI's LLM Gateway
//   ASK_DAILY_TOTAL      optional, questions per day across everyone, default 150
//   ASK_PROMPT_CACHE     optional, "0" turns off prompt caching
//
// Trying an open model (a trial that can be switched off again with one setting):
//   ASK_TRIAL_MODEL      optional. "sea-lion" sends each question to SEA-LION v5 on Public AI first; if that fails or
//                        takes too long, Claude answers instead. Every answer says which model wrote it. Remove the
//                        setting (or leave it empty) to go back to Claude alone.
//   PUBLICAI_API_KEY     the Public AI key, needed only while ASK_TRIAL_MODEL is set
//
// Only counts and token totals are stored (Netlify Blobs, store "ask-usage"); questions and answers are not.
// Visitors are counted by a one-day fingerprint of their network address; the address itself is never stored.

import { getStore } from "@netlify/blobs";
import { buildMessages, DEFAULT_IDENTITY, MAX_TOKENS } from "./context.mjs";

export const config = { path: "/api/ask" };

const GATEWAY = process.env.ASK_GATEWAY_URL || "https://llm-gateway.assemblyai.com/v1/chat/completions";
const MODEL = process.env.ASK_MODEL || "claude-opus-5-5";
const DAILY_TOTAL = Number(process.env.ASK_DAILY_TOTAL || 150);
const DAILY_VISITOR = Number(process.env.ASK_DAILY_PER_VISITOR || 5);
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

// Every quoted passage of 25 characters or more in an answer should appear word for word in what the model was sent.
const flat = t => String(t || "").toLowerCase().replace(/[\u2018\u2019]/g, "'").replace(/[^a-z0-9']+/g, " ").trim();
export function quoteCheck(text, sent) {
  const q = [...String(text).matchAll(/[\u201c"]([^\u201d"\n]{25,})[\u201d"]/g)].map(m => m[1]), h = flat(sent);
  return { found: q.length, missing: q.filter(x => !h.includes(flat(x.replace(/\s*\[[^\]]*\]\s*/g, " ")))).length };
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

// The models that can answer. Claude is always there; a trial model, when switched on, is asked first.
const PROVIDERS = {
  claude: {
    name: /^claude/i.test(MODEL) ? "Claude" : MODEL, maker: /^claude/i.test(MODEL) ? "Anthropic" : "", via: process.env.ASK_GATEWAY_URL ? new URL(GATEWAY).host : "AssemblyAI",
    url: GATEWAY, model: MODEL, keyEnv: "ASSEMBLYAI_API_KEY", auth: "plain",
    identity: process.env.ASK_MODEL_IDENTITY || DEFAULT_IDENTITY, cache: process.env.ASK_PROMPT_CACHE !== "0",
  },
  "sea-lion": {
    name: "SEA-LION v5", maker: "AI Singapore", via: "Public AI",
    url: process.env.ASK_TRIAL_URL || "https://api.publicai.co/v1/chat/completions", model: "aisingapore/Qwen-SEA-LION-v5-397B-A17B",
    keyEnv: "PUBLICAI_API_KEY", auth: "bearer", identity: "SEA-LION, an open model from AI Singapore",
    params: { reasoning_effort: "none" },      // this model reasons at length unless told not to, and runs out of room
    stream: true,                              // Public AI's gateway times out on slow answers unless they are streamed
    timeoutMs: 22_000,                         // leaves Claude time to answer inside the 50 seconds if this one stalls
  },
};
function lineup() {
  const t = (process.env.ASK_TRIAL_MODEL || "").trim().toLowerCase(), trial = t !== "claude" && PROVIDERS[t];
  return trial && process.env[trial.keyEnv] ? [trial, PROVIDERS.claude] : [PROVIDERS.claude];
}
const shown = p => ({ name: p.name, maker: p.maker, via: p.via });

// Collect an answer the service sends in pieces.
async function readStream(r) {
  const dec = new TextDecoder(), reader = r.body.getReader();
  let buf = "", text = "", finish = null, usage = {};
  const take = line => {
    if (!line.startsWith("data:")) return;
    const data = line.slice(5).trim();
    if (!data || data === "[DONE]") return;
    let ev; try { ev = JSON.parse(data); } catch { return; }
    if (ev.usage) usage = ev.usage;
    for (const ch of ev.choices || []) {
      if (typeof ch.delta?.content === "string") text += ch.delta.content;
      if (ch.finish_reason) finish = ch.finish_reason;
    }
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const lines = buf.split("\n"); buf = lines.pop();
    lines.forEach(l => take(l.trim()));
  }
  take(buf.trim());
  return { text, finish, usage };
}

async function callModel(p, messages, maxTokens, signal) {
  const key = process.env[p.keyEnv] || "";
  const headers = { "content-type": "application/json", authorization: p.auth === "bearer" ? `Bearer ${key}` : key };
  if (p.auth === "bearer") headers["user-agent"] = "MEPLE/1.0 (+https://me-ple.netlify.app)";
  const send = async (msgs) => fetch(p.url, {
    method: "POST", signal, headers,
    body: JSON.stringify({ model: p.model, max_tokens: maxTokens, messages: msgs, ...(p.params || {}),
                           ...(p.stream ? { stream: true, stream_options: { include_usage: true } } : {}) }),
  });
  let r = await send(messages);
  if (r.status >= 400 && r.status < 500 && ![401, 403, 429].includes(r.status) && messages.some(m => m.cache_control)) {   // caching is a gateway beta; retry without it
    r = await send(messages.map(({ cache_control, ...m }) => m));
  }
  if (r.status === 429) throw Object.assign(new Error(`${p.name} is busy right now (the per-minute limit is shared). Please try again in a minute.`), { user: true });
  if (!r.ok) throw new Error(`The model call failed (${r.status}): ${(await r.text()).slice(0, 300)}`);
  let text, finish, usage;
  if (p.stream) ({ text, finish, usage } = await readStream(r));
  else {
    const out = await r.json();
    const content = out.choices?.[0]?.message?.content;
    text = typeof content === "string" ? content : (content || []).map(x => x.text || "").join("");
    finish = out.choices?.[0]?.finish_reason; usage = out.usage || {};
  }
  text = (text || "").replace(/<think>[\s\S]*?<\/think>/g, "").trim();
  if (!text) throw new Error("The model returned an empty answer.");
  // If the answer ran into the length limit, end it at its last complete line or sentence and say so.
  const cut = ["length", "max_tokens"].includes(finish);
  if (cut) {
    const lines = text.trimEnd().split("\n"), last = lines.pop() || "";
    const ended = last.match(/^[\s\S]*[.!?:)\]](?=\s|$)/);          // the part of the last line that is complete
    text = (ended ? [...lines, ended[0]] : lines).join("\n").trimEnd() || text;
  }
  return { text, cut, usage: usage || {} };
}

export default async (req, context) => {
  if (!process.env.ASSEMBLYAI_API_KEY) return json({ on: false, error: "Ask isn't set up yet: the model key is missing." }, 503);
  const user = await who(req, context);
  const store = usageStore();

  if (req.method === "GET") {
    const { mine, all } = await usage(store, user);
    const models = lineup();
    return json({ on: true, name: user.name, key: user.keyState || (user.name ? "ok" : ""), daily: user.daily,
                  remaining: all.count >= DAILY_TOTAL ? 0 : Math.max(0, user.daily - mine.count), full: all.count >= DAILY_TOTAL,
                  model: shown(models[0]), backup: models[1] ? shown(models[1]) : null,
                  today: { answered_by: all.by || {}, fell_back: all.fell_back || 0 } });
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
  // Count the question before a model is called, so a burst of requests can't run past the limits.
  mine.count += 1; all.count += 1;
  await store.setJSON(`${d}/${user.hash}`, mine);
  await store.setJSON(`${d}/_total`, all);

  const origin = process.env.ASK_DATA_ORIGIN || "https://me-ple.netlify.app";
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
        // Ask each model in turn: the trial model first when one is switched on, then Claude.
        const models = lineup();
        let out, used, ctx, why = "", sent = "";
        for (let i = 0; i < models.length; i++) {
          const p = models[i], last = i === models.length - 1;
          const { messages, stats } = buildMessages(docs, { ld, question, mode, history, identity: p.identity });
          sent = messages.map(m => typeof m.content === "string" ? m.content : JSON.stringify(m.content)).join("\n");
          if (!ctx) { ctx = { stats }; send({ type: "context", letters: stats.letters, of: stats.of, passages: stats.passages }); }
          if (p.cache) messages[0].cache_control = { type: "ephemeral" };
          const own = new AbortController(), stop = () => own.abort();
          abort.signal.addEventListener("abort", stop);
          const limit = !last && p.timeoutMs ? setTimeout(stop, p.timeoutMs) : null;
          try { out = await callModel(p, messages, MAX_TOKENS[mode], own.signal); used = p; break; }
          catch (e) {
            if (last || abort.signal.aborted) throw e;
            why = e.name === "AbortError" ? `no answer in ${Math.round(p.timeoutMs / 1000)} s` : String(e.message || e).slice(0, 160);
          } finally { clearTimeout(limit); abort.signal.removeEventListener("abort", stop); }
        }
        const secs = Math.round((Date.now() - began) / 1000);
        const tin = out.usage.prompt_tokens || 0, tout = out.usage.completion_tokens || 0;
        const now = await usage(store, user);        // read again: others may have asked while the model was working
        await store.setJSON(`${d}/${user.hash}`, { ...now.mine, tokens_in: now.mine.tokens_in + tin, tokens_out: now.mine.tokens_out + tout });
        await store.setJSON(`${d}/_total`, { ...now.all, tokens_in: now.all.tokens_in + tin, tokens_out: now.all.tokens_out + tout,
                                             by: { ...(now.all.by || {}), [used.name]: ((now.all.by || {})[used.name] || 0) + 1 },
                                             fell_back: (now.all.fell_back || 0) + (why ? 1 : 0) });
        // One line per answer in Netlify's function log: which model, how long, and why a trial model was passed over. Never the question.
        console.log(`ask ld=${ld} mode=${mode} model="${used.name}" secs=${secs} cut=${out.cut}` + (why ? ` fell_back_from="${models[0].name}" because="${why}"` : ""));
        send({ type: "answer", text: out.text, cut: out.cut, secs, model: used.name, fallback: !!why,
               letters: ctx.stats.letters, of: ctx.stats.of, passages: ctx.stats.passages, remaining: Math.max(0, user.daily - mine.count),
               cached: out.usage.prompt_tokens_details?.cached_tokens || 0, quotes: quoteCheck(out.text, sent) });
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
