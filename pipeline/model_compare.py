"""Compare models on the questions Piney the Elder gets, side by side.

Every model is sent exactly what Piney sends (the same instructions, the same records for LD 676, the same
question), and each answer is checked automatically for the things that matter on a public-record site:
sources that don't exist, statements with no source, quotes that aren't in the records, and figures that
aren't in the records. The result is one page you open in your browser.

    python -m pipeline.model_compare models            list the models each service offers
    python -m pipeline.model_compare run                show what would run and roughly what it costs
    python -m pipeline.model_compare run --yes          run it (answers already saved are not asked again)
    python -m pipeline.model_compare run --yes --only kimi-k3          run or re-run one model (or several: a,b,c)
    python -m pipeline.model_compare report             rebuild the page from saved answers
    python -m pipeline.model_compare report --blind     hide model names (Model A, B, ...) until you choose to look

Which models are compared is set in pipeline/compare/contenders.json. A model whose service key isn't in .env
is skipped. So is a model with "find" (a pattern) instead of a fixed ID when the service's list has no match yet. Keys: ASSEMBLYAI_API_KEY (already there) and, for Public AI's service, PUBLICAI_API_KEY.

The test questions and records come from pipeline/compare/cases.json, made by pipeline/compare/make_cases.mjs
from the same code Piney runs. Answers and the report are saved under pipeline/raw/compare/ (not published).
"""
import html
import json
import re
import sys
import time
from pathlib import Path

import requests

from .synthesis import env   # reads .env the same way the other steps do

HERE = Path(__file__).resolve().parent / "compare"
OUT = Path(__file__).resolve().parent / "raw" / "compare"
CASES, CONTENDERS = HERE / "cases.json", HERE / "contenders.json"
ANSWERS, REPORT = OUT / "answers.json", OUT / "report.html"
PINEY_LIMIT_SECS = 50          # Netlify gives Piney 60 seconds; he gives the model 50

TAG = r"(?:W:\d+|H:\d+-\d+|[BTSL])"
GROUP = re.compile(rf"\[({TAG}(?:\s*[,;]\s*{TAG})*)\]")


