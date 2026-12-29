// Local stand-in for Netlify: serves site/, passes /data/ to the MEPLE clone, runs the ask function, and fakes the model.
import http from "node:http"; import fs from "node:fs"; import path from "node:path"; import { fileURLToPath } from "node:url";
const H = path.dirname(fileURLToPath(import.meta.url)), SITE = path.join(H, "../site"), DATA = path.join(H, "../../meple/site");
const PORT = Number(process.env.PORT || 8130), FAKE = PORT + 1;
process.env.MEPLE_TEST_MEMORY_STORE = "1"; process.env.ASSEMBLYAI_API_KEY ||= "test"; process.env.ASK_GATEWAY_URL = `http://127.0.0.1:${FAKE}/v1`; process.env.ASK_DATA_ORIGIN = `http://127.0.0.1:${PORT}`;
process.env.ASK_DAILY_PER_VISITOR ||= "3";
const { default: ask } = await import("../netlify/functions/ask/ask.mjs");
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".json": "application/json", ".png": "image/png" };
let lastPrompt = "";
http.createServer(async (q, s) => {          // the fake model: quotes one real passage and one invented one
  let b = ""; for await (const c of q) b += c; const j = JSON.parse(b); lastPrompt = j.messages.map(m => typeof m.content === "string" ? m.content : JSON.stringify(m.content)).join("\n");
  const real = (lastPrompt.match(/An Act[^\n"]{30,80}/) || ["An Act"])[0];
  const brief = /Write a short research brief/.test(lastPrompt.slice(-3000));
  await new Promise(r => setTimeout(r, 2500));
  s.setHeader("content-type", "application/json");
  s.end(JSON.stringify({ choices: [{ message: { content: brief ? `#### What it does\n- The record calls it "${real}" [B]\n- **Test** line with a made-up quote: "this sentence was never in any record at all, anywhere" [T]\n\n#### Where it stands\nIt did not pass. [B]` : `A follow-up answer from the test model. [B]` }, finish_reason: "stop" }], usage: { prompt_tokens: 10, completion_tokens: 5 } }));
}).listen(FAKE);
http.createServer(async (q, s) => {
  const u = new URL(q.url, `http://127.0.0.1:${PORT}`);
  if (u.pathname === "/api/ask") {
    const chunks = []; for await (const c of q) chunks.push(c);
    const req = new Request(u, { method: q.method, headers: q.headers, body: q.method === "POST" ? Buffer.concat(chunks) : undefined });
    const r = await ask(req, { ip: "127.0.0.1" });
    s.writeHead(r.status, Object.fromEntries(r.headers)); if (r.body) for await (const c of r.body) s.write(c); return s.end();
  }
  const f = path.join(u.pathname.startsWith("/data/") ? DATA : SITE, decodeURIComponent(u.pathname === "/" ? "/index.html" : u.pathname));
  if (!f.startsWith(u.pathname.startsWith("/data/") ? DATA : SITE) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) { s.writeHead(404); return s.end("not found"); }
  s.writeHead(200, { "content-type": TYPES[path.extname(f)] || "application/octet-stream" }); fs.createReadStream(f).pipe(s);
}).listen(PORT, () => console.log("ready", PORT));
