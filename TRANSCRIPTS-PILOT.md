# Transcript pilot: LD 676

The question this pilot answers: **how accurately can MEPLE name who is speaking
in a committee video?** Transcribing is cheap and reliable; putting the right
name on each speaker is the hard part, and a wrong name puts words in a
legislator's mouth. So the pilot transcribes LD 676's hearing and work sessions,
has Claude name the speakers from what is said on the recording, and gives you a
sheet to check those names against the video.

Nothing here is published. Output stays in `pipeline/raw/transcripts/`
(gitignored).

## What it covers

LD 676 (Transportation) was heard on April 4, 2025 and worked on April 15 and
April 17, 2025. The Legislature keeps one recording per room per sitting, so the
pilot pulls three recordings, about 14 hours in all:

| Date | Recording | Length | What LD 676 is part of |
|---|---|---|---|
| 2025-04-04 | 26278 | 5.9 h | public hearing (with LD 956) |
| 2025-04-15 | 26361 | 4.1 h | work session (tabled) |
| 2025-04-17 | 26386 | 4.1 h | work session (voted Ought Not to Pass; LD 676 isn't on the posted agenda) |

Expected cost: about **$4** to transcribe all 14 hours (AssemblyAI, $0.28 an
hour with speaker labels and name hints), plus about **$1–2** of Claude to find
LD 676 in each recording and name the speakers. Each paid step prints its own
estimate and waits for `--yes`.

## Setup (once, on your PC)

1. Install ffmpeg: `winget install Gyan.FFmpeg`, then open a new terminal.
2. Copy the AssemblyAI key for MEPLE. MAPLE's account (admin@mapletestimony.org)
   has a **MEPLE** project (made Dec 11, 2026) with one key, "MEPLE transcript
   pipeline": API Keys page, choose MEPLE in the Project menu, then the copy
   button beside the key. MEPLE's spending shows separately on the Cost page
   ("By project"), and the key can be revoked without touching MAPLE's "Default
   API Key". The balance was $218.26 on Dec 11, 2026 with autopay off, which
   covers the pilot many times over but not a whole session's backfill.
3. Add it to `.env` next to the keys already there:
   ```
   ASSEMBLYAI_API_KEY=...
   ```
   The Claude steps (`locate`, `name`) use `ANTHROPIC_API_KEY` if `.env` has
   one. Without it they reach Claude Opus 5.5 through AssemblyAI's LLM Gateway
   using the same AssemblyAI key, billed to the AssemblyAI balance, so no second
   account is needed. The gateway allows Opus 5.5 90,000 tokens a minute (its
   Sonnet models only 20,000, less than one hearing transcript); the steps pace
   themselves under that and split long transcripts into parts.

Transcription asks AssemblyAI for between 10 and 60 speakers per recording.
Without that range, the 6-hour LD 676 hearing came back with only 2 speaker
labels. Long stretches are also cut at pauses before naming, so a change of
speaker the labels missed can still be caught from what is said.

## Run it

```
python -m pipeline.transcripts find 676              # free: lists the three recordings
python -m pipeline.transcripts audio 676             # free: pulls audio, ~85 MB per 6 hours
python -m pipeline.transcripts transcribe 676 --yes  # ~$4, takes a while; safe to re-run
python -m pipeline.transcripts locate 676 --yes      # Claude finds LD 676 in each recording
python -m pipeline.transcripts name 676 --yes        # Claude names each speaker turn
python -m pipeline.transcripts review 676            # writes the review sheet
```

Or all at once: `python -m pipeline.transcripts all 676 --yes`.

## Check the names

Open `pipeline/raw/transcripts/LD676/review.csv` in Excel. Each row is one
speaker turn, with the name Claude gave (or none), how it knew
(`self-introduced`, `introduced by chair`, `addressed by name`, `context`), a
confidence, and a `video` link that opens the Legislature's player five seconds
before the turn starts.

Check the 60 rows marked `check_first` (more if you have time). For each one,
put `Y` or `N` in `correct`, and the right name in `actual_name` when the name is
wrong or missing. Then:

```
python -m pipeline.transcripts score 676
```

It reports how often a given name was right, broken down by how Claude knew and
by confidence, and how many unnamed turns could have been named.

## Put it on the bill page

```
python -m pipeline.transcripts publish 676
```

This writes `site/data/transcripts/LD676.json` with only the stretches about
the bill, and the bill page shows a **Transcripts** tab. Commit `site/index.html`
and `site/data/transcripts`, then push; Netlify publishes the push.

**Which names are shown.** A name appears only when Claude was fairly sure of it
*and* it matches a legislator, an official's profile, or written testimony filed
on the bill (or a bill heard with it). Everyone else appears by role
("Testifier", "Committee member"). The publish step prints the names it held
back; those are also the likeliest to be wrong.

**What else the page builds from the transcript.**
- *Who spoke*: speakers grouped as committee, sponsors, then by the part of the
  hearing they spoke in, with approximate minutes. Selecting one filters the
  transcript.
- *Parts of the hearing*: taken from the chair's own announcements ("we will move
  into opposition"). If a chair words things differently and no parts are found,
  the page simply leaves them out.
- *What the committee decided* (work sessions): the Legislature's record of the
  committee's action that day, then the sentences in the room that mention a
  motion, a second, tabling or a vote.

## AI summary and key moments

```
python -m pipeline.transcripts insights 676          # prints the cost estimate (about $0.40 for LD 676)
python -m pipeline.transcripts insights 676 --yes    # runs it, then publishes
```

One Claude call per meeting adds three things to the Transcripts tab:
- **Summary**: the main points from the sponsor, each side and the committee, each linked to its lines.
- **In the room and in writing**: which arguments from the written-testimony synthesis were also made aloud,
  which were not, and what was raised only in the room. (Needs a synthesis for the bill.)
- **Key moments**: quotes grouped by theme, with a note when a theme has quotes from one side only. "Copy
  quote" appears only for legislators, officials and people who spoke for an organization.

Everything Claude returns is checked before it is shown: a point whose line numbers don't exist is dropped, and
a quote that isn't word for word in the transcript line is dropped. If the transcript changes afterwards (a
correction that renames a speaker, say), the summary is left off until you run `insights` again.