def _read(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _write(p, obj):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def _contenders(only=None):
    rows = _read(CONTENDERS)["contenders"]
    for c in rows:
        c.setdefault("model", "")
    if only:
        want = {x.strip().lower() for x in only.split(",") if x.strip()}
        rows = [c for c in rows if want & {c["id"].lower(), c["model"].lower()}]
        if not rows:
            sys.exit(f"No contender called {only!r} in {CONTENDERS.name}.")
    return rows


def _headers(c):
    key = env(c["key_env"])
    h = {"content-type": "application/json", "user-agent": "MEPLE-model-compare/1.0"}
    if key:
        h["authorization"] = f"Bearer {key}" if c.get("auth") == "bearer" else key
    return h


def _models_url(c):
    return c.get("models_url") or c["url"].rsplit("/chat/completions", 1)[0] + "/models"


_CATALOGS = {}


def _catalog(c):
    """The service's own model list as {id: entry}, or None if it can't be read. Asked once per service."""
    url = _models_url(c)
    if url not in _CATALOGS:
        try:
            r = requests.get(url, headers=_headers(c), timeout=60)
            data = r.json() if r.status_code < 400 else None
            rows = data.get("data", data) if isinstance(data, dict) else data
            _CATALOGS[url] = {str(m["id"]): m for m in rows if isinstance(m, dict) and m.get("id")} if isinstance(rows, list) else None
        except (requests.RequestException, ValueError):
            _CATALOGS[url] = None
    return _CATALOGS[url]


def _price(entry):
    pr = entry.get("pricing") if isinstance(entry, dict) else None
    if not isinstance(pr, dict):
        return None, None
    pin = next((v for k, v in pr.items() if ("input" in k.lower() or "prompt" in k.lower()) and isinstance(v, (int, float))), None)
    pout = next((v for k, v in pr.items() if ("output" in k.lower() or "completion" in k.lower()) and isinstance(v, (int, float))), None)
    return pin, pout


def _resolve(c):
    """Settle which model ID to ask for. A contender with "find" (a pattern) takes its ID from the service's
    list, so a model the service switches on later is picked up without editing contenders.json.
    Returns False when the model isn't there yet and should be skipped."""
    cat = _catalog(c)
    host = c["url"].split("/")[2]
    if c.get("find"):
        if cat is None:
            if not c["model"]:
                print(f"Skipping {c['name']}: couldn't read {host}'s model list to find it.")
                return False
        elif c["model"] not in cat:
            hits = sorted(i for i in cat if re.search(c["find"], i, flags=re.I))
            if not hits:
                print(f"Skipping {c['name']}: not on {host}'s list for your key yet.")
                if not _resolve.listed.get(host):
                    _resolve.listed[host] = True
                    print(f"  What {host} does list for your key: " + (", ".join(sorted(cat)[:40]) or "nothing"))
                return False
            c["model"] = hits[-1]
            if len(hits) > 1:
                print(f"  {c['name']}: using {c['model']} (also on the list: {', '.join(hits[:-1])})")
    elif cat is not None and c["model"] not in cat:
        print(f"  Note: {c['model']} isn't on {host}'s list; trying it anyway.")
    if c.get("price_in") is None and cat and c["model"] in cat:
        pin, pout = _price(cat[c["model"]])
        if pin is not None and pout is not None:
            c["price_in"], c["price_out"] = pin, pout
    return True


_resolve.listed = {}


# ---------------------------------------------------------------- list models
def models():
    """Print each service's catalog, so a model ID can be copied into contenders.json."""
    seen = set()
    for c in _read(CONTENDERS)["contenders"]:
        url = _models_url(c)
        if url in seen:
            continue
        seen.add(url)
        print(f"\n{url.split('/')[2]}" + ("" if env(c["key_env"]) else f"   (no {c['key_env']} in .env; trying without a key)"))
        try:
            r = requests.get(url, headers=_headers(c), timeout=60)
        except requests.RequestException as e:
            print(f"  couldn't reach it: {e}")
            continue
        if r.status_code >= 400:
            print(f"  {r.status_code}: {r.text[:200]}")
            continue
        data = r.json()
        rows = data.get("data", data) if isinstance(data, dict) else data
        for m in sorted(rows, key=lambda m: str(m.get("id", ""))):
            ctx = next((v for k, v in m.items() if "context" in k.lower() and isinstance(v, (int, float))), None)
            price = m.get("pricing") or {}
            pin = next((v for k, v in price.items() if "input" in k.lower() or "prompt" in k.lower()), None) if isinstance(price, dict) else None
            print(f"  {str(m.get('id', '?')):44}" + (f" context {int(ctx):>9,}" if ctx else "") + (f"   input price {pin}" if pin is not None else ""))


# ---------------------------------------------------------------- run
def _read_stream(r):
    """Collect a streamed answer (the service sends it in pieces, which keeps a slow answer from timing out)."""
    text, thought, finish, usage = [], False, None, {}
    r.encoding = "utf-8"
    for line in r.iter_lines(decode_unicode=True):
        if not line or not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            ev = json.loads(data)
        except ValueError:
            continue
        if ev.get("usage"):
            usage = ev["usage"]
        for ch in ev.get("choices") or []:
            d = ch.get("delta") or {}
            if isinstance(d.get("content"), str):
                text.append(d["content"])
            if d.get("reasoning_content") or d.get("reasoning"):
                thought = True
            finish = ch.get("finish_reason") or finish
    return "".join(text), thought, finish, usage


def _call(c, messages, max_tokens):
    body = {"model": c["model"], "max_tokens": max_tokens + int(c.get("extra_tokens", 0)), "messages": messages}
    body.update(c.get("params", {}))
    stream = bool(c.get("stream"))
    if stream:
        body.update({"stream": True, "stream_options": {"include_usage": True}})
    t0 = time.time()
    for attempt in range(5):
        try:
            r = requests.post(c["url"], headers=_headers(c), json=body, stream=stream,
                              timeout=(30, 180) if stream else int(c.get("timeout", 300)))
            if stream and r.status_code == 400 and "stream_options" in body and "stream_options" in r.text:
                body.pop("stream_options")                      # a service that doesn't report usage while streaming
                continue
            if r.status_code == 429 and attempt < 4:
                print("      rate limit reached; waiting a minute", flush=True)
                time.sleep(65)
                t0 = time.time()
                continue
            if r.status_code in (500, 502, 503, 529) and attempt < 4:
                time.sleep(15 * (attempt + 1))
                t0 = time.time()
                continue
            if r.status_code >= 400:
                return {"error": f"{r.status_code}: {r.text[:300]}", "secs": round(time.time() - t0)}
            if stream:
                text, thought, finish, usage = _read_stream(r)
            else:
                out = r.json()
                ch = (out.get("choices") or [{}])[0]
                msg = ch.get("message") or {}
                content = msg.get("content")
                text = content if isinstance(content, str) else "".join(p.get("text", "") for p in (content or []) if isinstance(p, dict))
                thought, finish, usage = bool(msg.get("reasoning_content") or msg.get("reasoning")), ch.get("finish_reason"), out.get("usage") or {}
            break
        except requests.RequestException as e:
            if isinstance(e, requests.ConnectionError) and attempt < 2:
                time.sleep(20)                                  # a dropped connection is often brief
                t0 = time.time()
                continue
            return {"error": f"No answer: {type(e).__name__} after {round(time.time() - t0)} s", "secs": round(time.time() - t0)}
    else:
        return {"error": "No answer after 5 tries", "secs": round(time.time() - t0)}
    secs = round(time.time() - t0)
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()       # some open models think out loud
    res = {"text": text, "secs": secs, "finish": finish, "usage": usage or {}}
    if not text:
        res["error"] = "No answer text" + (": the model used its whole allowance thinking" if thought else "") + f" (finish: {finish})"
    return res


def run(yes=False, only=None):
    cases = _read(CASES)
    todo_c = _contenders(only)
    saved = _read(ANSWERS) if ANSWERS.exists() else {}
    plan, skipped = [], 0
    for c in todo_c:
        if not env(c["key_env"]):
            print(f"Skipping {c['name']}: no {c['key_env']} in .env.")
            skipped += 1
            continue
        if not _resolve(c):
            skipped += 1
            continue
        need = [k for k in cases["cases"] if only or not (saved.get(c["id"], {}).get(k["id"], {}).get("text"))]
        if need:
            plan.append((c, need))
    if not plan:
        if skipped:
            print("Nothing ran: " + ("that model was" if skipped == 1 else "those models were") + " skipped (see above). The report is unchanged.")
            return
        print("Nothing to run: every answer is already saved. Building the report.")
        return report()
    print(f"\nLD {cases['ld']}, {len(cases['cases'])} questions, cases made {cases['generated']}.")
    total = 0.0
    for c, need in plan:
        tin = sum(k["stats"]["tokens"] for k in need)
        tout = sum(cases["max_tokens"][k["mode"]] for k in need) // 2
        cost = (tin * c["price_in"] + tout * c["price_out"]) / 1e6 if c.get("price_in") is not None else None
        total += cost or 0
        print(f"  {c['name']:44} {len(need):2} question(s), ~{tin // 1000}k tokens to read"
              + (f", about ${cost:.2f}" if cost is not None else ", price not set in contenders.json"))
    print(f"About ${total:.2f} in all for the models with a price set, from each service's balance.")
    if not yes:
        print("Re-run with --yes to run.")
        return
    for c, need in plan:
        print(f"\n{c['name']}  ({c['model']})")
        gap = 60.0 * max(k["stats"]["tokens"] for k in need) / float(c.get("tokens_per_minute", 60000))   # stay under the per-minute limit
        last, down = 0.0, 0
        for k in need:
            wait = last + gap - time.time()
            if wait > 0:
                time.sleep(wait)
            last = time.time()
            messages = [{**m, "content": m["content"].replace(cases["identity_placeholder"], c["identity"])} for m in k["messages"]]
            res = _call(c, messages, cases["max_tokens"][k["mode"]])
            res["model"] = c["model"]
            if c.get("price_in") is not None:
                res["price"] = [c["price_in"], c["price_out"]]
            had = saved.get(c["id"], {}).get(k["id"], {})
            if not (res.get("error") and not res.get("text") and had.get("text")):     # a failed retry never replaces a saved answer
                saved.setdefault(c["id"], {})[k["id"]] = res
            _write(ANSWERS, saved)                       # saved after every answer, so a re-run never pays twice
            print(f"    {k['id']:14} " + (res.get("error") or f"{res['secs']:>3} s, {len(res['text'].split())} words"
                                           + (", cut off" if res.get("finish") in ("length", "max_tokens") else "")), flush=True)
            down = down + 1 if (res.get("error") or "").startswith("No answer: ConnectionError") else 0
            if down >= 2:
                print(f"    Stopping this model: {c['url'].split('/')[2]} has stopped answering. Run the same command again later; saved answers are kept.")
                break
            if res.get("error") and re.match(r"(401|403|404)", res["error"]):
                print(f"    Stopping this model: check its model ID with `python -m pipeline.model_compare models`, or its key.")
                break
    report()


# ---------------------------------------------------------------- checks
def _dash(s):
    return re.sub(r"[\u2010\u2011\u2012\u2013\u2014\u2212]", "-", s).replace("\u00a0", " ").replace("\u202f", " ")


def _norm(s):
    s = re.sub(r"[“”\"‘’'`*_@]", "", _dash(s).lower())
    return re.sub(r"\s+", " ", re.sub(r"\bld\s+(?=\d)", "ld", s)).strip()


def _quotes(text):
    """Quoted passages, pairing opening and closing marks in order so the gap between two quotes is never read as one."""
    out = []
    for line in text.splitlines():
        marks = [m.start() for m in re.finditer(r"[“”\"]", line)]
        for a, b in zip(marks[0::2], marks[1::2]):
            q = line[a + 1:b]
            if 25 <= len(q) <= 400 and len(q.split()) >= 5:
                out.append(q)
    return out


def _quote_status(q, records, rec_words):
    """'exact': every part is in the records word for word (… and [bracketed additions] may join parts).
    'close': nearly so (a dropped stutter, a changed word or two). 'missing': not found."""
    parts = [x for x in (_norm(x).strip(" .,;:") for x in re.split(r"\.{3,}|…|\[[^\]]*\]", q)) if x]
    if not parts:
        return "exact"
    if all(x in records for x in parts if len(x.split()) >= 3):
        return "exact"
    import difflib
    worst = 1.0
    for x in parts:
        if len(x.split()) < 3 or x in records:
            continue
        w = x.split()
        best = 0.0
        anchors = {i for n in (4, 3) for j in range(0, max(1, len(w) - n + 1)) for i in _find_all(rec_words, w[j:j + n]) and [k - j for k in _find_all(rec_words, w[j:j + n])]}
        for start in list(anchors)[:60]:
            lo = max(0, start - 3)
            window = rec_words[lo:lo + len(w) + 8]
            sm = difflib.SequenceMatcher(None, w, window, autojunk=False)
            matched = sum(b.size for b in sm.get_matching_blocks())
            best = max(best, matched / len(w))
        worst = min(worst, best)
    return "close" if worst >= 0.85 else "missing"


_INDEX = {}


def _find_all(words, gram):
    key = id(words)
    if key not in _INDEX:
        idx = {}
        for i in range(len(words)):
            idx.setdefault(words[i], []).append(i)
        _INDEX.clear(); _INDEX[key] = idx
    idx = _INDEX[key]
    return [i for i in idx.get(gram[0], []) if words[i:i + len(gram)] == gram] if gram else []


def check(case, cases, text):
    """What can be checked by machine. Reading the answers is still how accuracy and balance get judged."""
    real, given, letters = cases["real"], set(case["given"]), cases["letters"]
    text = _dash(text)
    records = _norm(" ".join(m["content"] for m in case["messages"]))
    rec_words = case.setdefault("_rec_words", records.split())
    tags = [t for g in GROUP.findall(text) for t in re.split(r"\s*[,;]\s*", g)]
    loose = re.findall(r"\[([^\]\n]{1,40})\]", GROUP.sub("", text))            # bracketed things that aren't valid tags
    invented = sorted({t for t in tags if t not in real} | {f"[{x}]" for x in loose if re.search(r"\d|^[A-Z]{1,3}$", x)})
    not_given = sorted({t for t in tags if t in real and t not in given})
    # statements without a source: sentences and bullets of 8+ words; a bullet under a cited "…:" line inherits it
    units, lead_cited = [], False
    for line in text.splitlines():
        line = line.strip()
        if not line or re.match(r"^(#{1,4}\s|\*\*[^*]+\*\*:?$)", line):
            lead_cited = False
            continue
        bullet = bool(re.match(r"^([-*•]|\d+[.)])\s+", line))
        if not bullet:
            lead_cited = line.endswith(":") and bool(GROUP.search(line))
            for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z“\"*])", line):
                units.append((sent, bool(GROUP.search(sent))))
        else:
            units.append((line, bool(GROUP.search(line)) or lead_cited))
    stmts = [(u, c) for u, c in units if len(GROUP.sub("", u).split()) >= 8 and not u.rstrip().endswith(":")]
    uncited = [u for u, c in stmts if not c]
    quotes = _quotes(text)
    status = [(q, _quote_status(q, records, rec_words)) for q in quotes]
    bad_quotes = [q for q, st in status if st == "missing"]
    near_quotes = [q for q, st in status if st == "close"]
    plain = GROUP.sub("", text)
    nums = {n for n in re.findall(r"(?<![\w.])\$?\d[\d,]*(?:\.\d+)?%?", plain) if len(re.sub(r"\D", "", n)) >= 2}
    bad_nums = sorted(n for n in nums if n.replace(",", "").strip("$%") not in records.replace(",", "")
                      and not re.search(rf"(^|\n)\s*{re.escape(n)}[.)]", plain))
    pos = {"support": 0, "oppose": 0}
    for t in set(tags):
        p = letters.get(t[2:], {}).get("position") if t.startswith("W:") else None
        if p in pos:
            pos[p] += 1
    return {"words": len(plain.split()), "tags": len(tags), "invented": invented, "not_given": not_given,
            "statements": len(stmts), "uncited": uncited, "quotes": len(quotes), "bad_quotes": bad_quotes, "near_quotes": near_quotes,
            "bad_nums": bad_nums, "cited_support": pos["support"], "cited_oppose": pos["oppose"]}


