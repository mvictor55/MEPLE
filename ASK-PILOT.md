# Ask about a bill (pilot, open to everyone)

**Piney the Elder**, a pine tree in the corner of every bill page, opens a panel beside whatever you're reading.
Anyone can type a question about the bill, or press **Brief me on this bill**, and Claude answers from MEPLE's
own records: the Legislature's record, written testimony, the testimony synthesis (where there is one),
lobbying disclosures and hearing transcripts. Every statement in an answer carries a link to the letter,
transcript line or record it came from, and the panel stays open while you follow one.

Piney is a name and a picture on the page. The panel says plainly that answers are written by AI (Claude), and
Claude is told to answer in a plain, neutral voice, not in character.

## How it works

- `netlify/functions/ask/` is a small server function. Netlify deploys it with the site at `/api/ask`. It holds
  the model key; the key never reaches a visitor's browser.
- For each question the function reads the bill's files from the site, picks the letters and hearing passages
  that best match the question (taking from each position in turn so one side can't crowd out the other), and
  sends those to Claude with instructions to cite everything, stay balanced and say when the records don't answer.
- Claude is reached through AssemblyAI's LLM Gateway with the same key as the transcripts, so it draws on the
  same AssemblyAI balance. A question about LD 676 sends about 27,000 tokens: roughly 12 to 15 cents with
  Claude Opus 5.5, less when the gateway's prompt caching applies.
- MEPLE stores a count of questions and tokens per visitor per day. It does not store questions or answers, and
  it does not store network addresses (visitors are counted by a fingerprint that changes every day).
  AssemblyAI and the model provider handle the question text under AssemblyAI's terms; the page tells people so.
- If the function isn't deployed or the key isn't set, Piney simply doesn't appear.

## What limits spending

1. **Each visitor: 5 questions a day** (`ASK_DAILY_PER_VISITOR`). Visitors are told apart by network address,
   so someone determined can get more by switching networks. The next limit is the one that holds.
2. **Everyone together: 150 questions a day** (`ASK_DAILY_TOTAL`). At 12 to 20 cents a question that is at
   most about $20 to $30 a day. Lower it to 50 for about $7 to $10 a day.
3. **The AssemblyAI balance, with auto-pay off.** When the balance reaches zero AssemblyAI pauses the account
   until someone tops it up. That also pauses transcription, for MEPLE and for MAPLE, since it is MAPLE's
   account. Keep auto-pay off, and set a balance alert in AssemblyAI (Workspace > Settings > Alerts).
4. Questions are counted before Claude is called, and requests that don't come from MEPLE's own pages are refused.

## One-time setup in Netlify

Project configuration > Environment variables. Add one:

- `ASSEMBLYAI_API_KEY`: the same key that is in your `.env` file. Paste it there yourself; mark it secret.

Then push (or "Trigger deploy") so the function picks the setting up. To switch Ask off again, delete the
variable and redeploy.

## Access keys (optional)

A key gives one person their own, higher daily limit, separate from the visitor limit. From `C:\Users\matth\MEPLE`:

```
.venv\Scripts\python -m pipeline.access_key "Rep. Dan Sayre" --daily 40
.venv\Scripts\python -m pipeline.access_key --list
.venv\Scripts\python -m pipeline.access_key --remove "Rep. Dan Sayre"
```

Each run prints (1) a private link for that person and (2) the value to paste into Netlify as
`MEPLE_ACCESS_KEYS`; redeploy afterwards. Netlify holds only a fingerprint of each key, and the list of names
stays on your PC in `access_keys.local.json`, which git ignores. Keyed questions still count toward the
150-a-day total.

## Optional settings

- `ASK_MODEL` (default `claude-opus-5-5`). Opus has the highest per-minute limit on this AssemblyAI account;
  the Sonnet models' limit is lower than one question needs.
- `ASK_DAILY_TOTAL` (default 150) and `ASK_DAILY_PER_VISITOR` (default 5).
- `ASK_PROMPT_CACHE=0` turns off prompt caching.

## Known limits

- **About three questions a minute, for everyone together**, because of the account's per-minute token limit.
  A fourth gets "Claude is busy right now."
- **Answers must finish within 50 seconds.** Netlify ends a function at 60. A brief on a bill with a great deal
  of testimony may time out; the page says so and a narrower question works.
- **Bills with hundreds of letters**: Claude reads the best-matching 20 to 35 letters, not all of them, and the
  answer says how many it read. Counts of positions come from MEPLE's data, not from Claude.
- Not tested against the live model from the build environment (it can't reach AssemblyAI). The function was
  tested end to end against a stand-in; the first real question is the real test.

## Trying another model

Piney's model is three settings in Netlify: `ASK_GATEWAY_URL` (any OpenAI-style chat endpoint), `ASK_MODEL`, and
`ASK_MODEL_IDENTITY` (what the model says it is if asked; set it whenever the model isn't Claude). The key for the
endpoint goes in `ASSEMBLYAI_API_KEY`.

Before switching, compare the candidate with what Piney uses today:

```
.venv\Scripts\python -m pipeline.model_compare models       # what each service offers
.venv\Scripts\python -m pipeline.model_compare run          # what would run, and the rough cost
.venv\Scripts\python -m pipeline.model_compare run --yes
start pipeline\raw\compare\report.html
```

Every model gets exactly what Piney sends for ten questions on LD 676, and each answer is checked for sources
that don't exist, statements with no source, quotes that aren't in the records and figures that aren't in the
records. `report --blind` hides the model names. The models are listed in `pipeline/compare/contenders.json`;
Public AI's models need `PUBLICAI_API_KEY=...` in `.env`. The questions and records are in
`pipeline/compare/cases.json`, rebuilt with `node pipeline/compare/make_cases.mjs` when the data or Piney's
prompt changes.

## Trial: SEA-LION v5 on Public AI (added 17 Dec 2026)

In the December comparison, SEA-LION v5 397B (an open model from AI Singapore, served by Public AI) was the first
open model on public compute to hold up against Claude: ten of ten answered, no invented sources, about 10
seconds an answer, at roughly a twelfth of Claude's cost. That was ten questions on one bill, so the next step is
a trial on the live site, not a switch.

Two settings in Netlify turn the trial on:

- `PUBLICAI_API_KEY`: a Public AI key made for the live site (platform.publicai.co > Account > API Keys).
- `ASK_TRIAL_MODEL`: `sea-lion`

Netlify applies settings at the next deploy, so after changing either one use Deploys > Trigger deploy.

While the trial is on:

- Each question goes to SEA-LION v5 first. If it fails, returns nothing, or hasn't answered in 22 seconds, Claude
  answers instead, inside the same 50-second limit. Visitors never see the failure.
- Every answer says which model wrote it, and "How this works" in the panel names both models and both services.
- `https://me-ple.netlify.app/api/ask` shows which model is active and, under `today`, how many answers each model
  wrote and how many times Claude had to step in.
- Netlify's function log has one line per answer with the model, the seconds, and the reason for any fallback.
  It never contains the question.

To go back to Claude alone, delete `ASK_TRIAL_MODEL` (or empty it) and trigger a deploy. If the Public AI key
expires or its credit runs out, questions fall back to Claude on their own.
