"""
Hearing and work-session transcripts: PILOT. See TRANSCRIPTS-PILOT.md.

    python -m pipeline.transcripts find 676              which recordings cover LD 676 (free)
    python -m pipeline.transcripts audio 676             pull their audio with ffmpeg (free; ~85 MB per 6 hours)
    python -m pipeline.transcripts transcribe 676 --yes  AssemblyAI, about $0.28 per hour of audio
    python -m pipeline.transcripts locate 676 --yes      Claude finds where LD 676 is taken up in each recording
    python -m pipeline.transcripts name 676 --yes        Claude names who is speaking in those stretches
    python -m pipeline.transcripts review 676            a sheet for checking the names against the video
    python -m pipeline.transcripts score 676             accuracy, once the sheet is filled in
    python -m pipeline.transcripts publish 676           write site/data/transcripts/LD676.json for the bill page
    python -m pipeline.transcripts insights 676 --yes    AI summary, arguments also made aloud, key moments; then publishes
    python -m pipeline.transcripts all 676 --yes         find through review, in order

Paid steps print an estimate and stop unless --yes is given. Every step skips
work it has already saved, so re-running resumes and never pays twice.

Everything is written under pipeline/raw/transcripts/ (gitignored). Nothing is
published to site/ by this pilot.

How a bill is matched to video
------------------------------
The calendar's JSON service (EVENTS_BY_ROOM) lists each meeting in a
room with its type and the LDs on its posted agenda. Dates come from the bill's
own record: its public hearing plus every committee action (work sessions,
votes). A tabled bill can be taken up at a work session whose posted agenda does
not list it (LD 676 was voted on April 17, 2025 at a session whose agenda lists
eleven other LDs), so on those dates every work session in the room counts.

The archive player (HARMONY_EVENT) files one recording per room per
sitting under the id of the first event of that sitting; later events' ids
redirect to "NoEvent". So each event in the room that day is tried in time
order until the recordings found cover the meetings we need.
"""
import hashlib
import csv, json, random, re, shutil, subprocess, sys, time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin
import requests
from . import config, fetch
from .synthesis import env  # reads .env the same way the synthesis step does

# --- Committee meeting video (observed 2026-12-11).
#     The calendar's JSON service lists every meeting in a room: type (PH public
#     hearing, WS work session, ...), the LDs on its posted agenda, and EventId.
EVENTS_BY_ROOM = config.BASE + "/backend/breeze/data/getEventsByRoom?room={room}&startDate={start}&endDate={end}"
#     The archive player is Sliq Harmony. Its page embeds the recording's HLS
#     address ("availableStreams") and actual start/end times. A recording is
#     keyed to the FIRST event held in that room in that sitting: asking for a
#     later event's id redirects to a "NoEvent" page. mediaStartTime (local clock
#     time, YYYYMMDDHHMMSS) opens the player at that moment, so it deep-links.
HARMONY_EVENT = ("https://sg001-harmony.sliq.net/00281/Harmony/en/PowerBrowser/PowerBrowserV3"
                 "?viewMode=3&fk={fk}&mediaStartTime={t}")
#     Committee rooms with cameras (room numbers as the calendar uses them).
VIDEO_ROOMS = [126, 127, 202, 206, 208, 209, 211, 214, 216, 220, 228, 334, 436, 437, 438]

ASSEMBLY = "https://api.assemblyai.com/v2"
SPEECH_MODEL = "assemblyai-stt-3-7"   # AssemblyAI's pre-recorded model as of Nov 2026
# Speech-to-text $0.21/hr + speaker labels $0.02/hr + key terms $0.05/hr, from
# AssemblyAI's pricing page as of Nov 2026. Re-check before a large run.
ASSEMBLY_PRICE_PER_HOUR = 0.28
MAX_KEYTERMS = 200          # names passed to AssemblyAI to help it spell them (it accepts up to 1,000, 6 words each)
SPEAKERS_MIN, SPEAKERS_MAX = 10, 60   # speaker-label range per recording; splitting one person in two
                                      # does less harm here than lumping several together
# Claude steps: with no ANTHROPIC_API_KEY in .env, Claude is reached through AssemblyAI's LLM
# Gateway with the AssemblyAI key, billed to the AssemblyAI balance.
GATEWAY = "https://llm-gateway.assemblyai.com/v1/chat/completions"
# The gateway allows Opus 5.5 90K tokens a minute but its Sonnet models only 20K, less than one
# hearing transcript (AssemblyAI dashboard, Rate Limits, Dec 11, 2026). Input plus max_tokens counts.
GATEWAY_MODEL = "claude-opus-5-5"
GATEWAY_TPM = {"claude-opus-5-5": 90_000, "claude-haiku-5-5": 40_500}   # any other Claude model: 20_000
CLAUDE_API = "https://api.anthropic.com"
MODEL = "claude-sonnet-5-5"
MODEL_LABEL = "Claude Sonnet 5.5"
# (input, output) dollars per million tokens: Claude API standard prices Nov 2026; gateway prices
# from AssemblyAI's model list, Dec 11, 2026. Re-check before a large run.
PRICES = {MODEL: (3.00, 15.00), "claude-opus-5-5": (4.00, 20.00), "claude-sonnet-4-6": (3.00, 15.00),
          "claude-haiku-5-5": (0.10, 0.50)}
TURNS_PER_CALL = 100        # naming is done in chunks of at most this many speaker turns
LEAD_IN_MS = 60_000         # include a minute before each stretch, where the chair usually introduces it
REVIEW_SAMPLE = 60          # turns marked for checking first
T_DIR = config.RAW / "transcripts"
AUDIO_DIR = T_DIR / "audio"
ASM_DIR = T_DIR / "assembly"


# ---------------------------------------------------------------- small helpers
def _ld_dir(ld) -> Path:
    d = T_DIR / f"LD{int(ld)}"
    d.mkdir(parents=True, exist_ok=True)
    return d

def _read(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))