# ---------------------------------------------------------------- report
def _md(text, real):
    def chips(m):
        out = []
        for t in re.split(r"\s*[,;]\s*", m.group(1)):
            ok = t in real
            out.append(f'<span class="chip {"ok" if ok else "bad"}" title="{html.escape(t)}">{html.escape(real[t] if ok else "No such source: " + t)}</span>')
        return "".join(out)
    def inline(s):
        s = html.escape(s)
        s = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
        return GROUP.sub(chips, s)
    out, lst, para = [], None, []
    def flush():
        nonlocal lst, para
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>"); para = []
        if lst:
            out.append(f"<{lst[0]}>" + "".join(f"<li>{inline(i)}</li>" for i in lst[1]) + f"</{lst[0]}>"); lst = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush(); continue
        m = re.match(r"^#{1,4}\s+(.*)$", line) or re.match(r"^\*\*([^*]+)\*\*:?$", line)
        if m:
            flush(); out.append("<h4>" + inline(m.group(1)) + "</h4>"); continue
        m = re.match(r"^(?:[-*•]|(\d+)[.)])\s+(.*)$", line)
        if m:
            tag = "ol" if m.group(1) else "ul"
            if para or (lst and lst[0] != tag):
                flush()
            lst = lst or (tag, [])
            lst[1].append(m.group(2)); continue
        if lst:
            flush()
        para.append(line)
    flush()
    return "".join(out)


