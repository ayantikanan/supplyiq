"""A2A server for the Stock Planner agent: serves its agent card at
/.well-known/agent-card.json and takes A2A (JSON-RPC) requests.

    uvicorn agents.remote_a2a.stock_planner.main:app --port 8103

On Cloud Run, PUBLIC_URL is set to this service's URL so the agent card points
callers at the right https address.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import urlparse

from a2a.types import AgentCard
from google.adk.a2a.utils.agent_to_a2a import to_a2a

from .agent import root_agent

DEFAULT_PORT = 8103          # local port when run outside Cloud Run

public_url = os.environ.get("PUBLIC_URL", "").strip()
if public_url:                                   # Cloud Run
    u = urlparse(public_url)
    protocol = u.scheme or "https"
    host, port = u.hostname, u.port or (443 if protocol == "https" else 80)
    url = f"{protocol}://{host}/"
else:                                            # local
    protocol, host = "http", os.environ.get("A2A_HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", DEFAULT_PORT))
    url = f"http://{host}:{port}/"

# Its agent card, from this folder, with the live address filled in.
card = json.loads((Path(__file__).parent / "agent_card.json").read_text(encoding="utf-8"))
card["url"] = url

app = to_a2a(root_agent, host=host, port=port, protocol=protocol,
             agent_card=AgentCard.model_validate(card))