def _write(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")

def _bill(ld) -> dict:
    p = config.OUT / "bills" / f"LD{int(ld)}.json"
    if not p.exists():
        sys.exit(f"{p} not found. Run the main pipeline first (python run.py).")
    return _read(p)

def _dt(s: str) -> datetime:
    """Calendar and player times are local clock times without a zone."""
    return datetime.fromisoformat(s.replace("Z", "")[:19])

def _clock(d: datetime) -> str:
    return d.strftime("%Y%m%d%H%M%S")

def hms(ms: int) -> str:
    s = int(ms // 1000)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"

def parse_hms(t: str) -> int:
    parts = [int(x) for x in str(t).strip().split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, s = parts[-3:]
    return ((h * 60 + m) * 60 + s) * 1000

def _people() -> dict:
    """Legislator id -> display name."""
    return {l["id"]: l["name"] for l in _read(config.OUT / "legislators.json")}

def _committee(code: str) -> dict | None:
    return next((c for c in _read(config.OUT / "committees.json") if c["code"] == code), None)


# ---------------------------------------------------------------- 1. find
def day_events(room: int, day: str) -> list[dict]:
    """Every meeting held in a room on one day, one entry per EventId, in time order."""
    d = datetime.fromisoformat(day)
    url = EVENTS_BY_ROOM.format(room=room,
                                       start=(d - timedelta(days=1)).strftime("%Y-%m-%dT12:00:00.000Z"),
                                       end=(d + timedelta(days=1)).strftime("%Y-%m-%dT12:00:00.000Z"))
    rows = fetch.get_json(url)
    events = {}
    for r in rows:
        if not str(r.get("FromDateTime", "")).startswith(day):
            continue
        if r.get("Cancelled") or r.get("Postponed") or not r.get("VideoEvent"):
            continue
        e = events.setdefault(r["EventId"], {"event_id": r["EventId"], "type": r.get("EventType"),
                                             "from": r["FromDateTime"][:19], "to": r["ToDateTime"][:19],
                                             "host": r.get("Host"), "lds": []})
        if r.get("LDNumber"):
            e["lds"].append(int(r["LDNumber"]))
    return sorted(events.values(), key=lambda e: e["from"])

def parse_player(html: str) -> dict | None:
    """The player page embeds the recording's HLS address and actual times. None for a NoEvent page."""
    m = re.search(r"availableStreams\s*:\s*(\[.*?\])\s*,\s*\n", html, re.S)
    if not m:
        return None
    try:
        streams = json.loads(m.group(1))
    except json.JSONDecodeError:
        return None
    usable = [s for s in streams if s.get("Url") and s.get("Enabled", True)]
    if not usable:
        return None
    s = next((x for x in usable if not x.get("AudioOnly")), usable[0])
    start = re.search(r"meetingActualStart\s*:\s*'([^']+)'", html)
    end = re.search(r"meetingActualEnd\s*:\s*'([^']+)'", html)
    rid = re.search(r"_(\d+)_\d+\.mp4", s["Url"])
    return {"hls": s["Url"], "duration_s": s.get("Duration"),
            "actual_start": start.group(1)[:19] if start else None,
            "actual_end": end.group(1)[:19] if end else None,
            "rec_id": rid.group(1) if rid else None}

def player(event: dict) -> dict | None:
    url = HARMONY_EVENT.format(fk=event["event_id"], t=_clock(_dt(event["from"])))
    rec = parse_player(fetch.get(url))
    if rec:
        rec["fk"] = event["event_id"]
        rec["rec_id"] = rec["rec_id"] or str(event["event_id"])
    return rec

def _covers(rec: dict, ev: dict) -> bool:
    if not rec.get("actual_start"):
        return False
    a = _dt(rec["actual_start"]) - timedelta(minutes=30)
    b = _dt(rec["actual_end"]) if rec.get("actual_end") else a + timedelta(seconds=rec.get("duration_s") or 0)
    return a <= _dt(ev["from"]) <= b

def meeting_dates(bill: dict) -> dict:
    """date -> set of kinds ('hearing', 'committee action') from the bill's own record."""
    out = {}
    h = bill.get("hearing") or {}
    if h.get("date"):
        out.setdefault(h["date"], set()).add("hearing")
    for a in bill.get("committee_actions") or []:
        if a.get("date") and re.search(r"work session|voted|tabled", a.get("action") or "", re.I):
            out.setdefault(a["date"], set()).add("committee action")
    return out

def find(ld) -> list[dict]:
    ld = int(ld)
    bill = _bill(ld)
    loc = (bill.get("hearing") or {}).get("location") or ""
    m = re.search(r"Room\s+(\d+)", loc)
    rooms = [int(m.group(1))] if m else VIDEO_ROOMS
    if not m:
        print(f"No room in the bill's hearing record ({loc!r}); searching every committee room.")
    recordings = {}
    missing = []
    for day, kinds in sorted(meeting_dates(bill).items()):
        for room in rooms:
            evs = day_events(room, day)
            if not evs:
                continue
            targets = [dict(e, listed=True) for e in evs if ld in e["lds"]]
            if not targets and "committee action" in kinds:
                # tabled bills are often taken up at a work session whose posted agenda doesn't list them
                targets = [dict(e, listed=False) for e in evs if e["type"] == "WS"]
            if not targets:
                continue
            found = []
            for e in evs:                                    # earliest first; most days need one request
                if all(any(_covers(r, t) for r in found) for t in targets):
                    break
                r = player(e)
                if r and r["hls"] not in [x["hls"] for x in found]:
                    found.append(r)
            for t in targets:
                r = next((r for r in found if _covers(r, t)), None)
                if not r:
                    missing.append(f"{day} room {room} event {t['event_id']} ({t['type']})")
                    continue
                rec = recordings.setdefault(r["rec_id"], dict(r, date=day, room=room, covers=[]))
                rec["covers"].append({"event_id": t["event_id"], "type": t["type"], "scheduled": t["from"],
                                      "listed": t["listed"], "lds": t["lds"]})
    recs = sorted(recordings.values(), key=lambda r: (r["date"], r["actual_start"] or ""))
    _write(_ld_dir(ld) / "recordings.json", recs)
    hours = sum((r.get("duration_s") or 0) for r in recs) / 3600
    for r in recs:
        what = "; ".join(f"{c['type']} {c['scheduled'][11:16]}" + ("" if c["listed"] else " (LD not on posted agenda)")
                         for c in r["covers"])
        print(f"{r['date']}  room {r['room']}  {(r.get('duration_s') or 0) / 3600:.1f} h  recording {r['rec_id']}  covers: {what}")
    for m_ in missing:
        print(f"  no recording found for {m_}")
    print(f"{len(recs)} recording(s), {hours:.1f} hours of audio. "
          f"Transcription would cost about ${hours * ASSEMBLY_PRICE_PER_HOUR:.2f} at ${ASSEMBLY_PRICE_PER_HOUR}/hour.")
    return recs

def _recordings(ld) -> list[dict]:
    p = _ld_dir(ld) / "recordings.json"
    return _read(p) if p.exists() else find(ld)


# ---------------------------------------------------------------- 2. audio
SEGMENT_WORKERS = 4   # video pieces fetched at once; a player fetches them one after another

def _segments(session, hls: str) -> tuple[list[str], str | None]:
    """The recording's piece addresses, in order, from its HLS playlist (and an init piece, if any)."""
    text = session.get(hls, timeout=60).text
    if "#EXT-X-STREAM-INF" in text:                     # a master playlist: take its first variant
        variant = next(l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#"))
        hls = urljoin(hls, variant)
        text = session.get(hls, timeout=60).text
    if re.search(r"#EXT-X-KEY:.*METHOD=(?!NONE)", text):
        sys.exit("This recording's video is encrypted; the pilot can't read it.")
    init = re.search(r'#EXT-X-MAP:.*URI="([^"]+)"', text)
    segs = [urljoin(hls, l.strip()) for l in text.splitlines() if l.strip() and not l.startswith("#")]
    return segs, (urljoin(hls, init.group(1)) if init else None)

def _fetch_piece(session, url: str) -> bytes:
    for attempt in range(5):
        try:
            r = session.get(url, timeout=60)
            r.raise_for_status()
            return r.content
        except requests.RequestException as e:
            if attempt == 4:
                raise
            time.sleep(5 * (attempt + 1))

def audio(ld):
    """Python downloads the video pieces (it checks the host's certificate with certifi, which ffmpeg
    builds for Windows often can't) and pipes them into ffmpeg, which keeps only the sound."""
    ff = shutil.which("ffmpeg")
    if not ff:
        sys.exit("ffmpeg not found. On Windows: winget install Gyan.FFmpeg  (then open a new terminal).")
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    s.headers["User-Agent"] = config.USER_AGENT
    for r in _recordings(ld):
        out = AUDIO_DIR / f"{r['rec_id']}.mp3"
        if out.exists() and out.stat().st_size > 0:
            print(f"have {out.name}")
            continue
        tmp = out.with_suffix(".part.mp3")
        segs, init = _segments(s, r["hls"])
        print(f"pulling audio for {r['date']} ({(r.get('duration_s') or 0) / 3600:.1f} h, {len(segs)} pieces) ...", flush=True)
        # Mono 16 kHz at 32 kbps is plenty for speech and keeps a 6-hour meeting near 85 MB.
        cmd = [ff, "-hide_banner", "-loglevel", "error", "-y", "-i", "pipe:0",
               "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "32k", str(tmp)]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        try:
            if init:
                proc.stdin.write(_fetch_piece(s, init))
            with ThreadPoolExecutor(SEGMENT_WORKERS) as pool:
                ahead = deque()                         # a few pieces in flight, written in order
                todo = iter(segs)
                for u in todo:
                    ahead.append(pool.submit(_fetch_piece, s, u))
                    if len(ahead) >= SEGMENT_WORKERS * 2:
                        break
                i = 0
                while ahead:
                    proc.stdin.write(ahead.popleft().result())
                    nxt = next(todo, None)
                    if nxt:
                        ahead.append(pool.submit(_fetch_piece, s, nxt))
                    i += 1
                    if i % 200 == 0 or i == len(segs):
                        print(f"  {i}/{len(segs)} pieces", flush=True)
            proc.stdin.close()
        except (BrokenPipeError, OSError, requests.RequestException) as e:
            proc.kill()
            sys.exit(f"audio pull stopped for {r['date']}: {e}. Re-run to try again.")
        if proc.wait() != 0 or not tmp.exists():
            sys.exit(f"ffmpeg could not convert {r['date']}'s video. Re-run to try again.")
        tmp.replace(out)
        print(f"  saved {out.name} ({out.stat().st_size / 1e6:.0f} MB)")


# ---------------------------------------------------------------- 3. transcribe
def _keyterms(ld, rec) -> list[str]:
    """Names AssemblyAI should expect: the committee, the sponsors, and everyone who filed written testimony."""
    people = _people()
    bill = _bill(ld)
    names = []
    com = _committee(bill.get("committee_code") or "")
    if com:
        names += [people.get(m["id"]) for m in com.get("members", [])]
    names += [people.get(i) for i in [bill.get("sponsor_id")] + (bill.get("cosponsor_ids") or [])]
    lds = {ld} | {x for c in rec.get("covers", []) for x in c.get("lds", [])}
    for other in sorted(lds):
        p = config.OUT / "bills" / f"LD{other}.json"
        if p.exists():
            names += [t.get("name") for t in _read(p).get("testimony", [])]
    out, seen = [], set()
    for n in names:
        n = re.sub(r"\s+", " ", (n or "")).strip()
        if n and len(n.split()) <= 6 and n.lower() not in seen:
            seen.add(n.lower()); out.append(n)
    return out[:MAX_KEYTERMS]

def _asm_headers():
    key = env("ASSEMBLYAI_API_KEY")
    if not key:
        sys.exit("Put ASSEMBLYAI_API_KEY=... in .env (an AssemblyAI API key).")
    return {"authorization": key}

def _submit(rec, ld) -> str:
    mp3 = AUDIO_DIR / f"{rec['rec_id']}.mp3"
    if not mp3.exists():
        sys.exit(f"{mp3.name} missing; run: python -m pipeline.transcripts audio {ld}")
    h = _asm_headers()
    print(f"uploading {mp3.name} ({mp3.stat().st_size / 1e6:.0f} MB) ...", flush=True)
    with mp3.open("rb") as f:
        up = requests.post(f"{ASSEMBLY}/upload", headers=h, data=f, timeout=1800)
    up.raise_for_status()
    # Name the model explicitly: an account whose default is Universal-2 (MAPLE's is) stays on it
    # unless asked (AssemblyAI model docs, Dec 2026). `speech_models` is a list; the singular is deprecated.
    models = [m.strip() for m in (env("ASSEMBLYAI_SPEECH_MODEL") or SPEECH_MODEL).split(",") if m.strip()]
    body = {"audio_url": up.json()["upload_url"], "speech_models": models, "speaker_labels": True,
            # A committee meeting has at least the members who speak, often dozens more. These are
            # hard bounds in AssemblyAI; without them the LD 676 hearing came back as 2 speakers.
            "speaker_options": {"min_speakers_expected": SPEAKERS_MIN, "max_speakers_expected": SPEAKERS_MAX},
            "keyterms_prompt": _keyterms(ld, rec),
            # readable text: no "um"/"uh" (on by default for this model), punctuation and casing kept
            "disfluencies": False, "format_text": True}
    r = requests.post(f"{ASSEMBLY}/transcript", headers=h, json=body, timeout=120)
    if r.status_code == 400 and "keyterm" in r.text.lower():
        print(f"  AssemblyAI refused the key terms ({r.text[:200]}); submitting without them.")
        body.pop("keyterms_prompt")
        r = requests.post(f"{ASSEMBLY}/transcript", headers=h, json=body, timeout=120)
    if r.status_code >= 400:
        sys.exit(f"AssemblyAI error {r.status_code}: {r.text[:500]}")
    return r.json()["id"]

def transcribe(ld, yes=False):
    ASM_DIR.mkdir(parents=True, exist_ok=True)
    recs = _recordings(ld)
    todo = [r for r in recs if not (ASM_DIR / f"{r['rec_id']}.json").exists()]
    hours = sum((r.get("duration_s") or 0) for r in todo) / 3600
    if not todo:
        print("All recordings are already transcribed.")
        return
    pending = [r for r in todo if (ASM_DIR / f"{r['rec_id']}.pending").exists()]
    new = [r for r in todo if r not in pending]
    new_hours = sum((r.get("duration_s") or 0) for r in new) / 3600
    print(f"{len(todo)} recording(s) to transcribe ({hours:.1f} h; {len(pending)} already submitted). "
          f"New submissions cost about ${new_hours * ASSEMBLY_PRICE_PER_HOUR:.2f}.")
    if new and not yes:
        print("Re-run with --yes to submit.")
        return
    h = _asm_headers()
    for r in new:
        tid = _submit(r, ld)
        (ASM_DIR / f"{r['rec_id']}.pending").write_text(tid, encoding="utf-8")
        print(f"  submitted {r['date']} as {tid}")
    for r in todo:
        pend = ASM_DIR / f"{r['rec_id']}.pending"
        tid = pend.read_text(encoding="utf-8").strip()
        while True:
            g = requests.get(f"{ASSEMBLY}/transcript/{tid}", headers=h, timeout=120)
            g.raise_for_status()
            t = g.json()
            if t["status"] == "completed":
                _write(ASM_DIR / f"{r['rec_id']}.json", t)
                pend.unlink()
                print(f"  {r['date']}: {len(t.get('utterances') or [])} utterances")
                break
            if t["status"] == "error":
                sys.exit(f"AssemblyAI could not transcribe {r['date']}: {t.get('error')}")
            print(f"  {r['date']}: {t['status']} ...", flush=True)
            time.sleep(20)

SPLIT_OVER_MS = 45_000      # utterances longer than this are split at pauses ...
PAUSE_MS = 1_000            # ... of at least this long, into pieces of at least MIN_PIECE_MS
MIN_PIECE_MS = 8_000

def _split(u: dict) -> list[dict]:
    """Speaker separation can lump several people into one long utterance (the LD 676 hearing came
    back with 2 speaker letters for 6 hours). A change of speaker at a hearing almost always comes
    with a pause, so long utterances are cut at pauses, giving the naming step a chance to see
    "Thank you. ... My name is ..." as separate turns."""
    words = u.get("words") or []
    if u["end"] - u["start"] <= SPLIT_OVER_MS or not words:
        return [u]
    pieces, cur = [], [words[0]]
    for prev, w in zip(words, words[1:]):
        if w["start"] - prev["end"] >= PAUSE_MS and cur[-1]["end"] - cur[0]["start"] >= MIN_PIECE_MS:
            pieces.append(cur); cur = []
        cur.append(w)
    pieces.append(cur)
    return [dict(u, start=p[0]["start"], end=p[-1]["end"], text=" ".join(w["text"] for w in p)) for p in pieces]

def utterances(rec) -> list[dict]:
    p = ASM_DIR / f"{rec['rec_id']}.json"
    if not p.exists():
        return []
    out = []
    for u in _read(p).get("utterances") or []:
        for piece in _split(u):
            out.append({"i": len(out), "speaker": piece.get("speaker"), "start": piece["start"],
                        "end": piece["end"], "text": piece.get("text", "")})
    return out


# ---------------------------------------------------------------- Claude
def _route() -> str:
    if env("ANTHROPIC_API_KEY"):
        return "anthropic"
    if env("ASSEMBLYAI_API_KEY"):
        return "gateway"
    sys.exit("Put ANTHROPIC_API_KEY=... (Claude Console) or ASSEMBLYAI_API_KEY=... in .env.")

def _active_model() -> str:
    return MODEL if _route() == "anthropic" else (env("LLM_GATEWAY_MODEL") or GATEWAY_MODEL)

def _prices() -> tuple[float, float]:
    return PRICES.get(_active_model(), (5.00, 25.00))   # an unlisted model: assume Opus-level prices

def _tpm() -> int:
    """Tokens a minute the route allows (input plus max_tokens, both counted when the request starts)."""
    if _route() == "anthropic":
        return 10**9
    return int(env("LLM_GATEWAY_TPM") or GATEWAY_TPM.get(_active_model(), 20_000))

def _request_budget() -> int:
    """The largest single request this step will send, with room under the per-minute limit."""
    return min(150_000, int(_tpm() * 0.8))

def _tok(text: str) -> int:
    return int(len(text) / 3.5) + 1      # a cautious estimate; English runs about 4 characters a token

_window = deque()                        # (time, tokens) of requests sent in the last minute

def _wait_for_budget(need: int):
    limit = _tpm()
    if limit >= 10**9:
        return
    while True:
        now = time.time()
        while _window and now - _window[0][0] > 61:
            _window.popleft()
        if not _window or sum(n for _, n in _window) + need <= limit * 0.9:
            _window.append((now, need))
            return
        wait = max(1, 61 - (now - _window[0][0]))
        if wait > 5:
            print(f"    pacing for the gateway's {limit:,} tokens-a-minute limit: waiting {wait:.0f}s", flush=True)
        time.sleep(wait)

def _post(url, headers, body):
    for attempt in range(6):
        r = requests.post(url, headers=headers, json=body, timeout=900)
        if r.status_code == 429 and attempt < 5:
            print("    rate limit reached; waiting a minute", flush=True)
            time.sleep(65); continue
        if r.status_code in (500, 502, 503, 529) and attempt < 5:
            time.sleep(20 * (attempt + 1)); continue
        if r.status_code >= 400:
            sys.exit(f"Claude call failed ({url.split('/')[2]}) {r.status_code}: {r.text[:500]}")
        return r.json()

def _model_label() -> str:
    return (f"{MODEL_LABEL} (Claude API)" if _route() == "anthropic"
            else f"{_active_model()} via AssemblyAI's LLM Gateway")

def _claude(system: str, user: str, max_tokens: int) -> tuple[dict, dict]:
    if _route() == "anthropic":
        out = _post(CLAUDE_API + "/v1/messages",
                    {"x-api-key": env("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
                    {"model": MODEL, "max_tokens": max_tokens, "system": system,
                     "messages": [{"role": "user", "content": user}]})
        text = "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
        usage = out.get("usage", {})
    else:
        # OpenAI-style chat completions; same AssemblyAI key as transcription
        need = _tok(system) + _tok(user) + max_tokens
        _wait_for_budget(need)
        out = _post(GATEWAY, {"authorization": env("ASSEMBLYAI_API_KEY"), "content-type": "application/json"},
                    {"model": _active_model(), "max_tokens": max_tokens,
                     "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        _window.append((time.time(), need))   # the gateway holds a request's tokens while it runs, so count from its end too
        msg = (out.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        text = msg if isinstance(msg, str) else "".join(p.get("text", "") for p in msg if isinstance(p, dict))
        u = out.get("usage", {})
        usage = {"input_tokens": u.get("prompt_tokens", 0), "output_tokens": u.get("completion_tokens", 0)}
    text = re.sub(r"^```(?:json)?\s*|\s*```\s*$", "", text.strip())
    m = re.search(r"\{.*\}", text, re.S)      # tolerate a sentence before or after the JSON
    return json.loads(m.group(0) if m else text), usage

def _cost(usage_list) -> float:
    pin, pout = _prices()
    i = sum(u.get("input_tokens", 0) for u in usage_list)
    o = sum(u.get("output_tokens", 0) for u in usage_list)
    return i / 1e6 * pin + o / 1e6 * pout

def _lines(utts) -> str:
    return "\n".join(f"[{hms(u['start'])}] {u['speaker']}: {u['text']}" for u in utts)


# ---------------------------------------------------------------- 4. locate
LOCATE_SYSTEM = """You read machine transcripts of committee meetings of the Maine Legislature. Speaker letters (A, B, ...) come from automatic voice separation and are not reliable identities. Times are offsets from the start of the recording.

Find every stretch where the committee takes up the bill you are asked about: its public hearing, or its discussion and votes in a work session. A stretch starts where the chair opens it (for example "we'll now open the public hearing on LD ...", "next up is LD ...", "let's go to LD ...") and ends where the committee moves to something else. If several bills are heard or discussed together, return the whole joint stretch and list the other LD numbers.

Output only JSON: {"segments": [{"start": "H:MM:SS", "end": "H:MM:SS", "kind": "public hearing" | "work session" | "other", "joint_with": [LD numbers], "opening_quote": "at most 15 words from the transcript where the stretch opens"}]}. Return {"segments": []} if the bill is not taken up. If you are given one part of a longer transcript and a stretch about the bill is already under way when the part begins, or still going when it ends, include it, using the part's first or last time."""

LOCATE_OUT = 4000           # max_tokens for one locate request

def _windows(lines: list[str], budget: int, overlap: int = 40) -> list[list[str]]:
    """Transcript lines in windows that each fit the request budget, overlapping a little."""
    out, cur, size = [], [], 0
    for ln in lines:
        t = _tok(ln) + 1
        if cur and size + t > budget:
            out.append(cur)
            cur = cur[-overlap:]
            size = sum(_tok(x) + 1 for x in cur)
        cur.append(ln); size += t
    if cur:
        out.append(cur)
    return out

def _ld_numbers(v) -> list[int]:
    """[956], ["956"], "LD 956 and LD 1194" -> sorted LD numbers as integers."""
    items = v if isinstance(v, list) else [v]
    return sorted({int(n) for x in items if x is not None for n in re.findall(r"\d+", str(x))})

def _norm_segment(s: dict) -> dict | None:
    """Claude's answer for one stretch, in consistent types; None if its times are unreadable."""
    try:
        start_ms, end_ms = parse_hms(s["start"]), parse_hms(s["end"])
    except (KeyError, ValueError, TypeError):
        return None
    if end_ms < start_ms:
        start_ms, end_ms = end_ms, start_ms
    kind = str(s.get("kind") or "other").strip().lower()
    return {"start": hms(start_ms), "end": hms(end_ms), "start_ms": start_ms, "end_ms": end_ms,
            "kind": kind if kind in ("public hearing", "work session") else "other",
            "joint_with": _ld_numbers(s.get("joint_with")),
            "opening_quote": str(s.get("opening_quote") or "")}

def _merge(segs: list[dict]) -> list[dict]:
    """Join pieces of one stretch reported from overlapping windows."""
    out = []
    for s in sorted(segs, key=lambda x: x["start_ms"]):
        if out and s["kind"] == out[-1]["kind"] and s["start_ms"] <= out[-1]["end_ms"] + 120_000:
            o = out[-1]
            if s["end_ms"] > o["end_ms"]:
                o["end_ms"], o["end"] = s["end_ms"], hms(s["end_ms"])
            o["joint_with"] = sorted(set(o.get("joint_with") or []) | set(s.get("joint_with") or []))
        else:
            out.append(dict(s))
    return out

def locate(ld, yes=False):
    ld = int(ld)
    bill = _bill(ld)
    recs = _recordings(ld)
    seg_p = _ld_dir(ld) / "segments.json"
    have = _read(seg_p) if seg_p.exists() else {}
    parts_p = _ld_dir(ld) / "locate_parts.json"     # each part's answer, kept so a re-run never pays twice
    parts = _read(parts_p) if parts_p.exists() else {}
    todo = [r for r in recs if r["rec_id"] not in have and utterances(r)]
    if not todo:
        print("Nothing to locate (done already, or transcripts missing).")
        return have
    pin, pout = _prices()
    chars = sum(len(_lines(utterances(r))) for r in todo)
    est = chars / 3.5 / 1e6 * pin + len(todo) * 1500 / 1e6 * pout
    print(f"{len(todo)} transcript(s), ~{chars / 3.5 / 1000:.0f}k tokens to read; about ${est:.2f} with {_model_label()}.")
    if not yes:
        print("Re-run with --yes to run.")
        return have
    usage = []
    for r in todo:
        utts = utterances(r)
        agenda = "; ".join(f"{c['type']} at {c['scheduled'][11:16]}" + (f", posted agenda: LDs {', '.join(map(str, c['lds']))}" if c["lds"] else "")
                           for c in r["covers"])
        head = (f"Bill: LD {ld}, \"{bill.get('title')}\". Committee: {bill.get('committee_name')}.\n"
                f"Meeting: {r['date']}, recording starts at {(r.get('actual_start') or '')[11:16]}. Scheduled: {agenda}.")
        budget = _request_budget() - _tok(LOCATE_SYSTEM) - _tok(head) - LOCATE_OUT - 300
        wins = _windows(_lines(utts).split("\n"), budget)
        found = []
        for k, w in enumerate(wins, 1):
            key = f"{r['rec_id']} part {k} of {len(wins)} from {w[0][1:w[0].index(']')]}"
            if key in parts:                        # already paid for in an earlier run
                found += parts[key]
                continue
            part = f" This is part {k} of {len(wins)} of the transcript; the parts overlap slightly." if len(wins) > 1 else ""
            res, u = _claude(LOCATE_SYSTEM, head + part + "\n\nTranscript:\n" + "\n".join(w), LOCATE_OUT)
            usage.append(u)
            got = [x for x in (_norm_segment(s) for s in res.get("segments", []) if isinstance(s, dict)) if x]
            parts[key] = got
            _write(parts_p, parts)                  # saved before anything else can fail
            found += got
            if len(wins) > 1:
                print(f"  {r['date']}: read part {k} of {len(wins)}", flush=True)
        have[r["rec_id"]] = _merge(found)
        print(f"  {r['date']}: " + (", ".join(f"{s['kind']} {s['start']}-{s['end']}" for s in have[r["rec_id"]]) or "not found"))
        _write(seg_p, have)
    print(f"Spent about ${_cost(usage):.2f}.")
    return have


# ---------------------------------------------------------------- 5. name
NAME_SYSTEM = """You label who is speaking in a machine transcript of a Maine Legislature committee meeting, for a review of how accurately speakers can be named.

The speaker letters (A, B, ...) come from automatic voice separation. They often merge two people who used the same microphone, or split one person in two, so judge every turn by its own words and its neighbors, not by its letter.

Name a speaker only from evidence in the transcript:
- "self-introduced": the speaker says their name ("Senator Smith, members of the committee, my name is ...").
- "introduced by chair": the chair calls them just before ("next we have Jane Doe").
- "addressed by name": someone speaks to them by name and they answer.
- "context": the turn clearly continues a speaker already named (for example the same person answering questions after testifying), or the chair's role is clear from what they do.
If none applies, give name null and basis "none". Never guess a name because it appears in the lists below; the lists only help you spell names heard in the transcript and tell legislators from members of the public. Committee staff (clerk, analyst) are role "staff"; name them only if their name is said.

Output only JSON: {"turns": [{"i": turn number, "name": string or null, "role": "chair" | "committee member" | "sponsor" | "testifier" | "staff" | "other" | "unknown", "basis": "self-introduced" | "introduced by chair" | "addressed by name" | "context" | "none", "evidence": "at most 15 words quoted from the transcript, or empty", "confidence": "high" | "medium" | "low"}]}, one entry for every turn you are given, in order."""

def _turns(utts) -> list[dict]:
    """One turn per utterance (or piece of a split one). Neighbors with the same speaker letter are
    not merged: when the letters are unreliable, merging would glue different people together."""
    return [{"label": u["speaker"], "start": u["start"], "end": u["end"], "text": u["text"]} for u in utts]

def _context(ld, rec) -> str:
    people = _people()
    bill = _bill(ld)
    parts = []
    com = _committee(bill.get("committee_code") or "")
    if com:
        parts.append("Committee members: " + "; ".join(f"{people.get(m['id'], m['id'])} ({m['role']})" for m in com.get("members", [])))
    sp = [people.get(i) for i in [bill.get("sponsor_id")] + (bill.get("cosponsor_ids") or []) if people.get(i)]
    if sp:
        parts.append(f"Sponsor of LD {ld}: {sp[0]}" + (f"; cosponsors: {', '.join(sp[1:])}" if sp[1:] else ""))
    lds = {int(ld)} | {x for c in rec.get("covers", []) for x in c.get("lds", [])}
    for other in sorted(lds):
        p = config.OUT / "bills" / f"LD{other}.json"
        if not p.exists():
            continue
        t = _read(p).get("testimony", [])
        if t:
            rows = sorted({f"{x.get('name')} ({x.get('organization') or x.get('town') or ''})".replace(" ()", "") for x in t if x.get("name")})
            parts.append(f"Filed written testimony on LD {other}: " + "; ".join(rows))
    return "\n".join(parts)

NAME_OUT_PER_TURN = 120     # max_tokens reserved per turn labelled

def _chunks(turns: list[dict], fixed: int) -> list[tuple[int, list[dict]]]:
    """(first index, turns) groups that keep each request under the budget and TURNS_PER_CALL."""
    budget = _request_budget() - fixed
    out, start, cur, size = [], 0, [], 0
    for i, t in enumerate(turns):
        need = _tok(t["text"]) + 20 + NAME_OUT_PER_TURN
        if cur and (size + need > budget or len(cur) >= TURNS_PER_CALL):
            out.append((start, cur)); start, cur, size = i, [], 0
        cur.append(t); size += need
    if cur:
        out.append((start, cur))
    return out

def name(ld, yes=False):
    ld = int(ld)
    segs = _read(_ld_dir(ld) / "segments.json") if (_ld_dir(ld) / "segments.json").exists() else {}
    if not segs:
        sys.exit(f"No segments; run: python -m pipeline.transcripts locate {ld} --yes")
    names_p = _ld_dir(ld) / "names.json"
    have = _read(names_p) if names_p.exists() else {}
    jobs = []
    for r in _recordings(ld):
        if r["rec_id"] in have or not segs.get(r["rec_id"]):
            continue
        utts = utterances(r)
        turns = []
        for s in segs[r["rec_id"]]:
            span = [u for u in utts if s["start_ms"] - LEAD_IN_MS <= u["start"] <= s["end_ms"]]
            for t in _turns(span):
                turns.append(dict(t, kind=s["kind"]))
        ctx = _context(ld, r)
        jobs.append((r, turns, ctx, _chunks(turns, _tok(NAME_SYSTEM) + _tok(ctx) + 2500)))
    if not jobs:
        print("Nothing to name (done already).")
        return have
    pin, pout = _prices()
    n_turns = sum(len(j[1]) for j in jobs)
    calls = sum(len(j[3]) for j in jobs)
    chars = sum(len(t["text"]) for j in jobs for t in j[1])
    est = (chars / 3.5 + sum(len(j[3]) * (_tok(NAME_SYSTEM) + _tok(j[2]) + 2500) for j in jobs)) / 1e6 * pin + n_turns * 60 / 1e6 * pout
    print(f"{n_turns} speaker turns in {calls} call(s); about ${est:.2f} with {_model_label()}.")
    if not yes:
        print("Re-run with --yes to run.")
        return have
    usage = []
    for r, turns, ctx, chunks in jobs:
        labelled, known = [], {}
        for k, chunk in chunks:
            before = turns[max(0, k - 8):k]
            seen = "; ".join(f"{lab} was last {nm}" for lab, nm in known.items()) or "none yet"
            user = (f"LD {ld}, \"{_bill(ld).get('title')}\". Meeting {r['date']}.\n{ctx}\n\n"
                    f"Names given so far in this meeting (for continuity only): {seen}\n\n"
                    + (f"Just before (context, do not label):\n" + "\n".join(f"[{hms(t['start'])}] {t['label']}: {t['text'][:600]}" for t in before) + "\n\n" if before else "")
                    + "Turns to label:\n" + "\n".join(f"#{k + j} [{hms(t['start'])}] {t['label']}: {t['text']}" for j, t in enumerate(chunk)))
            res, u = _claude(NAME_SYSTEM, user, min(32000, NAME_OUT_PER_TURN * len(chunk) + 500))
            usage.append(u)
            got = {int(str(x["i"]).lstrip("#")): x for x in res.get("turns", []) if str(x.get("i", "")).lstrip("#").isdigit()}
            for j, t in enumerate(chunk):
                x = got.get(k + j, {})
                row = dict(t, n=k + j, name=x.get("name"), role=x.get("role", "unknown"), basis=x.get("basis", "none"),
                           evidence=x.get("evidence", ""), confidence=x.get("confidence", "low"))
                labelled.append(row)
                if row["name"]:
                    known[t["label"]] = row["name"]
            print(f"  {r['date']}: labelled {k + len(chunk)}/{len(turns)} turns", flush=True)
        have[r["rec_id"]] = labelled
        _write(names_p, have)
    print(f"Spent about ${_cost(usage):.2f}.")
    return have


# ---------------------------------------------------------------- 6. review sheet
FIELDS = ["check_first", "date", "kind", "clock", "offset", "video", "speaker_letter", "name", "role", "basis",
          "confidence", "evidence", "words", "correct", "actual_name", "notes"]

def config_harmony(fk, when: datetime) -> str:
    """The Legislature's player, opened at a moment of the recording."""
    return HARMONY_EVENT.format(fk=fk, t=_clock(when))

def review(ld):
    ld = int(ld)
    names_p = _ld_dir(ld) / "names.json"
    if not names_p.exists():
        sys.exit(f"No names yet; run: python -m pipeline.transcripts name {ld} --yes")
    names = _read(names_p)
    recs = {r["rec_id"]: r for r in _recordings(ld)}
    rows = []
    for rid, turns in names.items():
        r = recs[rid]
        start = _dt(r["actual_start"]) if r.get("actual_start") else None
        for t in turns:
            clock = start + timedelta(milliseconds=t["start"]) if start else None
            words = t["text"].split()
            rows.append({"check_first": "", "date": r["date"], "kind": t.get("kind"), "clock": clock.strftime("%H:%M:%S") if clock else "",
                         "offset": hms(t["start"]),
                         # a few seconds early so the reviewer hears the turn begin
                         # an Excel formula, so the link is clickable when the CSV opens in Excel
                         "video": (f'=HYPERLINK("{config_harmony(r["fk"], clock - timedelta(seconds=5))}","watch")' if clock else ""),
                         "speaker_letter": t["label"], "name": t.get("name") or "", "role": t.get("role"),
                         "basis": t.get("basis"), "confidence": t.get("confidence"), "evidence": t.get("evidence") or "",
                         "words": " ".join(words[:25]) + (" ..." if len(words) > 25 else ""),
                         "n_words": len(words), "correct": "", "actual_name": "", "notes": ""})
    # Mark a fixed random sample of substantive turns to check first (same sample every run).
    pool = [i for i, x in enumerate(rows) if x["n_words"] >= 5]
    for i in random.Random(ld).sample(pool, min(REVIEW_SAMPLE, len(pool))):
        rows[i]["check_first"] = "x"
    out = _ld_dir(ld) / "review.csv"
    if out.exists() and any((x.get("correct") or "").strip() for x in _read_csv(out)):
        out = out.with_name("review.new.csv")
        print(f"review.csv already has answers in it; wrote {out.name} instead.")
    with out.open("w", newline="", encoding="utf-8-sig") as f:   # utf-8-sig so Excel reads accents
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader(); w.writerows(rows)
    named = sum(1 for x in rows if x["name"])
    print(f"Wrote {out} with {len(rows)} turns ({named} named, {len(rows) - named} unnamed); "
          f"{sum(1 for x in rows if x.get('check_first'))} marked check_first.")
    print("Fill in 'correct' (Y or N) for each turn you check, and 'actual_name' when the name is wrong or missing,\n"
          f"then run: python -m pipeline.transcripts score {ld}")

def _read_csv(p: Path) -> list[dict]:
    # Excel may re-save the sheet in Windows' own encoding rather than UTF-8
    for enc in ("utf-8-sig", "cp1252"):
        try:
            with p.open(newline="", encoding=enc) as f:
                return list(csv.DictReader(f))
        except UnicodeDecodeError:
            continue
    sys.exit(f"Can't read {p.name}; in Excel, save it as 'CSV UTF-8'.")


# ---------------------------------------------------------------- 7. score
def score(ld):
    ld = int(ld)
    p = _ld_dir(ld) / "review.csv"
    if not p.exists():
        sys.exit(f"No review sheet; run: python -m pipeline.transcripts review {ld}")
    rows = _read_csv(p)
    yes_no = lambda v: {"y": True, "yes": True, "n": False, "no": False}.get((v or "").strip().lower())
    checked = [x for x in rows if yes_no(x.get("correct")) is not None]
    if not checked:
        sys.exit("No rows have Y or N in 'correct' yet.")
    named = [x for x in checked if x["name"].strip()]
    unnamed = [x for x in checked if not x["name"].strip()]
    right = sum(1 for x in named if yes_no(x["correct"]))
    # an unnamed turn is "missed" when the reviewer could tell who it was
    missed = sum(1 for x in unnamed if x.get("actual_name", "").strip())
    by = lambda key: {k: {"checked": len(v), "right": sum(1 for x in v if yes_no(x["correct"]))}
                      for k in sorted({x[key] for x in named}) for v in [[x for x in named if x[key] == k]]}
    res = {"ld": ld, "turns": len(rows), "checked": len(checked),
           "named_checked": len(named), "named_right": right,
           "accuracy_when_named": round(right / len(named), 3) if named else None,
           "unnamed_checked": len(unnamed), "unnamed_but_knowable": missed,
           "by_basis": by("basis"), "by_confidence": by("confidence"),
           "scored_at": datetime.now().isoformat(timespec="seconds")}
    _write(_ld_dir(ld) / "score.json", res)
    print(f"Checked {len(checked)} of {len(rows)} turns.")
    if named:
        print(f"When a name was given, it was right {right} of {len(named)} times ({right / len(named):.0%}).")
    print(f"Left unnamed: {len(unnamed)} checked, of which {missed} could have been named.")
    for key in ("basis", "confidence"):
        for k, v in res[f"by_{key}"].items():
            print(f"  {key} {k}: {v['right']}/{v['checked']}")


# ---------------------------------------------------------------- 8. publish (to site/data)
ROLE_LABEL = {"chair": "Chair", "committee member": "Committee member", "sponsor": "Sponsor",
              "testifier": "Testifier", "staff": "Committee staff", "other": "Speaker", "unknown": "Speaker"}
SHOW_NAME_AT = ("high", "medium")   # a name assigned with low confidence shows as the speaker's role

def _name_key(s):
    """Lower case, no punctuation, no single-letter initials, so "F. Bruce Sleeper" matches "Bruce Sleeper"."""
    words = re.sub(r"[^\w\s'-]", " ", str(s or "")).lower().split()
    return " ".join(w for w in words if len(w) > 1)


def _speaker_links(ld, lds):
    """Pages on MEPLE a named speaker can link to, by full name only: a legislator's profile first, then an
    official's "Who testified" profile, then written testimony filed under that name on this bill or a bill
    heard with it. Two legislators or two officials with the same name get no link."""
    tiers = [{}, {}, {}]
    for l in _read(config.OUT / "legislators.json"):
        tiers[0].setdefault(_name_key(l["name"]), set()).add((f"#/legislator/{l['id']}", "Legislator profile"))
    idx_p = config.OUT / "profiles" / "index.json"
    for p in (_read(idx_p) if idx_p.exists() else []):
        if p.get("type") == "official":
            about = ", ".join(x for x in (p.get("title"), p.get("agency_name")) if x) or "Profile on MEPLE"
            tiers[1].setdefault(_name_key(p["name"]), set()).add((f"#/profile/{p['id']}", about))
    for n in sorted(lds, key=lambda n: n != ld):          # this bill's letters before a joint bill's
        bp = config.OUT / "bills" / f"LD{n}.json"
        for t in (_read(bp).get("testimony", []) if bp.exists() else []):
            k = _name_key(t.get("name"))
            if k and k not in tiers[2]:
                tiers[2][k] = {(f"#/bill/{n}?letter={t['id']}", f"Written testimony from this name on LD {n}")}
    links = {}
    for tier in tiers:
        for k, found in tier.items():
            if k and k not in links and len(found) == 1:
                links[k] = next(iter(found))
            elif k and k not in links:
                links[k] = None                                 # ambiguous: no link, and lower tiers don't get it
    return {k: v for k, v in links.items() if v}


# Hearing parts, from the chair's own announcements ("we will move into opposition"). A line that names three or
# more parts is the chair describing the order of the day, not moving on, and is skipped.
PARTS = [("support", r"\bin support\b|\bsupport of\b|\bthose in support\b|\bmove (?:in)?to support\b", "In support"),
         ("opposition", r"\bopposition\b|\bin opposition\b|\bopposed\b", "In opposition"),
         ("neither", r"\bneither for nor against\b", "Neither for nor against"),
         ("online", r"\bonline\b", "Online")]
PART_MOVE = re.compile(r"\b(?:move|moving|moved)\s+(?:on\s+)?(?:in)?to\b|\bentertain\b|\bwe(?:'ll| will|'d) (?:now )?(?:take|hear|open)\b", re.I)
MOTION = re.compile(r"\bmotion\b|\bi move\b|^\W*second(?:ed)?\b|\band a second\b|\bought (?:not )?to pass\b|\bnot to pass\b|\boff the table\b|"
                    r"\btabled\b|\bto table\b|\ball (?:those )?in favor\b|\bunanimous(?:ly)?\b|\broll call\b|\bcarries\b", re.I)
CORRECTIONS = Path(__file__).with_name("transcript_corrections.json")


def _corrections(ld):
    """Fixes Matt has approved: {"676": {"rename": {old: new}, "role_only": [names], "text": [[wrong, right], ...]}}."""
    c = _read(CORRECTIONS).get(str(ld), {}) if CORRECTIONS.exists() else {}
    return c.get("rename", {}), {_name_key(n) for n in c.get("role_only", [])}, c.get("text", [])


def _chapters(lines):
    """Parts of a public hearing, each starting at the chair line that announces it. A part nobody but the
    committee spoke in (the chair asks, then "seeing none") is dropped."""
    chs = [{"i": 0, "part": "opening", "label": "Opening and sponsors"}]
    for i, x in enumerate(lines):
        if x["role"] != "chair":
            continue
        text = re.split(r"seeing none,?", x["text"], flags=re.I)[-1]   # "...in opposition? Seeing none, we'd entertain..."
        found = [(m.start(), key, label) for key, rx, label in PARTS for m in re.finditer(rx, text, re.I)]
        if len({k for _, k, _ in found}) >= 3:            # "we'll take those in support, then opposition, then..."
            continue
        moves = list(PART_MOVE.finditer(text))
        after = sorted(f for f in found if moves and f[0] >= moves[-1].end())
        if not after:
            continue
        _, key, label = after[0]                          # the part named right after "move into" / "entertain"
        if key != chs[-1]["part"]:
            chs.append({"i": i, "part": key, "label": label})
    kept = []
    for n, c in enumerate(chs):
        stop = chs[n + 1]["i"] if n + 1 < len(chs) else len(lines)
        if c["part"] == "opening" or any(x["role"] not in ("chair", "committee member") for x in lines[c["i"]:stop]):
            kept.append(c)
    for c in kept:
        c["t"], c["v"] = lines[c["i"]]["t"], lines[c["i"]]["v"]
    return kept


UNNAMED = {"chair": "Chair", "committee member": "Unnamed committee members", "sponsor": "Unnamed sponsors",
           "staff": "Committee staff"}
UNNAMED_OTHER = "Unnamed speakers"
MIN_UNNAMED_SECS = 15     # a few unnamed "thank you"s don't make a speaker worth listing
MIN_TESTIFIER_SECS = 45   # counting people: a voice that spoke less than this is an aside, not a turn at the podium


def _speakers(lines, chapters):
    """Who spoke, grouped: the committee, sponsors, then everyone else by the part of the hearing they first spoke
    in (or "Others" in a work session), with minutes spoken. Unnamed voices are counted, not listed."""
    for n, c in enumerate(chapters):
        stop = chapters[n + 1]["i"] if n + 1 < len(chapters) else len(lines)
        for x in lines[c["i"]:stop]:
            x["c"] = n
    people, totals = {}, {}
    for i, x in enumerate(lines):
        unnamed = not x["named"]
        if x["role"] in ("chair", "committee member"):
            group = "Committee"
        elif x["role"] == "sponsor":
            group = "Sponsors"
        elif x["role"] == "staff":
            group = "Committee staff"
        else:
            group = chapters[x["c"]]["label"] if chapters else "Others"
        tot = totals.setdefault(group, {"secs": 0, "ids": {}})
        tot["secs"] += x["_d"]
        for ident in x["_ids"]:
            tot["ids"][ident] = tot["ids"].get(ident, 0) + x["_d"] / len(x["_ids"])
        scoped = unnamed and group not in ("Committee", "Sponsors", "Committee staff")
        label = (UNNAMED.get(x["role"], UNNAMED_OTHER) if unnamed else x["who"])
        key = (label, x.get("c") if scoped else None) if unnamed else (x["who"],)
        p = people.get(key)
        if not p:
            p = people[key] = {"who": [], "label": label, "named": not unnamed, "group": group, "secs": 0, "lines": 0,
                               "first": i, "_voices": set()}
            if scoped and "c" in x:
                p["c"] = x["c"]
            if x.get("link"):
                p["link"], p["link_title"] = x["link"], x["link_title"]
        if x["who"] not in p["who"]:
            p["who"].append(x["who"])
        p["secs"] += x["_d"]
        p["lines"] += 1
        p["_voices"].update(x["_voices"])
    order = ["Committee", "Sponsors"] + [c["label"] for c in chapters] + ["Others", "Committee staff"]
    groups = []
    for g in dict.fromkeys(order):
        ps = [p for p in people.values() if p.get("group") == g
              and (p["named"] or p["label"] == "Chair" or p["secs"] >= MIN_UNNAMED_SECS)]
        if g not in totals:
            continue
        ps.sort(key=lambda p: (not p["named"], p["first"]))
        for p in ps:
            if not p["named"] and p["label"] != "Chair":
                p["voices"] = len(p["_voices"])
            if p["named"]:
                p["who"] = p["who"][0]
            del p["_voices"], p["group"]
            p["secs"] = round(p["secs"])
        groups.append({"group": g, "secs": round(totals[g]["secs"]), "about_people": sum(1 for v in totals[g]["ids"].values() if v >= MIN_TESTIFIER_SECS), "people": ps})
    return groups


def _meeting_key(m):
    return f"{m['date']} {m['kind']} {m['start_clock']}"


def _fingerprint(turns):
    """Changes whenever the published lines change, so an AI summary never points at the wrong lines."""
    return hashlib.sha256("\n".join(f"{x['who']}|{x['text'][:60]}" for x in turns).encode()).hexdigest()[:16]


def _meeting_index(out_dir, lds):
    """Every transcribed meeting, for the Hearings page and committee pages: which bill, which committee, when,
    how long. Kept in site/data/transcripts/index.json beside the list of bills."""
    rows = []
    for n in lds:
        fp, bp = out_dir / f"LD{n}.json", config.OUT / "bills" / f"LD{n}.json"
        if not fp.exists():
            continue
        bill = _read(bp) if bp.exists() else {}
        for mi, m in enumerate(_read(fp)["meetings"]):
            rows.append({"ld": n, "m": mi, "title": bill.get("title", ""), "committee_code": bill.get("committee_code", ""),
                         "committee_name": bill.get("committee_name", ""), "date": m["date"], "kind": m["kind"],
                         "start_clock": m["start_clock"], "minutes": m["minutes"], "lines": len(m["turns"]),
                         "joint_with": m.get("joint_with", []), "summary": bool(m.get("insights"))})
    rows.sort(key=lambda r: (r["date"], r["start_clock"], r["ld"]), reverse=True)
    return rows


def _speaker_index(out_dir, lds):
    """site/data/transcripts/speakers.json: every transcribed meeting a legislator, an official or an organization's
    representative spoke at, with their lines. Legislator and "Who testified" pages read it."""
    by = {}
    for n in lds:
        fp = out_dir / f"LD{n}.json"
        if not fp.exists():
            continue
        tx, bp = _read(fp), config.OUT / "bills" / f"LD{n}.json"
        bill = _read(bp) if bp.exists() else {}
        letters = {}
        for j in sorted({n} | {k for m in tx["meetings"] for k in m.get("joint_with", [])}):
            jp = config.OUT / "bills" / f"LD{j}.json"
            for t in (_read(jp).get("testimony", []) if jp.exists() else []):
                letters[(j, str(t["id"]))] = t
        for mi, m in enumerate(tx["meetings"]):
            group = {p["who"]: (g["group"], p["secs"]) for g in m.get("speakers", []) for p in g["people"] if p.get("named")}
            mine = {}
            for i, x in enumerate(m["turns"]):
                if x.get("named") and x.get("link"):
                    mine.setdefault((x["who"], x["link"]), []).append(i)
            for (who, link), idxs in mine.items():
                keys = []
                if link.startswith("#/legislator/"):
                    keys = ["leg:" + link.split("/")[2]]
                elif link.startswith("#/profile/"):
                    keys = ["prof:" + link.split("/")[2]]
                else:
                    mm = re.match(r"#/bill/(\d+)\?letter=(.+)$", link)
                    t = letters.get((int(mm.group(1)), mm.group(2))) if mm else None
                    keys = ["prof:" + t[k] for k in ("org_profile_id", "person_profile_id") if t and t.get(k)]
                g, secs = group.get(who, ("", 0))
                entry = {"ld": n, "title": bill.get("title", ""), "m": mi, "date": m["date"], "kind": m["kind"], "who": who,
                         "group": g, "secs": secs, "n": len(idxs),
                         "lines": [{"i": i, "t": m["turns"][i]["t"], "q": "?" in m["turns"][i]["text"],
                                    "text": m["turns"][i]["text"][:240] + ("…" if len(m["turns"][i]["text"]) > 240 else "")}
                                   for i in sorted(idxs, key=lambda i: -len(m["turns"][i]["text"]))[:12]]}
                entry["lines"].sort(key=lambda l: l["i"])
                for k in keys:
                    by.setdefault(k, []).append(entry)
    for v in by.values():
        v.sort(key=lambda e: (e["date"], e["ld"]), reverse=True)
    _write(out_dir / "speakers.json", {"generated": datetime.now().strftime("%Y-%m-%d"), "by": by})
    return len(by)


# ---------------------------------------------------------------- insights (AI summary of a meeting)
INSIGHTS_SYSTEM = """You are reading a machine transcript of one committee meeting of the Maine Legislature about one bill, for MEPLE, a nonpartisan public-record site. Each line starts with its line number in square brackets. Speaker names can be wrong; many speakers are shown only by role.

Return ONLY a JSON object with these keys:

"summary": 6 to 14 items, each {"side": one of "sponsor", "support", "oppose", "neither", "committee", "outcome", "text": one plain sentence of at most 40 words, "lines": [line numbers that sentence rests on, 1 to 4]}. Cover the main arguments made on each side and what committee members asked about or seemed concerned with. For a work session, cover what was discussed and what was decided. Give each side its strongest points fairly; do not take a side; do not say which side was more persuasive.

"arguments": for each written-testimony argument listed in the request that was ALSO made aloud in this meeting, {"id": the argument's id, "lines": [1 to 3 line numbers where it was said]}. Leave out arguments nobody voiced. An empty list is fine.

"only_in_room": up to 6 items, each {"side": as above, "text": one sentence, "lines": [...]}, for points raised in this meeting that are NOT among the written-testimony arguments listed. An empty list is fine.

"moments": 6 to 12 key moments, each {"theme": a short neutral theme of 2 to 5 words shared by related moments, "position": one of "support", "oppose", "neither", "committee", "line": one line number, "quote": one or two whole sentences copied EXACTLY from that line, at most 60 words, "why": at most 20 words on why it matters}. Choose moments from every position that spoke. Prefer legislators, officials and people speaking for organizations. Never choose a moment where a private person describes their own health, family hardship or other sensitive personal circumstances, or where the speaker appears to be a minor.

Use only what is in the transcript. Every line number must be one that appears in it."""
INSIGHTS_OUT = 6000
SIDES = {"sponsor", "support", "oppose", "neither", "committee", "outcome"}


def _clean_insights(res, turns, args_by_id, letters):
    """Keep only what checks out against the transcript: real line numbers, quotes that are in the line."""
    n = len(turns)
    ok = lambda ls: [int(i) for i in (ls or []) if str(i).lstrip("-").isdigit() and 0 <= int(i) < n][:4]
    norm = lambda t: re.sub(r"\s+", " ", str(t or "")).strip()
    out = {"summary": [], "arguments": [], "only_in_room": [], "moments": []}
    for key in ("summary", "only_in_room"):
        for it in res.get(key) or []:
            ls, text = ok(it.get("lines")), norm(it.get("text"))
            if ls and text and it.get("side") in SIDES:
                out[key].append({"side": it["side"], "text": text, "lines": ls})
    for it in res.get("arguments") or []:
        a, ls = args_by_id.get(str(it.get("id"))), ok(it.get("lines"))
        if a and ls:
            out["arguments"].append({"id": a["id"], "lines": ls[:3]})
    for it in res.get("moments") or []:
        ls, quote = ok([it.get("line")]), norm(it.get("quote")).strip('"“”')
        if not ls or not quote or it.get("position") not in SIDES:
            continue
        x = turns[ls[0]]
        if quote.lower() not in norm(x["text"]).lower():
            continue                                   # not the speaker's exact words: drop it
        link = x.get("link") or ""
        mm = re.match(r"#/bill/(\d+)\?letter=(.+)$", link)
        org = (letters.get((int(mm.group(1)), mm.group(2))) or {}).get("organization") if mm else None
        out["moments"].append({"theme": norm(it.get("theme"))[:60] or "Other", "position": it["position"], "line": ls[0],
                               "quote": quote, "why": norm(it.get("why"))[:200],
                               # quote cards only for legislators, officials and people speaking for an organization
                               "card": bool(link.startswith(("#/legislator/", "#/profile/")) or org), "org": org or ""})
    return out


def insights(ld, yes=False):
    """Ask Claude for a summary of each published meeting, which written-testimony arguments were also made
    aloud, and key moments. Everything it returns is checked against the transcript; then the page is republished."""
    ld = int(ld)
    pub = config.OUT / "transcripts" / f"LD{ld}.json"
    if not pub.exists():
        publish(ld)
    tx, bill = _read(pub), _bill(ld)
    syn_p = config.OUT / "synthesis" / f"LD{ld}.json"
    args = [{"id": str(a["id"]), "side": a.get("side"), "label": a.get("label")} for a in (_read(syn_p).get("arguments") or [])] if syn_p.exists() else []
    args_by_id = {a["id"]: a for a in args}
    letters = {}
    for j in sorted({ld} | {k for m in tx["meetings"] for k in m.get("joint_with", [])}):
        jp = config.OUT / "bills" / f"LD{j}.json"
        for t in (_read(jp).get("testimony", []) if jp.exists() else []):
            letters[(j, str(t["id"]))] = t
    ins_p = _ld_dir(ld) / "insights.json"
    saved = _read(ins_p) if ins_p.exists() else {}
    todo = [m for m in tx["meetings"] if len(m["turns"]) >= 8
            and (saved.get(_meeting_key(m)) or {}).get("fingerprint") != _fingerprint(m["turns"])]
    if not todo:
        print("Nothing to summarize (done already, or the meetings are too short to need it).")
        publish(ld)
        return
    def body(m):
        part = lambda i: next((c["label"] for c in reversed(m.get("chapters") or []) if c["i"] <= i), "")
        return "\n".join(f"[{i}] {x['who']}" + (f" ({part(i)})" if part(i) else "") + f": {x['text']}" for i, x in enumerate(m["turns"]))
    pin, pout = _prices()
    toks = sum(_tok(body(m)) for m in todo)
    print(f"{len(todo)} meeting(s), ~{toks / 1000:.0f}k tokens to read; about ${toks / 1e6 * pin + len(todo) * 3500 / 1e6 * pout:.2f} with {_model_label()}.")
    if not yes:
        print("Re-run with --yes to run.")
        return
    usage = []
    for m in todo:
        head = (f"Bill: LD {ld}, \"{bill.get('title')}\". Meeting: {m['kind']}, {m['date']}.\n"
                + ("Arguments already found in the written testimony (id, side, label):\n" + "\n".join(f"{a['id']} ({a['side']}): {a['label']}" for a in args)
                   if args and m["kind"] == "public hearing" else "No written-testimony arguments are listed for this meeting; return an empty \"arguments\" list.")
                + ("\nThis meeting is short: 2 to 6 summary items and 0 to 4 moments are enough." if len(m["turns"]) < 80 else "")
                + "\n\nTranscript:\n")
        text = body(m)
        room = _request_budget() - _tok(INSIGHTS_SYSTEM) - _tok(head) - INSIGHTS_OUT - 300
        if _tok(text) > room:
            print(f"  {m['date']} {m['kind']}: too long for one request at this rate limit ({_tok(text) // 1000}k tokens); skipped.")
            continue
        res, u = _claude(INSIGHTS_SYSTEM, head + text, INSIGHTS_OUT)
        usage.append(u)
        clean = _clean_insights(res, m["turns"], args_by_id, letters)
        for a in clean["arguments"]:
            a.update(side=args_by_id[a["id"]]["side"], label=args_by_id[a["id"]]["label"])
        if m["kind"] == "public hearing" and args:
            said = {a["id"] for a in clean["arguments"]}
            clean["not_voiced"] = [{"id": a["id"], "side": a["side"], "label": a["label"]} for a in args if a["id"] not in said]
        saved[_meeting_key(m)] = {**clean, "fingerprint": _fingerprint(m["turns"]), "model": _model_label(),
                                  "generated": datetime.now().strftime("%Y-%m-%d")}
        _write(ins_p, saved)                    # saved after every meeting, so a re-run never pays twice
        dropped = len(res.get("moments") or []) - len(clean["moments"])
        print(f"  {m['date']} {m['kind']}: {len(clean['summary'])} summary points, {len(clean['arguments'])} written arguments also voiced, "
              f"{len(clean['only_in_room'])} raised only in the room, {len(clean['moments'])} key moments"
              + (f" ({dropped} dropped: quote not found word for word)" if dropped else ""))
    if usage:
        print(f"Spent about ${_cost(usage):.2f}.")
    publish(ld)


def publish(ld):
    """Write site/data/transcripts/LD{n}.json for the bill page's Transcripts tab, and list the bill in
    site/data/transcripts/index.json. Only the stretches about the bill are published.

    A speaker's name is shown only when Claude was fairly sure of it AND it matches a legislator, an official's
    profile, or written testimony filed on the bill; everyone else is shown by role. Approved fixes in
    pipeline/transcript_corrections.json are applied every time."""
    ld = int(ld)
    names_p, seg_p = _ld_dir(ld) / "names.json", _ld_dir(ld) / "segments.json"
    if not names_p.exists():
        sys.exit(f"No names yet; run: python -m pipeline.transcripts name {ld} --yes")
    names, segs = _read(names_p), _read(seg_p)
    recs = {r["rec_id"]: r for r in _recordings(ld)}
    rename, role_only, text_fixes = _corrections(ld)
    links = _speaker_links(ld, {ld} | {n for ss in segs.values() for sg in ss for n in sg.get("joint_with", [])})
    unmatched = set()
    meetings = []
    for rid, turns in names.items():
        r = recs[rid]
        start = _dt(r["actual_start"])
        at = lambda ms, back=0: start + timedelta(milliseconds=ms) - timedelta(seconds=back)
        for sg in segs.get(rid, []):
            lines = []
            for t in turns:
                if not (sg["start_ms"] <= t["start"] <= sg["end_ms"]) or t.get("kind") != sg["kind"]:
                    continue
                role = t.get("role") or "unknown"
                name = rename.get(t.get("name") or "", t.get("name"))
                hit = links.get(_name_key(name)) if name else None
                named = bool(name) and t.get("confidence") in SHOW_NAME_AT and _name_key(name) not in role_only and bool(hit)
                if name and t.get("confidence") in SHOW_NAME_AT and not hit:
                    unmatched.add(name)
                who = name if named else ROLE_LABEL.get(role, "Speaker")
                text = t["text"]
                for wrong, right in text_fixes:
                    text = re.sub(rf"\b{re.escape(wrong)}\b", right, text)
                secs = max(0, (t.get("end", t["start"]) - t["start"]) / 1000)
                # Consecutive turns by the same named person read as one; unnamed ones join only
                # when the voice label also matches, so two different testifiers never merge.
                key = (who, None if named else t["label"])
                ident = _name_key(name) if name and t.get("confidence") in SHOW_NAME_AT else "voice " + t["label"]
                if lines and lines[-1]["_key"] == key:
                    lines[-1]["text"] += " " + text
                    lines[-1]["_d"] += secs
                    lines[-1]["_ids"].add(ident)
                    continue
                x = {"_key": key, "_d": secs, "_voices": {t["label"]}, "_ids": {ident}, "t": at(t["start"]).strftime("%H:%M:%S"),
                     "v": HARMONY_EVENT.format(fk=r["fk"], t=_clock(at(t["start"], 3))),
                     "who": who, "named": named, "role": role, "text": text}
                if named:
                    x["link"], x["link_title"] = hit
                lines.append(x)
            if not lines:
                continue
            chapters = _chapters(lines) if sg["kind"] == "public hearing" else []
            speakers = _speakers(lines, chapters)
            motions = []
            for i, x in enumerate(lines):
                if sg["kind"] != "work session" or x["role"] not in ("chair", "committee member"):
                    continue
                said = [z for z in re.split(r"(?<=[.?!])\s+", x["text"]) if MOTION.search(z)]
                if said:
                    quote = " ".join(said).split()
                    motions.append({"i": i, "quote": " ".join(quote[:45]) + ("…" if len(quote) > 45 else "")})
            for x in lines:
                for k in ("_key", "_d", "_voices", "_ids", "c"):
                    x.pop(k, None)
            for c in chapters:
                c.pop("part")
            meetings.append({"date": r["date"], "kind": sg["kind"], "joint_with": [n for n in sg.get("joint_with", []) if n != ld],
                             "start_clock": at(sg["start_ms"]).strftime("%H:%M:%S"), "end_clock": at(sg["end_ms"]).strftime("%H:%M:%S"),
                             "minutes": round((sg["end_ms"] - sg["start_ms"]) / 60000),
                             "video": HARMONY_EVENT.format(fk=r["fk"], t=_clock(at(sg["start_ms"], 5))),
                             "chapters": chapters, "speakers": speakers, "motions": motions,
                             "turns": lines})
    meetings.sort(key=lambda m: (m["date"], m["start_clock"]))
    ins_p, stale = _ld_dir(ld) / "insights.json", []
    saved = _read(ins_p) if ins_p.exists() else {}
    for m in meetings:
        got = saved.get(_meeting_key(m))
        if got and got.get("fingerprint") == _fingerprint(m["turns"]):
            m["insights"] = {k: v for k, v in got.items() if k != "fingerprint"}
        elif got:
            stale.append(_meeting_key(m))
    out_dir = config.OUT / "transcripts"
    _write(out_dir / f"LD{ld}.json", {
        "ld": ld, "version": 2, "generated": datetime.now().strftime("%Y-%m-%d"),
        "method": f"Transcribed by AssemblyAI ({SPEECH_MODEL}) from the Legislature's video; speakers named by Claude "
                  f"from what was said in the room. A name is shown only when it matches a legislator, an official's profile, "
                  f"or written testimony filed on the bill; everyone else is shown by role. Parts of the hearing follow the "
                  f"chair's announcements, and motions are lines that mention one.",
        "meetings": meetings})
    idx_p = out_dir / "index.json"
    idx = _read(idx_p) if idx_p.exists() else {"lds": []}
    idx["lds"] = sorted(set(idx.get("lds", [])) | {ld})
    idx["meetings"] = _meeting_index(out_dir, idx["lds"])
    _write(idx_p, idx)
    n_people = _speaker_index(out_dir, idx["lds"])
    shown = sum(len(m["turns"]) for m in meetings)
    linked = sorted({x["who"] for m in meetings for x in m["turns"] if x["named"]})
    print(f"Showing {len(linked)} speaker name(s), each linked to a page on MEPLE.")
    if unmatched:
        print(f"Shown by role because the name matched nothing on MEPLE ({len(unmatched)}): {', '.join(sorted(unmatched))}.")
    for m in meetings:
        if m["chapters"]:
            print(f"  {m['date']} {m['kind']}: parts " + "; ".join(f"{c['label']} {c['t'][:5]}" for c in m["chapters"]))
        if m["motions"]:
            print(f"  {m['date']} {m['kind']}: {len(m['motions'])} line(s) about motions and votes")
    if stale:
        print(f"  The AI summary for {', '.join(stale)} no longer matches the transcript and was left off; "
              f"run: python -m pipeline.transcripts insights {ld} --yes")
    print(f"  Hearing appearances indexed for {n_people} legislator(s), official(s) and organization(s).")
    print(f"Wrote {out_dir / f'LD{ld}.json'}: {len(meetings)} meeting(s), {shown} lines. "
          f"Commit site/data/transcripts and site/index.html, then push to publish.")


# ---------------------------------------------------------------- CLI
def main(argv):
    if len(argv) < 2 or not argv[1].isdigit():
        sys.exit(__doc__)
    cmd, ld, yes = argv[0], int(argv[1]), "--yes" in argv
    steps = {"find": lambda: find(ld), "audio": lambda: audio(ld), "transcribe": lambda: transcribe(ld, yes),
             "locate": lambda: locate(ld, yes), "name": lambda: name(ld, yes), "review": lambda: review(ld),
             "score": lambda: score(ld), "publish": lambda: publish(ld), "insights": lambda: insights(ld, yes)}
    if cmd == "all":
        # Without --yes this stops after printing the transcription estimate.
        for s in ["find", "audio", "transcribe", "locate", "name", "review"]:
            print(f"\n=== {s} ===")
            steps[s]()
            if s == "transcribe" and not yes:
                return
        return
    if cmd not in steps:
        sys.exit(__doc__)
    steps[cmd]()

if __name__ == "__main__":
    main(sys.argv[1:])