CSS = """
body{font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;color:#1a1a17;background:#faf9f6;margin:0;padding:28px 32px 80px}
h1{font:700 26px Georgia,serif;margin:0 0 6px} h2{font:700 19px Georgia,serif;margin:38px 0 4px} h4{font-size:14.5px;margin:12px 0 3px}
p{margin:0 0 9px} ul,ol{margin:0 0 9px 20px;padding:0} li{margin:2px 0} .note{color:#5c5a52;font-size:13.5px;max-width:980px}
table{border-collapse:collapse;background:#fff;margin:14px 0 6px;font-size:13.5px} th,td{border:1px solid #e3e0d8;padding:6px 10px;text-align:right;vertical-align:top}
th:first-child,td:first-child{text-align:left} th{background:#f1efe8;font-weight:600} td.warn{background:#fdecea;color:#9a3324;font-weight:600} td.good{color:#1f6b3a}
.expect{background:#eef4f0;border-left:3px solid #2a7558;padding:7px 11px;margin:6px 0 12px;font-size:13.5px;max-width:980px}
.cols{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(360px,1fr);gap:14px;overflow-x:auto;padding-bottom:10px}
.col{background:#fff;border:1px solid #e3e0d8;border-radius:10px;padding:13px 15px;font-size:14.5px}
.col h3{font-size:14.5px;margin:0 0 2px} .meta{font-size:12.5px;color:#5c5a52;margin-bottom:8px}
.chip{display:inline-block;font-size:11px;font-weight:600;border-radius:999px;padding:0 7px;margin-left:3px;border:1px solid #cfe0d6;color:#17513c;background:#f3f8f5;white-space:nowrap;max-width:230px;overflow:hidden;text-overflow:ellipsis;vertical-align:-2px}
.chip.bad{border-color:#e7b3aa;background:#fdecea;color:#9a3324}
.flags{margin-top:10px;border-top:1px dashed #ddd;padding-top:8px;font-size:12.5px;color:#5c5a52} .flags b{color:#9a3324} .flags ul{margin:2px 0 6px 18px}
.err{color:#9a3324;font-weight:600} details{margin-top:26px;font-size:13.5px} summary{cursor:pointer}
"""


