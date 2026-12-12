"""Pour Decisions Agent: a liquor license guide for New York City restaurants.

Claude talks with the owner, searches OFFICIAL government sites only (ny.gov and
nyc.gov, enforced in code), and returns a step-by-step plan.

Run the API:
    uv run uvicorn agent.server:app --port 8000 --reload

POST /chat
    request:  {"intake": {...}, "answers": {...}, "history": [{"id", "question", "answer"}]}
              (the front end's format; the older {"intake", "messages": [{role, content}]} also works)
    response: {"type": "follow_up", "questions": [{"id", "question", "reason", "options"}]}
          or  {"type": "plan", "summary", "steps": [...], "warnings": [...], "monitor": {...}}
              each step may carry "track" (state | community_board | city) and "depends_on" (orders)
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from anthropic import Anthropic
from dotenv import find_dotenv, load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from tavily import TavilyClient

# override=True: the keys in .env win over keys already set in the terminal.
load_dotenv(find_dotenv(), override=True)

MODEL = "claude-sonnet-5-5"
MAX_TURNS = 12  # model calls per /chat request
MAX_FOLLOWUP_ROUNDS = 2  # after this many rounds of questions, the agent must answer
PAGE_CHARS = 8000  # characters kept from each extracted page
RESEARCH_TIMEOUT = 120  # seconds to wait for a Tavily research task
RESEARCH_CHARS = 6000  # characters of the research report passed to Claude
MONITOR_DIR = Path(__file__).parent / "monitor"  # Tavily monitor baseline (snapshot.json)

# Official government domains. A host counts if it is one of these or a subdomain.
OFFICIAL_DOMAINS = ("ny.gov", "nyc.gov")
# Passed to Tavily as include_domains; results are also filtered afterwards.
SEARCH_DOMAINS = ["sla.ny.gov", "ny.gov", "nyc.gov", "www.nyc.gov", "www1.nyc.gov"]


def is_official(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in OFFICIAL_DOMAINS)


SYSTEM_PROMPT = """You are Pour Decisions Agent. You help a New York City restaurant, bar or café owner \
understand how to get a liquor license: which agencies are involved, which forms to file, where to submit \
them, in what order, and how long each step takes.

Today is {today}.

