"""Stock Planner — stock projection, capacity and supply risk (MCP tool: supply_risk).
A Gemini-powered ADK LlmAgent; exposed over A2A by main.py."""
from agents.common import build_tool_agent

root_agent = build_tool_agent("stock-planner")
