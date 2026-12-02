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
from agents.common import NEEDS, PIPELINE_ORDER, PRODUCES, ROLES, stages
from agents.orchestrator.agent import build_orchestrator, remote_agent
from shared import reports
from shared import run_store as S

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

app = FastAPI(title="SupplyIQ — S&OP ADK fleet")
STATIC = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")
_session_service = InMemorySessionService()


def _pipeline_runner(roles: list[str] | None = None) -> Runner:
    """A runner for an orchestrator over `roles` (default: all agents)."""
    return Runner(app_name="sop_adk", agent=build_orchestrator(roles),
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


# (name, role, env var holding the agent's URL)
_FLEET = [
    ("Orchestrator", "Coordinates the run across the fleet", None),
    ("Data Steward", "Validates & normalises the regional sheets", "DATA_STEWARD_URL"),
    ("Forecaster", "Demand consensus + forecast value added", "FORECASTER_URL"),
    ("Stock Planner", "Supply projection, capacity & expiry risk", "STOCK_PLANNER_URL"),
    ("Cost", "Goods + commute → landed cost, net margin", "COST_URL"),
]
# Health check: an agent is online when its A2A agent card answers. A remote agent
# scaled to zero needs a few seconds to cold-start on Cloud Run, so allow for that
# before calling it offline, and try once more on failure.
_CARD_PATH = "/.well-known/agent-card.json"
_CARD_TIMEOUT = 15.0


@app.get("/agents")
async def agents_status():
    import httpx

    async def check(cx: httpx.AsyncClient, name: str, role: str, env: str | None) -> dict:
        url = os.environ.get(env, "").rstrip("/") if env else ""
        row = {"name": name, "role": role}
        if not url:                      # orchestrator itself, or all-in-one mode
            return {**row, "online": True}
        for _ in range(2):
            try:
                if (await cx.get(url + _CARD_PATH)).status_code == 200:
                    return {**row, "online": True}
            except Exception:            # timeout, DNS, connection refused …
                pass
        return {**row, "online": False}

    async with httpx.AsyncClient(timeout=_CARD_TIMEOUT, follow_redirects=True) as cx:
        out = await asyncio.gather(*(check(cx, *a) for a in _FLEET))   # all in parallel
    return JSONResponse({"agents": list(out)})


async def _drive_pipeline(run_id: str) -> list[str]:
    sid = f"{run_id}-{_uuid.uuid4().hex[:6]}"
    await _session_service.create_session(app_name="sop_adk", user_id="demo", session_id=sid)
    msg = types.Content(role="user", parts=[types.Part(
        text=f"run_id={run_id}\nRun your step of the S&OP consolidation pipeline.")])
    trace: list[str] = []
    async for event in _pipeline_runner().run_async(user_id="demo", session_id=sid,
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
_ROLE_OF = {ROLES[r][0]: r for r in PIPELINE_ORDER}      # agent name -> role
_STEP_LABEL = {
    "data-steward": "Validating & normalising the regional sheets",
    "forecaster": "Building the consensus forecast & forecast value added",
    "stock-planner": "Projecting stock, capacity & supply risk",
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


def _step(role: str, state: str, text: str) -> str:
    """One progress line for the UI (keyed by the agent name)."""
    return _line({"type": "step", "key": ROLES[role][0], "state": state, "text": text})


def _running_text(role: str, stage: list[str]) -> str:
    others = [ROLES[r][0].replace("_", " ").title() for r in stage if r != role]
    return _STEP_LABEL[role] + (f" (in parallel with {', '.join(others)})" if others else "")


async def _run_stages(run_id: str, roles: list[str], direct: bool = False):
    """Run `roles` by dependency and yield UI progress lines as agents finish.
    direct=True (one role): call that agent straight over A2A, no orchestrator.
    Raises RuntimeError when an agent reports it could not run."""
    plan = stages(roles)
    if direct and len(roles) != 1:
        raise ValueError("direct runs take exactly one agent")
    runner = (Runner(app_name="sop_adk", agent=remote_agent(roles[0]),
                     session_service=_session_service)
              if direct else _pipeline_runner(roles))
    sid = f"{run_id}-{_uuid.uuid4().hex[:6]}"
    await _session_service.create_session(app_name="sop_adk", user_id="demo", session_id=sid)
    msg = types.Content(role="user", parts=[types.Part(
        text=f"run_id={run_id}\nRun your step of the S&OP consolidation pipeline.")])
    stage_i, done = 0, set()
    for r in plan[0]:
        yield _step(r, "running", _running_text(r, plan[0]))
    async for event in runner.run_async(user_id="demo", session_id=sid, new_message=msg):
        role = _ROLE_OF.get(getattr(event, "author", ""))
        if role is None or role in done:
            continue
        text = _event_text(event)
        if not text:
            continue
        done.add(role)
        low = text.lower()
        if low.startswith("cannot run yet") or low.startswith("no run_id"):
            yield _step(role, "error", text[:240])
            raise RuntimeError(f"{ROLES[role][0]}: {text}")
        yield _step(role, "done", text[:240])
        # when the whole stage is done, start the next one
        if stage_i < len(plan) and set(plan[stage_i]) <= done:
            stage_i += 1
            if stage_i < len(plan):
                for r in plan[stage_i]:
                    yield _step(r, "running", _running_text(r, plan[stage_i]))
    missing = [r for r in roles if r not in done]
    if missing:
        raise RuntimeError("no reply from " + ", ".join(ROLES[r][0] for r in missing))


async def _finish_workbook(run_id: str, note: str):
    """Assemble the workbook (+ Gemini narrative), store it, and report it."""
    global LAST_RUN_ID
    yield _line({"type": "step", "key": "workbook", "state": "running",
                 "text": "Assembling the workbook & writing the executive narrative (Gemini)"})
    out = await asyncio.to_thread(reports.assemble_workbook, run_id, True)
    data = Path(out).read_bytes()
    await asyncio.to_thread(S.save_output, run_id, data)
    LAST_RUN_ID = run_id
    yield _line({"type": "step", "key": "workbook", "state": "done",
                 "text": f"Workbook ready — {len(data) // 1024} KB{note}"})
    yield _line({"type": "done", "run_id": run_id, "workbook": True})


async def _save_uploads(run_id: str, files: list[tuple[str, bytes]], pm_bytes: bytes | None) -> None:
    for i, (name, data) in enumerate(files, 1):
        if not name.lower().startswith("region_"):
            name = f"region_{i:02d}_{name}"
        await asyncio.to_thread(S.save_input, run_id, name, data)
    if pm_bytes:
        await asyncio.to_thread(S.save_master, run_id, pm_bytes)


def _run_status(run_id: str) -> dict:
    """Per agent: has it run, is its result out of date (an input it uses was
    produced again after it ran), and can it run now (are its inputs there)."""
    upd = {r: S.updated(run_id, PRODUCES[r]) for r in PIPELINE_ORDER}
    has_inputs = S.has_inputs(run_id)
    stale: dict[str, bool] = {}
    agents = {}
    for r in PIPELINE_ORDER:                     # PIPELINE_ORDER lists needs first
        name = lambda x: ROLES[x][0]             # noqa: E731
        changed = [n for n in NEEDS[r] if upd[r] and upd[n] and (upd[n] > upd[r] or stale[n])]
        stale[r] = bool(changed)
        missing = [n for n in NEEDS[r] if not upd[n]]
        agents[name(r)] = {
            "done": upd[r] is not None, "stale": stale[r],
            "updated": upd[r], "changed": [name(n) for n in changed],
            "missing": [name(n) for n in missing],
            "ready": has_inputs if not NEEDS[r] else not missing,
        }
    complete = all(upd.values()) and not any(stale.values())
    wb = S.updated(run_id, S.OUTPUT_NAME)
    latest = max((v for v in upd.values() if v), default=None)
    workbook = "none" if wb is None else ("fresh" if latest is None or wb >= latest else "stale")
    return {"run_id": run_id, "agents": agents, "complete": complete, "workbook": workbook}


@app.get("/run_status")
async def run_status(run_id: str):
    return JSONResponse(await asyncio.to_thread(_run_status, run_id))


@app.post("/upload")
async def upload(regions: list[UploadFile] = File(...),
                 product_master: UploadFile | None = File(None)):
    """Store the inputs for a new run without running any agent, so the agents
    can then be run one at a time."""
    run_id = uuid.uuid4().hex[:12]
    files = [(Path(uf.filename or f"region_{i}.xlsx").name, await uf.read())
             for i, uf in enumerate(regions, 1)]
    pm_bytes = (await product_master.read()
                if product_master is not None and product_master.filename else None)
    await _save_uploads(run_id, files, pm_bytes)
    return JSONResponse({"run_id": run_id, "files": len(files)})


@app.post("/consolidate_stream")
async def consolidate_stream(regions: list[UploadFile] = File(...),
                             product_master: UploadFile | None = File(None)):
    run_id = uuid.uuid4().hex[:12]
    files = [(Path(uf.filename or f"region_{i}.xlsx").name, await uf.read())
             for i, uf in enumerate(regions, 1)]
    pm_bytes = (await product_master.read()
                if product_master is not None and product_master.filename else None)

    async def gen():
        try:
            await _save_uploads(run_id, files, pm_bytes)
            yield _line({"type": "start", "run_id": run_id, "files": len(files),
                         "roles": [ROLES[r][0] for r in PIPELINE_ORDER]})
            async for ln in _run_stages(run_id, list(PIPELINE_ORDER)):
                yield ln
            async for ln in _finish_workbook(run_id, f", {len(files)} regional sheet(s)"):
                yield ln
        except Exception as exc:  # pragma: no cover
            yield _line({"type": "error", "text": f"{type(exc).__name__}: {exc}"})

    return StreamingResponse(gen(), media_type="application/x-ndjson", headers=_STREAM_HEADERS)


def _title(name: str) -> str:
    return name.replace("_", " ").title()


@app.post("/agent_run_stream")
async def agent_run_stream(payload: dict):
    """Run the agents you choose on an existing run.

    {"agent": "forecaster"} or {"agents": ["forecaster"]}: that one agent, called
    directly over A2A (no orchestrator).
    {"agents": ["data_steward", "cost", ...]}: the orchestrator runs just those,
    by dependency (parallel where possible).

    An agent can run when each result it needs is either produced in this same
    run or already exists. Agents left out keep their earlier results; ones that
    use a re-run agent's output show as out of date until they run. The workbook
    is rebuilt once every agent's result is present and up to date."""
    run_id = (payload.get("run_id") or "").strip()
    keys = payload.get("agents") or ([payload["agent"]] if payload.get("agent") else [])
    roles = []
    for k in keys:
        r = _ROLE_OF.get(str(k).strip(), str(k).strip())
        if r not in ROLES:
            return JSONResponse({"error": f"unknown agent '{k}'"}, status_code=400)
        if r not in roles:
            roles.append(r)
    roles = [r for r in PIPELINE_ORDER if r in roles]
    if not roles:
        return JSONResponse({"error": "Choose at least one agent."}, status_code=400)
    if not run_id:
        return JSONResponse({"error": "Attach the regional sheets first."}, status_code=400)
    st = await asyncio.to_thread(_run_status, run_id)
    problems = []
    for r in roles:
        me = st["agents"][ROLES[r][0]]
        if not NEEDS[r] and not me["ready"]:
            problems.append(f"{_title(ROLES[r][0])} needs the regional sheets")
        lacking = [ROLES[n][0] for n in NEEDS[r]
                   if n not in roles and not st["agents"][ROLES[n][0]]["done"]]
        if lacking:
            problems.append(f"{_title(ROLES[r][0])} needs {', '.join(_title(x) for x in lacking)}"
                            " (select it too, or run it first)")
    if problems:
        return JSONResponse({"error": "; ".join(problems) + "."}, status_code=409)
    direct = len(roles) == 1
    label = ", ".join(_title(ROLES[r][0]) for r in roles)

    async def gen():
        try:
            yield _line({"type": "start", "run_id": run_id, "agents": [ROLES[r][0] for r in roles],
                         "direct": direct})
            async for ln in _run_stages(run_id, roles, direct=direct):
                yield ln
            after = await asyncio.to_thread(_run_status, run_id)
            if after["complete"]:
                async for ln in _finish_workbook(run_id, f" (after running {label})"):
                    yield ln
            else:
                todo = [n for n, a in after["agents"].items() if not a["done"] or a["stale"]]
                yield _line({"type": "done", "run_id": run_id, "workbook": False,
                             "text": "Run " + ", ".join(_title(t) for t in todo)
                                     + " to update the workbook and summary."})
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
