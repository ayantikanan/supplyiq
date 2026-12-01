"""Forecaster — consensus demand plan and forecast value added (MCP tool: forecast_consensus).
A Gemini-powered ADK LlmAgent; exposed over A2A by main.py."""
from agents.common import build_tool_agent

root_agent = build_tool_agent("forecaster")
