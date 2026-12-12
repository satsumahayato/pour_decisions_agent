# Pour Decisions Agent

**Make good ones about your NYC liquor license.**

Built at the Claude Community x Tavily Build Day, New York, December 12, 2026. Track: City Hall Decoded.

**Team:** Hidefusa Okabe · Nathaniel Norman · Tony Tang

## The problem

A restaurant, bar or café owner in New York City who wants to serve drinks faces a maze: the license comes from the New York State Liquor Authority (SLA), the local community board must be notified, and the city has its own permits. Which forms do you need, where do you get them, where do you submit them, in what order, and how long does each step take? The answers are spread across many government pages, and the rules change.

## What it does

The owner answers a few intake questions on a web page. An agent built on Claude asks any follow-up questions it needs, looks up the current rules on official government sites with Tavily, and returns a step-by-step plan:

- each step's **agency**, **form** (with a link), **where to submit it** and **turnaround time**
- an **official source link for every step**
- a **timeline** of the steps in order
- a **Monitor** check that flags when an official page in the plan has changed

## How it works

```
Intake form ──► POST /chat ──► Claude (Sonnet 5.5, tool use)
                                 │
                                 ├─ ask_followup ─────► follow-up questions back to the owner
                                 ├─ tavily_research ──► Tavily Research: map the forms and steps
                                 ├─ tavily_search ────► Tavily Search: official sites only
                                 ├─ tavily_extract ───► Tavily Extract: read official pages
                                 └─ submit_plan ──────► plan + Monitor check ──► timeline view
```

| Piece | What it does |
| --- | --- |
| **Claude API** (`claude-sonnet-5-5`) | Decides what to ask and what to look up, orders the steps and writes the plan |
| **Tavily Research** | One research pass at the start to map which forms and steps apply. Treated as a map, not proof: every step must then be confirmed on an official page |
| **Tavily Search** | Searches `ny.gov` and `nyc.gov` sites only (`search_depth="advanced"`) |
| **Tavily Extract** | Reads the full text of official pages, such as form and fee pages |
| **Monitor** | After each plan, fingerprints (sha256) each official page it cites and compares with the saved baseline in `agent/monitor/snapshot.json`; also searches `sla.ny.gov` for updates from the past month. Follows Tavily's monitor pattern, built on Extract and Search |
| **Claude Code** | Used to build the agent, its API and the demo deck |

### Official sources only, enforced in code

The prompt asks Claude to use official sources, and the code makes sure of it:

- searches are limited to `ny.gov` and `nyc.gov` sites, and any other result is dropped before Claude sees it
- page reads of any other site are refused
- any plan step whose source or form link is not official is listed under `warnings`

## Run it

You need [uv](https://docs.astral.sh/uv/), a Claude API key and a Tavily API key.

```bash
uv sync
cp .env.example .env          # add ANTHROPIC_API_KEY and TAVILY_API_KEY
uv run uvicorn agent.server:app --port 8000 --reload
```

Keys in `.env` take priority over keys already set in your terminal. `.env` is ignored by git; never commit it.

Then open http://127.0.0.1:8000/docs to try the API by hand.

To run the agent once without the server, on `agent/sample_intake.json`:

```bash
uv run python -m agent.run_sample      # writes agent/sample_plan.json
```

A plan takes one to two minutes, because the agent researches, searches and reads official pages live.

## API

### `POST /chat`

Request:

```json
{
  "intake": {
    "reason": "new license",
    "borough": "Brooklyn",
    "address": "Park Slope, Brooklyn",
    "business_type": "restaurant",
    "license_type": "beer, wine and liquor (full bar)",
    "opening_date": "2027-04-01"
  },
  "messages": []
}
```

The `intake` keys are flexible: the agent reads whatever is there. `messages` holds the conversation so far, as `{"role": "assistant" | "user", "content": "..."}`.

Response, one of:

- `{"type": "questions", "questions": ["..."]}`: show them, then call `/chat` again with the same `intake` and the questions and answers added to `messages`. At most 2 rounds of questions.
- `{"type": "plan", "summary": "...", "steps": [...], "warnings": [...], "monitor": {...}}`, where each step has `order`, `title`, `agency`, `form_name`, `form_url` (may be empty), `submit_to`, `turnaround` (free text, or `"not stated"`) and `source_url`.
- `{"type": "error", "message": "..."}`

### `POST /monitor`

Re-checks every page in the saved baseline and reports which ones `changed`, which are `unchanged`, and recent State Liquor Authority updates. Run a plan first to create the baseline.

### `GET /health`

Returns `{"ok": true, ...}` when the server is up.

## Project layout

```
agent/
  server.py           the agent and the API (FastAPI)
  run_sample.py       runs the agent once on sample_intake.json
  sample_intake.json  a sample owner: new full-bar restaurant license in Park Slope, Brooklyn
  sample_plan.json    output of a sample run
  monitor/            Monitor baseline (snapshot.json), created by the first plan
STARTER_README.md     the README of the Tavily hackathon starter this project is built on
```

## Limits

- **Not legal advice.** The plan points to official sources; check them, and talk to the State Liquor Authority or a licensing professional before you file.
- Fees, review times and forms are quoted from official pages at the time of the run and can change. Where official sources disagree (for example, older and newer guidance on when to notify the community board), the plan's summary says so.
- New York City only, and liquor licenses only, for now.

## What's next

- Email or text alerts when Monitor finds a changed requirement
- More licenses and permits, such as a food truck permit
- Plans in the languages New York's business owners speak

## Credits

Built on the [Tavily hackathon starter](https://github.com/lakshyaag-tavily/tavily-hackathon-starter) (see `LICENSE`). Uses the [Claude API](https://docs.anthropic.com/) and [Tavily](https://tavily.com).
