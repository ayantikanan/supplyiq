"""Data Steward — validates and normalises the regional sheets (MCP tool: intake_sheets).
A Gemini-powered ADK LlmAgent; exposed over A2A by main.py."""
from agents.common import build_tool_agent

root_agent = build_tool_agent("data-steward")
