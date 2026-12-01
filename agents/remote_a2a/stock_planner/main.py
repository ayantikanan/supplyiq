"""A2A server for the stock planner agent (serves its agent card + JSON-RPC).
    uvicorn agents.remote_a2a.stock_planner.main:app"""
from agents.common import a2a_app

from .agent import root_agent

app = a2a_app(root_agent, "stock-planner")
