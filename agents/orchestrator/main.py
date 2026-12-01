"""Orchestrator service entry point: the UI/API (ui.app) hosting the orchestrator
and Analyst agents.     uvicorn agents.orchestrator.main:app"""
from ui.app import app  # noqa: F401
