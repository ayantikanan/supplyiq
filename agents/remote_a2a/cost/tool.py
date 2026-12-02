"""MCP tool for the Cost agent: cost_plan.

Served over MCP (Streamable HTTP) by this agent's own MCP server on port 9104
(started by agent.py inside the agent's container).
Needs: intake.json (Data Steward) + forecast.json (Forecaster). Produces: cost.json
(drug cost + freight = landed cost, margins, in US dollars). It does not need the
Stock Planner, so the two run in parallel; the expiry write-off, which needs both,
is priced when the workbook is assembled (engine.cost.writeoff_cost)."""
from __future__ import annotations

import os
import socket
import time

from engine import cost
from engine.workbook import merge_cost_reference
from shared import run_store as S


def cost_plan(run_id: str) -> str:
    """Price the plan: goods (drug cost) + commute (freight) = landed cost, and the
    resulting gross and net margin. Cost comes from the sheets' cost reference
    overlaid on the product master."""
    if msg := S.not_ready(run_id, {"intake.json": "Data Steward", "forecast.json": "Forecaster"}):
        return msg
    intake = S.read_json(run_id, "intake.json")
    fc = S.read_json(run_id, "forecast.json")
    consensus = S.obj_to_df(fc.get("consensus"))
    cost_ref = S.obj_to_df(intake.get("cost_reference"))
    master = merge_cost_reference(S.load_master(run_id), cost_ref)
    co = cost.run(consensus, master)
    S.write_json(run_id, "cost.json", {
        "line_items": S.df_to_obj(co.line_items),
        "by_sku": S.df_to_obj(co.by_sku),
        "totals": S.df_to_obj(co.totals),
        "waste": S.df_to_obj(co.waste),
        "notes": co.notes,
    })
    return "Cost done: " + (co.notes[0] if co.notes else "costed plan.")


# ── This agent's own MCP server: Streamable HTTP on its own port ─────────────
# Only this agent's tool is served here. agent.py starts it inside the agent's
# container and connects to MCP_URL; the port is internal to the container.
MCP_HOST = os.environ.get("MCP_HOST", "127.0.0.1")
MCP_PORT = int(os.environ.get("COST_MCP_PORT", 9104))
MCP_URL = f"http://127.0.0.1:{MCP_PORT}/mcp"

_server_started = False


def mcp_app():
    """The MCP server as a web app: POST/GET http://<host>:{MCP_PORT}/mcp."""
    from mcp.server.fastmcp import FastMCP

    server = FastMCP(
        "cost-tools",
        host=MCP_HOST,
        streamable_http_path="/mcp",
        stateless_http=True,      # no session kept between requests
        json_response=True,       # one JSON reply per call (no long-lived stream)
    )
    server.tool()(cost_plan)
    return server.streamable_http_app()


def start_mcp_server() -> str:
    """Start this tool's MCP server in a background thread (once) and wait until
    it accepts connections. Returns its URL."""
    global _server_started
    if not _server_started:
        import threading

        import uvicorn

        config = uvicorn.Config(mcp_app(), host=MCP_HOST, port=MCP_PORT, log_level="warning")
        threading.Thread(target=uvicorn.Server(config).run, daemon=True,
                         name="cost-mcp").start()
        _server_started = True
        deadline = time.time() + 15
        while True:
            try:
                socket.create_connection(("127.0.0.1", MCP_PORT), timeout=1).close()
                break
            except OSError:
                if time.time() > deadline:
                    raise RuntimeError(f"cost MCP server did not start on port {MCP_PORT}")
                time.sleep(0.1)
    return MCP_URL


if __name__ == "__main__":
    # Run only the tool server:  python -m agents.remote_a2a.cost.tool
    import uvicorn

    uvicorn.run(mcp_app(), host=MCP_HOST, port=MCP_PORT)
