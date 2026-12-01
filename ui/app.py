"""SupplyIQ UI + API (FastAPI). Hosts the orchestrator and Analyst agents and
serves the static UI in ui/static/. Endpoints: /consolidate_stream, /ask_stream,
/summary, /download, /agents (+ non-streaming /consolidate, /ask)."""
from __future__ import annotations

import asyncio
import json
import os
import uuid
import uuid as _uuid
from pathlib import Path

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from agents.analyst.agent import root_agent as analyst_agent
from agents.orchestrator.agent import root_agent as orchestrator_agent
from shared import reports
from shared import run_store as S

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

app = FastAPI(title="SupplyIQ — S&OP ADK fleet")
STATIC = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")
_session_service = InMemorySessionService()
_orchestrator = orchestrator_agent
_runner = Runner(app_name="sop_adk", agent=_orchestrator,
                 session_service=_session_service)


# Analyst chatbot — a tool-using Gemini ADK agent. It calls query_planning_data
# to pull the consolidated run's numbers, then answers the user's question.


_analyst_runner = Runner(app_name="sop_adk_chat", agent=analyst_agent,
                         session_service=_session_service)

LAST_RUN_ID: str | None = None


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/.well-known/agent-card.json", include_in_schema=False)
def orchestrator_card(request: Request):
    """The orchestrator's own agent card (agents/orchestrator/agent_card.json)."""
    card = json.loads((Path(__file__).resolve().parent.parent / "agents" / "orchestrator"
                       / "agent_card.json").read_text(encoding="utf-8"))
    base = str(request.base_url)
    if request.headers.get("x-forwarded-proto") == "https":
        base = base.replace("http://", "https://", 1)
    card["url"] = base
    return JSONResponse(card)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(STATIC / "favicon.svg", media_type="image/svg+xml")


@app.get("/healthz")
def healthz():
    return {"ok": True, "role": "orchestrator"}


@app.get("/download")
def download(run_id: str | None = None):
    """Download the consolidated workbook for a run (default: the latest)."""
    rid = run_id or LAST_RUN_ID
    if not rid:
        return JSONResponse({"error": "No consolidation has been run yet."}, status_code=404)
    data = S.read_output(rid)
    if not data:
        return JSONResponse({"error": f"No workbook found for run {rid}."}, status_code=404)
    return Response(content=data, media_type=XLSX, headers={
        "Content-Disposition": f'attachment; filename="consolidated_forecast_{rid}.xlsx"'})


@app.get("/summary")
def summary(run_id: str | None = None):
    rid = run_id or LAST_RUN_ID
    if not rid:
        return JSONResponse({})
    try:
        return JSONResponse(reports.build_summary(rid))
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


_AGENTS_DIR = Path(__file__).resolve().parent.parent / "agents"

# (name, role, env var holding the agent's URL, its agent_card.json in this repo)
_FLEET = [
    ("Orchestrator", "Coordinates the run across the fleet over A2A", None,
     _AGENTS_DIR / "orchestrator" / "agent_card.json"),
    ("Data Steward", "Validates & normalises the regional sheets", "DATA_STEWARD_URL",
     _AGENTS_DIR / "remote_a2a" / "data_steward" / "agent_card.json"),
    ("Forecaster", "Demand consensus + forecast value added", "FORECASTER_URL",
     _AGENTS_DIR / "remote_a2a" / "forecaster" / "agent_card.json"),
    ("Stock Planner", "Supply projection, capacity & expiry risk", "STOCK_PLANNER_URL",
     _AGENTS_DIR / "remote_a2a" / "stock_planner" / "agent_card.json"),
    ("Cost", "Goods + commute → landed cost, net margin", "COST_URL",
     _AGENTS_DIR / "remote_a2a" / "cost" / "agent_card.json"),
]
_CARD_PATH = "/.well-known/agent-card.json"
# A remote agent scaled to zero needs a few seconds to cold-start on Cloud Run,
# so allow for that before calling it offline, and try once more on failure.
_CARD_TIMEOUT = 15.0


def _card_summary(card: dict) -> dict:
    return {"description": card.get("description", ""),
            "version": card.get("version", ""),
            "skills": [{"name": s.get("name", s.get("id", "")), "description": s.get("description", "")}
                       for s in card.get("skills", [])]}


def _local_card(path: Path) -> dict:
    try:
        return _card_summary(json.loads(path.read_text(encoding="utf-8")))
    except Exception:
        return {"description": "", "version": "", "skills": []}


