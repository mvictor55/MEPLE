# Ask about a bill (pilot, open to everyone)

An **Ask** tab on every bill page. Anyone can type a question about the bill, or press **Brief me on this
bill**, and Claude answers from MEPLE's own records: the Legislature's record, written testimony, the testimony
synthesis (where there is one), lobbying disclosures and hearing transcripts. Every statement in an answer
carries a link to the letter, transcript line or record it came from.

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
- If the function isn't deployed or the key isn't set, the Ask tab simply doesn't appear.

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