Rules:
- Start with ONE call to tavily_research: a broad Tavily research pass on which forms and steps a \
business like this needs for a liquor license in New York City. Treat its report as a map, not as proof: \
it may cite non-official sites. Confirm every step you keep with tavily_search or tavily_extract on an \
official page before you put it in the plan.
- Use only facts you found with tavily_search or tavily_extract. Those tools only reach official \
government sites (ny.gov and nyc.gov). Never use your own memory for a requirement, form, fee or time.
- Read the key pages with tavily_extract before you rely on them, especially form pages.
- If you need information from the owner to choose the right path (for example new license vs renewal, \
beer and wine vs full liquor, borough or community board, opening date), call ask_followup with at most \
3 short, plain-language questions. Ask only what changes the plan.
- The intake may include "answers" (for example premises control, purchase type, what is changing) and \
answers to earlier follow-up questions. Use them; do not ask again for something already answered.
- When you know enough, call submit_plan. Every step needs a source_url: the official page that states it.
- For each step set track ("state" for New York State agencies, "community_board", or "city" for New York \
City agencies) and depends_on: the order numbers of steps that must be done first ([] if none). Steps with \
no unfinished dependencies can run at the same time.
- form_url must be a link you actually found to the form or its page. If a step has no form, use "".
- turnaround: copy it from an official page. If no official page states it, write "not stated".
- Keep step titles short and the summary to 2 or 3 plain sentences. Steps are in the order the owner \
should do them.
- Note where official sources disagree (for example older and newer guidance) in the summary.
"""

TOOLS = [
    {
        "name": "tavily_search",
        "description": "Search official New York State and New York City government websites (ny.gov, nyc.gov).",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Focused search-engine query."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "tavily_extract",
        "description": "Read the full text of official government pages (ny.gov or nyc.gov URLs only).",
        "input_schema": {
            "type": "object",
            "properties": {
                "urls": {"type": "array", "items": {"type": "string"}, "description": "Up to 5 URLs."},
            },
            "required": ["urls"],
        },
    },
    {
        "name": "tavily_research",
        "description": (
            "Tavily Research: a multi-source research pass that returns a cited report. Use once, at the "
            "start, to map which forms and steps are required. Confirm findings on official pages."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "The research question, with the business details."},
            },
            "required": ["question"],
        },
    },
    {
        "name": "ask_followup",
        "description": "Ask the owner up to 3 short questions when their answers would change the plan.",
        "input_schema": {
            "type": "object",
            "properties": {
                "questions": {
                    "type": "array",
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "properties": {
                            "question": {"type": "string", "description": "Short, plain-language question."},
                            "reason": {"type": "string", "description": "One short line: why it matters."},
                            "options": {"type": "array", "items": {"type": "string"},
                                        "description": "2 to 4 short answer choices, include 'Not sure'. "
                                                       "Empty for a free-text answer."},
                        },
                        "required": ["question"],
                    },
                },
            },
            "required": ["questions"],
        },
    },
    {
        "name": "submit_plan",
        "description": "Return the final step-by-step plan to the owner.",
        "input_schema": {
            "type": "object",
            "properties": {
                "summary": {"type": "string"},
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "order": {"type": "integer"},
                            "title": {"type": "string"},
                            "agency": {"type": "string"},
                            "form_name": {"type": "string"},
                            "form_url": {"type": "string"},
                            "submit_to": {"type": "string"},
                            "turnaround": {"type": "string"},
                            "source_url": {"type": "string"},
                            "track": {"type": "string", "enum": ["state", "community_board", "city"]},
                            "depends_on": {"type": "array", "items": {"type": "integer"}},
                        },
                        "required": ["order", "title", "agency", "form_name", "form_url",
                                     "submit_to", "turnaround", "source_url"],
                    },
                },
            },
            "required": ["summary", "steps"],
        },
    },
]


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def tavily_search(tv: TavilyClient, query: str) -> dict:
    res = tv.search(query=query, search_depth="advanced", max_results=8, include_domains=SEARCH_DOMAINS)
    kept = [
        {"url": r["url"], "title": r.get("title", ""), "content": r.get("content", "")}
        for r in res.get("results", [])
        if is_official(r.get("url", ""))
    ]
    dropped = len(res.get("results", [])) - len(kept)
    log(f"  ← search kept {len(kept)} official results" + (f", dropped {dropped}" if dropped else ""))
    return {"results": kept}


def tavily_extract(tv: TavilyClient, urls: list[str]) -> dict:
    official = [u for u in urls if is_official(u)][:5]
    refused = [u for u in urls if not is_official(u)]
    out: dict = {"results": [], "refused_not_official": refused}
    if official:
        res = tv.extract(urls=official)
        for r in res.get("results", []):
            out["results"].append({"url": r["url"], "content": (r.get("raw_content") or "")[:PAGE_CHARS]})
        out["failed"] = [f.get("url") for f in res.get("failed_results", [])]
    log(f"  ← extract read {len(out['results'])} page(s)" + (f", refused {len(refused)}" if refused else ""))
    return out


def tavily_research(tv: TavilyClient, question: str) -> dict:
    """Tavily Research API: start a task, poll until it finishes, return the report and its sources."""
    prompt = (
        question.strip()
        + " Focus on official New York State Liquor Authority (sla.ny.gov) and New York City government "
        "(nyc.gov) sources, and list each required form and step in order."
    )
    started = time.time()
    task = tv.research(input=prompt, model="mini")
    request_id = task.get("request_id")
    res = task
    while res.get("status") not in ("completed", "failed"):
        if time.time() - started > RESEARCH_TIMEOUT:
            log("  ← research timed out")
            return {"error": f"Research did not finish within {RESEARCH_TIMEOUT}s; use tavily_search instead."}
        time.sleep(3)
        res = tv.get_research(request_id)
    if res.get("status") == "failed":
        return {"error": res.get("error", "Research failed.")}
    sources = []
    for src in res.get("sources") or []:
        url = src.get("url", "") if isinstance(src, dict) else str(src)
        title = src.get("title", "") if isinstance(src, dict) else ""
        sources.append({"url": url, "title": title, "official": is_official(url)})
    content = res.get("content", "")
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False)
    official = sum(1 for x in sources if x["official"])
    log(f"  ← research done in {time.time() - started:.0f}s: {len(sources)} sources, {official} official")
    return {"report": content[:RESEARCH_CHARS], "sources": sources,
            "note": "Sources marked official=false are not ny.gov or nyc.gov: confirm before use."}


def run_monitor(tv: TavilyClient, urls: list[str]) -> dict:
    """Tavily Monitor (extract kind): hash each official page and compare with the saved baseline.

    A changed hash means the page's requirements, forms or wording changed since the last run.
    Also runs a recency search on the State Liquor Authority site for updates in the past month.
    """
    MONITOR_DIR.mkdir(exist_ok=True)
    snap_path = MONITOR_DIR / "snapshot.json"
    old = json.loads(snap_path.read_text()) if snap_path.exists() else {"pages": []}
    old_hash = {p["url"]: p["sha256"] for p in old.get("pages", [])}

    watch = list(dict.fromkeys(u for u in urls if u and is_official(u)))[:10]
    pages = {p["url"]: p for p in old.get("pages", [])}  # keep pages not re-checked this run
    changed, new, unchanged = [], [], 0
    if watch:
        res = tv.extract(urls=watch)
        for r in res.get("results", []):
            text = r.get("raw_content") or ""
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            url = r["url"]
            if url not in old_hash:
                new.append(url)
            elif old_hash[url] != digest:
                changed.append({"url": url, "excerpt": " ".join(text.split())[:300]})
            else:
                unchanged += 1
            pages[url] = {"url": url, "sha256": digest, "excerpt": " ".join(text.split())[:300]}

    recent = []
    try:
        sr = tv.search(query="State Liquor Authority license application rule change",
                       include_domains=["sla.ny.gov"], time_range="month", max_results=5)
        recent = [{"url": r["url"], "title": r.get("title", "")}
                  for r in sr.get("results", []) if is_official(r.get("url", ""))]
    except Exception as exc:
        log(f"  ! monitor search failed: {exc}")

    checked_at = time.strftime("%Y-%m-%d %H:%M")
    snap_path.write_text(json.dumps({"ran_at": checked_at, "kind": "extract",
                                     "pages": list(pages.values())}, indent=2, ensure_ascii=False))
    log(f"  ← monitor: {len(changed)} changed, {len(new)} new baseline, {unchanged} unchanged, "
        f"{len(recent)} recent SLA updates")
    return {"checked_at": checked_at, "previous_run": old.get("ran_at"),
            "changed": changed, "new_baseline": new, "unchanged": unchanged, "recent_sla_updates": recent}


def history_rounds(history: list[dict]) -> dict[str, list[dict]]:
    """Group the front end's follow-up history by round (ids look like r1_q2)."""
    rounds: dict[str, list[dict]] = {}
    for h in history or []:
        rid = str(h.get("id", "")).split("_")[0] or "r1"
        rounds.setdefault(rid, []).append(h)
    return rounds