@app.get("/agents")
async def agents_status():
    import time
    import httpx

    async def check(cx: httpx.AsyncClient, name: str, role: str, env: str | None, card_file: Path) -> dict:
        url = os.environ.get(env, "").rstrip("/") if env else ""
        row = {"name": name, "role": role, "url": url, "card_url": url + _CARD_PATH if url else "",
               "transport": "A2A (remote service)" if url else "this service", **_local_card(card_file)}
        if not url:                      # orchestrator itself, or all-in-one mode
            return {**row, "online": True, "latency_ms": None, "error": ""}
        err = ""
        for _ in range(2):
            t0 = time.perf_counter()
            try:
                r = await cx.get(row["card_url"])
                if r.status_code == 200:
                    return {**row, **_card_summary(r.json()), "online": True,
                            "latency_ms": round((time.perf_counter() - t0) * 1000), "error": ""}
                err = f"HTTP {r.status_code}"
            except Exception as exc:     # timeout, DNS, connection refused …
                err = type(exc).__name__
        return {**row, "online": False, "latency_ms": None, "error": err}

    async with httpx.AsyncClient(timeout=_CARD_TIMEOUT, follow_redirects=True) as cx:
        out = await asyncio.gather(*(check(cx, *a) for a in _FLEET))   # all in parallel
    return JSONResponse({"agents": list(out)})


async def _drive_pipeline(run_id: str) -> list[str]:
    await _session_service.create_session(app_name="sop_adk", user_id="demo",
                                          session_id=run_id)
    msg = types.Content(role="user", parts=[types.Part(
        text=f"run_id={run_id}\nRun your step of the S&OP consolidation pipeline.")])
    trace: list[str] = []
    async for event in _runner.run_async(user_id="demo", session_id=run_id,
                                         new_message=msg):
        c = getattr(event, "content", None)
        author = getattr(event, "author", "?")
        if c and getattr(c, "parts", None):
            for p in c.parts:
                if getattr(p, "text", None):
                    trace.append(f"[{author}] {p.text.strip()[:120]}")
    return trace


@app.post("/consolidate")
async def consolidate(regions: list[UploadFile] = File(...),
                      product_master: UploadFile | None = File(None)):
    global LAST_RUN_ID
    if not regions:
        return JSONResponse({"error": "No regional sheets uploaded."}, status_code=400)
    run_id = uuid.uuid4().hex[:12]
    for i, uf in enumerate(regions, 1):
        name = Path(uf.filename or f"region_{i}.xlsx").name
        if not name.lower().startswith("region_"):
            name = f"region_{i:02d}_{name}"
        S.save_input(run_id, name, await uf.read())
    if product_master is not None and product_master.filename:
        S.save_master(run_id, await product_master.read())

    try:
        trace = await _drive_pipeline(run_id)
        out = reports.assemble_workbook(run_id, enable_gemini=True)
        data = Path(out).read_bytes()
    except Exception as exc:  # pragma: no cover
        import traceback
        return JSONResponse({"error": f"Pipeline failed: {exc}",
                             "trace": traceback.format_exc()[-1500:]}, status_code=500)

    try:
        S.save_output(run_id, data)
    except Exception:
        pass
    LAST_RUN_ID = run_id
    return Response(content=data, media_type=XLSX, headers={
        "Content-Disposition": 'attachment; filename="consolidated_forecast.xlsx"',
        "X-Run-Id": run_id,
        "X-A2A-Trace": " | ".join(trace)[:900]})


@app.post("/ask")
async def ask(payload: dict):
    question = (payload.get("question") or "").strip()
    run_id = payload.get("run_id") or LAST_RUN_ID
    if not question:
        return JSONResponse({"answer": "Ask a question about the consolidated forecast."})
    if not run_id:
        return JSONResponse({"answer": "Run a consolidation first (attach the regional sheets "
                                       "and click Consolidate), then ask about the results."})
    try:
        sid = "chat-" + _uuid.uuid4().hex[:10]
        await _session_service.create_session(app_name="sop_adk_chat", user_id="chat",
                                              session_id=sid)
        msg = types.Content(role="user", parts=[types.Part(
            text=f"run_id={run_id}\nQUESTION: {question}")])
        answer = ""
        async for event in _analyst_runner.run_async(user_id="chat", session_id=sid,
                                                     new_message=msg):
            c = getattr(event, "content", None)
            if c and getattr(c, "parts", None):
                for p in c.parts:
                    if getattr(p, "text", None):
                        answer = p.text.strip()
        return JSONResponse({"answer": answer or "No answer produced.", "run_id": run_id})
    except Exception as exc:
        return JSONResponse({"answer": f"Analyst error: {exc}"}, status_code=500)


# --------------------------------------------------------------------------- #
# Live progress (NDJSON streaming): consolidate + ask report what the agents do
# --------------------------------------------------------------------------- #
_STREAM_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
_ORDER = ["data_steward", "forecaster", "stock_planner", "cost"]
_STEP_LABEL = {
    "data_steward": "Validating & normalising the regional sheets",
    "forecaster": "Building the consensus forecast & forecast value added",
    "stock_planner": "Projecting stock, capacity & supply risk",
    "cost": "Pricing the plan: drug cost + freight → landed cost & margin",
}
_TOOL_LABEL = {
    "query_planning_data": "Reading the consolidated plan — cost, inventory, expiry, usage",
    "query_demand_supply": "Looking up demand vs supply",
}


def _line(obj: dict) -> str:
    return json.dumps(obj) + "\n"


def _event_text(event) -> str:
    c = getattr(event, "content", None)
    if not c or not getattr(c, "parts", None):
        return ""
    return " ".join(p.text.strip() for p in c.parts
                    if getattr(p, "text", None) and not getattr(p, "thought", False)).strip()


