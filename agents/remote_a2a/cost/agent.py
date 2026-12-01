"""Cost — drug cost + freight = landed cost, gross and net margin (MCP tool: cost_plan).
A Gemini-powered ADK LlmAgent; exposed over A2A by main.py."""
from agents.common import build_tool_agent

root_agent = build_tool_agent("cost")