def build_messages(intake: dict, answers: dict, history: list[dict], messages: list[dict]) -> list[dict]:
    first = "Here is my situation, from the intake form:\n" + json.dumps(intake, indent=2, ensure_ascii=False)
    if answers:
        first += "\nMore answers from the intake:\n" + json.dumps(answers, indent=2, ensure_ascii=False)
    first += "\nPlease help me with my liquor license."
    msgs: list[dict] = [{"role": "user", "content": first}]

    def add(role: str, text: str) -> None:
        text = str(text or "").strip()
        if not text:
            return
        if msgs[-1]["role"] == role and isinstance(msgs[-1]["content"], str):
            msgs[-1]["content"] += "\n\n" + text  # keep roles alternating
        else:
            msgs.append({"role": role, "content": text})

    for items in history_rounds(history).values():  # front end format
        add("assistant", "\n".join(str(h.get("question", "")) for h in items))
        add("user", "\n".join(f"{h.get('question', '')} -> {h.get('answer', '')}" for h in items))
    for m in messages or []:  # older format
        add("assistant" if m.get("role") == "assistant" else "user", m.get("content", ""))
    if msgs[-1]["role"] == "assistant":
        msgs.append({"role": "user", "content": "Please continue."})
    return msgs


def check_plan(plan: dict) -> list[str]:
    warnings = []
    for s in plan.get("steps", []):
        if not is_official(s.get("source_url", "")):
            warnings.append(f"Step {s.get('order')}: source is not an official ny.gov or nyc.gov page.")
        if s.get("form_url") and not is_official(s["form_url"]):
            warnings.append(f"Step {s.get('order')}: form link is not on an official site.")
    return warnings