@app.post("/consolidate_stream")
async def consolidate_stream(regions: list[UploadFile] = File(...),
                             product_master: UploadFile | None = File(None)):
    run_id = uuid.uuid4().hex[:12]
    files = [(Path(uf.filename or f"region_{i}.xlsx").name, await uf.read())
             for i, uf in enumerate(regions, 1)]
    pm_bytes = (await product_master.read()
                if product_master is not None and product_master.filename else None)

    async def gen():
        global LAST_RUN_ID
        try:
            for i, (name, data) in enumerate(files, 1):
                if not name.lower().startswith("region_"):
                    name = f"region_{i:02d}_{name}"
                await asyncio.to_thread(S.save_input, run_id, name, data)
            if pm_bytes:
                await asyncio.to_thread(S.save_master, run_id, pm_bytes)
            yield _line({"type": "start", "run_id": run_id, "files": len(files)})
            yield _line({"type": "step", "key": "data_steward", "state": "running",
                         "text": _STEP_LABEL["data_steward"]})

            await _session_service.create_session(app_name="sop_adk", user_id="demo",
                                                  session_id=run_id)
            msg = types.Content(role="user", parts=[types.Part(
                text=f"run_id={run_id}\nRun your step of the S&OP consolidation pipeline.")])
            done: set[str] = set()
            async for event in _runner.run_async(user_id="demo", session_id=run_id,
                                                 new_message=msg):
                author = getattr(event, "author", "")
                if author not in _STEP_LABEL or author in done:
                    continue
                text = _event_text(event)
                if not text:
                    continue
                # an agent answered over A2A: close any earlier step still open,
                # mark this one done, and start the next
                for k in _ORDER[:_ORDER.index(author)]:
                    if k not in done:
                        done.add(k)
                        yield _line({"type": "step", "key": k, "state": "done", "text": "Completed"})
                done.add(author)
                yield _line({"type": "step", "key": author, "state": "done", "text": text[:240]})
                nxt = _ORDER.index(author) + 1
                if nxt < len(_ORDER):
                    yield _line({"type": "step", "key": _ORDER[nxt], "state": "running",
                                 "text": _STEP_LABEL[_ORDER[nxt]]})

            yield _line({"type": "step", "key": "workbook", "state": "running",
                         "text": "Assembling the workbook & writing the executive narrative (Gemini)"})
            out = await asyncio.to_thread(reports.assemble_workbook, run_id, True)
            data = Path(out).read_bytes()
            await asyncio.to_thread(S.save_output, run_id, data)
            LAST_RUN_ID = run_id
            yield _line({"type": "step", "key": "workbook", "state": "done",
                         "text": f"Workbook ready — {len(data) // 1024} KB, {len(files)} regional sheet(s)"})
            yield _line({"type": "done", "run_id": run_id})
        except Exception as exc:  # pragma: no cover
            yield _line({"type": "error", "text": f"{type(exc).__name__}: {exc}"})

    return StreamingResponse(gen(), media_type="application/x-ndjson", headers=_STREAM_HEADERS)


@app.post("/ask_stream")
async def ask_stream(payload: dict):
    question = (payload.get("question") or "").strip()
    run_id = payload.get("run_id") or LAST_RUN_ID

    async def gen():
        if not question:
            yield _line({"type": "answer", "text": "Ask a question about the consolidated forecast."})
            return
        if not run_id:
            yield _line({"type": "answer", "text": "Run a consolidation first (attach the regional "
                                                   "sheets and click Consolidate), then ask about the results."})
            return
        try:
            yield _line({"type": "status", "text": "Analyst agent is reading your question"})
            sid = "chat-" + _uuid.uuid4().hex[:10]
            await _session_service.create_session(app_name="sop_adk_chat", user_id="chat",
                                                  session_id=sid)
            msg = types.Content(role="user", parts=[types.Part(
                text=f"run_id={run_id}\nQUESTION: {question}")])
            answer, used = "", []
            async for event in _analyst_runner.run_async(user_id="chat", session_id=sid,
                                                         new_message=msg):
                calls = event.get_function_calls() or []
                for fc in calls:
                    args = {k: v for k, v in (fc.args or {}).items() if k != "run_id" and v}
                    label = _TOOL_LABEL.get(fc.name, f"Calling {fc.name}")
                    if args:
                        label += " — " + " · ".join(str(v) for v in args.values())
                    used.append(fc.name)
                    yield _line({"type": "status", "text": label})
                if event.get_function_responses():
                    yield _line({"type": "status", "text": "Got the data — analysing and writing the answer"})
                if not calls:
                    t = _event_text(event)
                    if t:
                        answer = t
            yield _line({"type": "answer", "text": answer or "No answer produced.",
                         "tools": sorted(set(used)), "run_id": run_id})
        except Exception as exc:  # pragma: no cover
            yield _line({"type": "error", "text": f"{type(exc).__name__}: {exc}"})

    return StreamingResponse(gen(), media_type="application/x-ndjson", headers=_STREAM_HEADERS)
