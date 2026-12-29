# MEPLE for legislators

An early test site for Maine legislators, built on [MEPLE](https://me-ple.netlify.app)'s record of the 132nd Legislature (2025–26).

- **Before you file**: a legislator's own bills that didn't pass, how each one ended, a list to bring back, and a search of all 2,245 bills.
- **Brief me on a bill**: the bill's record, then a short AI briefing from Piney with a source on each statement.

There is no sign-in. A legislator picks their name; their list and notes stay in their own browser.

## How it is put together

- `site/` is what Netlify serves. `site/index.html` is MEPLE's own page with the office added (`office.js`, `office.css`).
- Bill records are not copied here. `netlify.toml` passes every `/data/` request through to MEPLE.
- `site/office/ends.json` and `summaries.json` are made by `build.py` from MEPLE's data: one plain sentence on how each bill ended, and each bill's official summary for the search.
- `netlify/functions/ask` is MEPLE's Piney function with three changes, all made by `build.py`: it reads records from MEPLE, it reads vote counts correctly (`yea`/`nay`), and it checks each quoted passage against what the model was sent.

## Settings (Netlify: Site configuration > Environment variables)

- `ASSEMBLYAI_API_KEY`: needed for briefings. Without it the rest of the site works and briefings say they are not switched on.
- Optional, same as MEPLE: `ASK_DAILY_PER_VISITOR` (default 5), `ASK_DAILY_TOTAL` (default 150), `MEPLE_ACCESS_KEYS`, `ASK_MODEL`.

## Rebuilding

With MEPLE's `main` checked out beside this folder as `../meple`: `python3 build.py`. Edit `src/`, never `site/office.js` or the function.
To try it locally with a stand-in model: `npm install`, `node dev/serve.mjs`, then `python3 dev/test.py`.