def run_agent(intake: dict, history: list[dict] | None = None, answers: dict | None = None,
              messages: list[dict] | None = None) -> dict:
    history, answers, old = history or [], answers or {}, messages or []
    client = Anthropic()
    tv = TavilyClient()
    rounds_asked = len(history_rounds(history)) + sum(1 for m in old if m.get("role") == "assistant")
    tools = [t for t in TOOLS if not (t["name"] == "ask_followup" and rounds_asked >= MAX_FOLLOWUP_ROUNDS)]
    messages = build_messages(intake, answers, history, old)
    system = SYSTEM_PROMPT.format(today=time.strftime("%Y-%m-%d"))

    for turn in range(MAX_TURNS):
        last = turn == MAX_TURNS - 1
        resp = client.messages.create(
            model=MODEL,
            max_tokens=8000,
            system=system,
            tools=tools,
            tool_choice={"type": "tool", "name": "submit_plan"} if last else {"type": "auto"},
            messages=messages,
        )
        messages.append({"role": "assistant", "content": resp.content})
        uses = [b for b in resp.content if b.type == "tool_use"]

        if not uses:  # Claude answered in prose: push it to finish with a tool
            messages.append({"role": "user", "content": "Please finish by calling submit_plan or ask_followup."})
            continue

        results = []
        for b in uses:
            log(f"→ {b.name} {json.dumps(b.input, ensure_ascii=False)[:160]}")
            if b.name == "submit_plan":
                plan = {"type": "plan", "summary": b.input.get("summary", ""),
                        "steps": sorted(b.input.get("steps", []), key=lambda s: s.get("order", 0))}
                plan["warnings"] = check_plan(plan)
                try:  # Tavily Monitor: have the plan's official pages changed since the last check?
                    urls = [u for st in plan["steps"] for u in (st.get("source_url"), st.get("form_url"))]
                    plan["monitor"] = run_monitor(tv, urls)
                except Exception as exc:
                    log(f"  ! monitor failed: {exc}")
                    plan["monitor"] = {"error": str(exc)}
                return plan
            if b.name == "ask_followup":
                rnd = rounds_asked + 1
                qs = []
                for i, q in enumerate(b.input.get("questions", [])[:3], 1):
                    if isinstance(q, str):
                        q = {"question": q}
                    qs.append({"id": f"r{rnd}_q{i}", "question": q.get("question", ""),
                               "reason": q.get("reason", ""), "options": q.get("options") or []})
                return {"type": "follow_up", "questions": qs}
            try:
                if b.name == "tavily_research":
                    out = tavily_research(tv, b.input["question"])
                elif b.name == "tavily_search":
                    out = tavily_search(tv, b.input["query"])
                elif b.name == "tavily_extract":
                    urls = b.input["urls"]
                    out = tavily_extract(tv, [urls] if isinstance(urls, str) else urls)
                else:
                    out = {"error": f"unknown tool {b.name}"}
            except Exception as exc:  # report the error to Claude and carry on
                out = {"error": str(exc)}
                log(f"  ! {b.name} failed: {exc}")
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(out)})
        messages.append({"role": "user", "content": results})

    return {"type": "error", "message": "The agent ran out of steps before finishing a plan."}


# ---------- HTTP API ----------

app = FastAPI(title="Pour Decisions Agent")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class ChatRequest(BaseModel):
    intake: dict = Field(default_factory=dict)
    answers: dict = Field(default_factory=dict)
    history: list[dict] = Field(default_factory=list)
    messages: list[dict] = Field(default_factory=list)


@app.get("/", include_in_schema=False)
def root():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/docs")


@app.get("/health")
def health() -> dict:
    return {"ok": True, "model": MODEL, "official_domains": list(OFFICIAL_DOMAINS)}


@app.post("/monitor")
def monitor() -> dict:
    """Re-check every page in the saved baseline and report what changed."""
    snap_path = MONITOR_DIR / "snapshot.json"
    if not snap_path.exists():
        return {"type": "error", "message": "No baseline yet: generate a plan first."}
    urls = [p["url"] for p in json.loads(snap_path.read_text()).get("pages", [])]
    try:
        return {"type": "monitor", **run_monitor(TavilyClient(), urls)}
    except Exception as exc:
        return {"type": "error", "message": str(exc)}


KEEPALIVE_SECONDS = 10


def _chat_sync(req: ChatRequest) -> dict:
    try:
        return run_agent(req.intake, history=req.history, answers=req.answers, messages=req.messages)
    except Exception as exc:
        log(f"! /chat failed: {exc}")
        return {"type": "error", "message": str(exc)}


@app.post("/chat")
async def chat(req: ChatRequest) -> StreamingResponse:
    """Run the agent, sending a space every few seconds until the JSON is ready.

    Tunnels and proxies drop requests that stay silent too long (Cloudflare's
    free tunnel at about 100 seconds), and a plan takes about 2 minutes.
    Leading spaces are valid JSON whitespace, so the page's res.json() still works.
    """
    async def body():
        task = asyncio.create_task(asyncio.to_thread(_chat_sync, req))
        while True:
            done, _ = await asyncio.wait({task}, timeout=KEEPALIVE_SECONDS)
            if done:
                break
            yield " "
        yield json.dumps(task.result())

    return StreamingResponse(body(), media_type="application/json")