Publishing also writes `site/data/transcripts/speakers.json`, which puts an **In hearings** tab on legislators'
pages and an **At hearings** panel on officials' and organizations' "Who testified" profiles.

## Hearings page and search

`#/hearings` lists every transcribed meeting and searches what was said across all of them (words, names, or a
"phrase in quotes"), filtered by committee or by hearing/work session. Each result opens that line in the full
transcript. Committee pages list their own transcribed meetings. Both read `site/data/transcripts/index.json`,
which `publish` keeps up to date.

The search runs in the visitor's browser by loading each bill's transcript file. That is fine for a few dozen
bills. Past that it will get slow to load, and search should move to the backend when MEPLE has one.

The page isn't in the top navigation yet. It is linked from each bill's Transcripts tab, committee pages and
legislators' In hearings tab.

## Corrections

Every line has **Suggest a fix**. Suggestions arrive as Netlify form submissions
named `transcript-correction` (Netlify: Forms). Two one-time steps in Netlify:
1. Forms → **Enable form detection**, then push (detection starts with the next deploy).
2. Forms → form notifications → add an email notification for `transcript-correction`.

To apply a fix, add it to `pipeline/transcript_corrections.json` and publish again:
- `rename`: a wrong speaker label, `{"Mark Wiggley": "Mark Wakely"}`
- `role_only`: someone who asked to be shown by role, `["Frank Day"]`
- `text`: wrong words, `[["Senator Fearing", "Senator Farrin"]]`, each checked
  against the video or the roster first

The fixes are reapplied every time `publish` runs, so they survive a re-run.

## What the score should decide

A suggested bar, for you to set:

- Names given are right at least 95% of the time: show names on transcripts,
  labeled as machine-generated, with a way to report errors.
- Right less often overall, but reliable for `self-introduced` and
  `introduced by chair`: show only those names and label everyone else by role
  ("Committee member", "Testifier").
- Not reliable: show roles only.

## What is verified and what isn't

- Verified on 2026-12-11 by reading the live pages: the calendar service's
  meeting list and LD numbers; the player embedding each recording's stream
  address and start and end times; recordings filed under the first event of a
  sitting; `mediaStartTime` opening the player at that moment. The `find` step
  was run against the live calendar.
- Checked against AssemblyAI's docs on 2026-12-11: the upload, submit and poll
  calls; `speech_models` (a list; the singular `speech_model` is deprecated);
  `speaker_labels`; `keyterms_prompt` (up to 1,000 terms, 6 words each); and
  utterance times in milliseconds. The model is named explicitly
  (`assemblyai-stt-3-7`) because accounts that default to Universal-2, as
  MAPLE's does, are not moved to the new model automatically.
- Audio: Python downloads the video pieces (it checks the host's certificate
  properly; the Windows ffmpeg build couldn't) and pipes them to ffmpeg, which
  keeps only the sound. Tested against a stand-in stream, not yet against the
  Legislature's host.
- Not tested: the AssemblyAI calls themselves (the cloud workspace where this
  was written can't reach AssemblyAI). If AssemblyAI refuses the name hints, the
  step resubmits without them.

## After the pilot

- **133rd session, going forward:** run `find` and `transcribe` for each bill
  after its hearing. A recording covers every bill heard that sitting, and it is
  transcribed once and reused.
- **Backfill of the 50 synthesis bills:** loop over them (PowerShell:
  `foreach ($ld in 676,1822,1840) { python -m pipeline.transcripts find $ld }`).
  `find` is free and prints the hours, so it gives the cost before anything is
  paid.
- Before either one: transcripts for a whole session come to as much as roughly
  300 MB of text (about 5,600 scheduled hours of committee video in the 132nd),
  which doesn't belong in git, so they wait on the backend's storage
  decision. Pulling thousands of hours from the Legislature's video host should
  also wait until we've asked the Legislature.