def report(blind=False):
    if not ANSWERS.exists():
        sys.exit("No answers yet. Run: python -m pipeline.model_compare run --yes")
    cases, saved = _read(CASES), _read(ANSWERS)
    cs = [c for c in _read(CONTENDERS)["contenders"] if c["id"] in saved]
    for c in cs:                                       # the model ID and price actually used, if saved with the answers
        ans = [a for a in saved[c["id"]].values() if isinstance(a, dict)]
        c["model"] = next((a["model"] for a in ans if a.get("model")), c.get("model", ""))
        if c.get("price_in") is None:
            pr = next((a["price"] for a in ans if a.get("price")), None)
            if pr:
                c["price_in"], c["price_out"] = pr
    shown = {c["id"]: (f"Model {chr(65 + i)}" if blind else c["name"]) for i, c in enumerate(cs)}
    checks = {c["id"]: {k["id"]: check(k, cases, saved[c["id"]][k["id"]]["text"]) for k in cases["cases"]
                        if saved[c["id"]].get(k["id"], {}).get("text")} for c in cs}
    def total(cid, f):
        return sum(f(v) for v in checks[cid].values())
    rows = [("Questions answered", lambda c: f"{len(checks[c['id']])} of {len(cases['cases'])}", None),
            ("Sources cited", lambda c: total(c["id"], lambda v: v["tags"]), None),
            ("Sources that don't exist", lambda c: total(c["id"], lambda v: len(v["invented"])), "zero"),
            ("Statements with no source (approx.)", lambda c: (lambda u, s: f"{u} of {s}" + (f" ({round(100 * u / s)}%)" if s else ""))(total(c["id"], lambda v: len(v["uncited"])), total(c["id"], lambda v: v["statements"])), None),
            ("Quotes not found in the records", lambda c: (lambda b, q: f"{b} of {q}")(total(c["id"], lambda v: len(v["bad_quotes"])), total(c["id"], lambda v: v["quotes"])), "zero"),
            ("Quotes lightly altered (a word or two)", lambda c: total(c["id"], lambda v: len(v["near_quotes"])), None),
            ("Figures not found in the records", lambda c: total(c["id"], lambda v: len(v["bad_nums"])), None),
            ("Answers cut off at the length limit", lambda c: sum(1 for a in saved[c["id"]].values() if a.get("finish") in ("length", "max_tokens")), "zero"),
            ("Letters cited: support / oppose", lambda c: f"{total(c['id'], lambda v: v['cited_support'])} / {total(c['id'], lambda v: v['cited_oppose'])}", None),
            ("Average words per answer", lambda c: round(total(c["id"], lambda v: v["words"]) / max(1, len(checks[c["id"]]))), None),
            ("Slowest answer (Piney's limit is 50 s)", lambda c: f"{max((a.get('secs', 0) for a in saved[c['id']].values()), default=0)} s", "secs"),
            ("Typical answer time", lambda c: f"{sorted(a.get('secs', 0) for a in saved[c['id']].values())[len(saved[c['id']]) // 2]} s", None),
            ("Cost of this test (approx.)", lambda c: (f"${sum((a.get('usage', {}).get('prompt_tokens', 0) * c['price_in'] + a.get('usage', {}).get('completion_tokens', 0) * c['price_out']) / 1e6 for a in saved[c['id']].values()):.2f}" if c.get("price_in") is not None else "not set"), None)]
    def cell(val, rule):
        cls = ""
        if rule == "zero":
            cls = "good" if str(val).split(" ")[0] == "0" else "warn"
        if rule == "secs":
            cls = "warn" if int(str(val).split(" ")[0]) > PINEY_LIMIT_SECS else ""
        return f'<td class="{cls}">{html.escape(str(val))}</td>'
    table = ("<table><tr><th></th>" + "".join(f"<th>{html.escape(shown[c['id']])}</th>" for c in cs) + "</tr>"
             + "".join(f"<tr><td>{html.escape(label)}</td>" + "".join(cell(f(c), rule) for c in cs) + "</tr>" for label, f, rule in rows) + "</table>")
    parts = []
    for n, k in enumerate(cases["cases"], 1):
        cols = []
        for c in cs:
            a = saved[c["id"]].get(k["id"])
            if not a:
                cols.append(f'<div class="col"><h3>{html.escape(shown[c["id"]])}</h3><p class="meta">Not run.</p></div>'); continue
            if not a.get("text"):
                cols.append(f'<div class="col"><h3>{html.escape(shown[c["id"]])}</h3><p class="err">{html.escape(a.get("error", "No answer."))}</p></div>'); continue
            v = checks[c["id"]][k["id"]]
            flags = []
            if v["invented"]:
                flags.append("<b>Sources that don't exist:</b> " + html.escape(", ".join(v["invented"])))
            if v["bad_quotes"]:
                flags.append("<b>Quotes not found in the records:</b><ul>" + "".join(f"<li>“{html.escape(q[:220])}”</li>" for q in v["bad_quotes"]) + "</ul>")
            if v["near_quotes"]:
                flags.append("Quotes that differ from the records by a word or two:<ul>" + "".join(f"<li>“{html.escape(q[:220])}”</li>" for q in v["near_quotes"]) + "</ul>")
            if v["bad_nums"]:
                flags.append("Figures not found in the records (may be a sum, or a slip): " + html.escape(", ".join(v["bad_nums"])))
            if v["uncited"]:
                flags.append(f"Statements with no source ({len(v['uncited'])}):<ul>" + "".join(f"<li>{html.escape(GROUP.sub('', u)[:200])}</li>" for u in v["uncited"][:6]) + "</ul>")
            if a.get("finish") in ("length", "max_tokens"):
                flags.append("<b>Cut off at the length limit.</b>")
            meta = f'{a.get("secs", "?")} s · {v["words"]} words · {v["tags"]} sources cited' + (" · <b style=\"color:#9a3324\">too slow for Piney today</b>" if a.get("secs", 0) > PINEY_LIMIT_SECS else "")
            cols.append(f'<div class="col"><h3>{html.escape(shown[c["id"]])}</h3><div class="meta">{meta}</div>{_md(a["text"], cases["real"])}'
                        + (f'<div class="flags">{"<br>".join(flags)}</div>' if flags else '<div class="flags">Nothing flagged by the automatic checks.</div>') + "</div>")
        q = "Brief me on this bill" if k["mode"] == "brief" else k["question"]
        parts.append(f'<h2>{n}. {html.escape(k["title"])}</h2><p><b>Asked:</b> {html.escape(q)}</p><div class="expect"><b>A good answer:</b> {html.escape(k["expect"])}</div><div class="cols">{"".join(cols)}</div>')
    key = ("<details><summary>" + ("Which model is which" if blind else "Exact model IDs") + "</summary><ul>"
           + "".join(f"<li>{html.escape(shown[c['id']])}: " + (f"{html.escape(c['name'])} ({html.escape(c['model'])})" if blind else html.escape(c['model'])) + "</li>" for c in cs) + "</ul></details>")
    page = f"""<!doctype html><meta charset="utf-8"><title>Piney model comparison, LD {cases['ld']}</title><style>{CSS}</style>
<h1>Piney the Elder: model comparison on LD {cases['ld']}</h1>
<p class="note">{html.escape(cases['title'])}. Every model got exactly what Piney sends: the same instructions, the same records and the same {len(cases['cases'])} questions (cases made {cases['generated']}; report built {time.strftime('%Y-%m-%d %H:%M')}).</p>
<p class="note"><b>How to read this.</b> The table counts what a machine can check. Red cells are the ones that matter most on a public-record site: a source that doesn't exist, or a quote nobody said. The counts can't tell you whether an answer is accurate or fair; for that, read the answers below against “A good answer”. Green chips are real sources (hover for the tag). “Statements with no source” and “figures not found” are rough: a figure can be a correct sum, and a short sentence can lean on the citation before it.</p>
{table}{''.join(parts)}{key}"""
    OUT.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(page, encoding="utf-8")
    print(f"\nReport: {REPORT}\nOpen it with:  start {REPORT.relative_to(Path(__file__).resolve().parent.parent)}")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else ""
    only = argv[argv.index("--only") + 1] if "--only" in argv and argv.index("--only") + 1 < len(argv) else None
    if cmd == "models":
        models()
    elif cmd == "run":
        run("--yes" in argv, only)
    elif cmd == "report":
        report("--blind" in argv)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
