# SupplyIQ — S&OP consolidation with ADK agents, A2A and MCP

Regional forecast sheets in, one consolidated S&OP plan out — built as a fleet of
**Google ADK** agents (Gemini 2.5 Flash on Vertex AI) that talk over **A2A** and
reach their tools through **MCP (Streamable HTTP)**. Every cost is in US dollars.

```
Browser ──► Orchestrator service (ui/ + agents/orchestrator + agents/analyst)
              │  A2A (JSON-RPC over HTTPS), in order
              ├──► Data Steward  ─┐
              ├──► Forecaster    ─┤  MCP over Streamable HTTP (POST /mcp)
              ├──► Stock Planner ─┼──────────────────────────► MCP tools server ──► core/ engine
              └──► Cost          ─┘                                     │
                         shared GCS run-store  ◄─────────────────────────┘
```

## Folder layout

```
sop_forecast_adk/
├── agents/                         ADK agents — each folder is self-contained
│   ├── common.py                   Gemini/Vertex setup, role registry, MCP toolset, A2A server factory
│   ├── orchestrator/
│   │   ├── agent.py                root_agent = SequentialAgent of RemoteA2aAgent (fixed order)
│   │   ├── main.py                 orchestrator service = the UI/API app
│   │   └── agent_card.json         its A2A agent card (served at /.well-known/agent-card.json)
│   ├── analyst/
│   │   ├── agent.py                root_agent = planning-assistant LlmAgent
│   │   └── tools.py                its 2 function tools (plan data, demand vs supply)
│   └── remote_a2a/                 one self-contained package per remote agent
│       ├── data_steward/
│       │   ├── agent.py            root_agent (Gemini LlmAgent + MCPToolset)
│       │   ├── main.py             A2A server (to_a2a)
│       │   ├── agent_card.json     A2A agent card: name, skills, provider
│       │   └── tool.py             its MCP tool: intake_sheets
│       ├── forecaster/             same 4 files — tool: forecast_consensus
│       ├── stock_planner/          same 4 files — tool: supply_risk
│       └── cost/                   same 4 files — tool: cost_plan
├── mcp_server/
│   └── server.py                   FastMCP "sop-tools": registers the 4 agents' tool.py — Streamable HTTP (/mcp) or stdio
├── engine/                         deterministic S&OP maths (no LLM arithmetic)
│   ├── intake.py  forecast.py  supply.py  cost.py  narrative.py
│   ├── workbook.py                 pipeline result + Excel workbook assembly
│   └── config.py  excel_writer.py  utils.py
├── shared/
│   ├── run_store.py                run data on local disk or GCS, keyed by run_id
│   └── reports.py                  summary, analyst context, demand/supply lookups, consolidated table
├── ui/
│   ├── app.py                      FastAPI: /consolidate_stream /ask_stream /summary /download /agents
│   └── static/                     index.html · app.js · styles.css · favicon.svg
├── data/                           input/ (regional sheets) · reference/ (product master) · extra/
├── deploy/
│   ├── Dockerfile                  one image; SERVICE_ROLE picks the service
│   ├── cloudbuild.yaml             Cloud Build (Dockerfile lives in deploy/)
│   ├── deploy_multi.sh             six Cloud Run services (recommended)
│   └── deploy_single.sh            everything in one service
├── scripts/                        demo-data generator, input-sheet upgrader, supply-city relabeller
├── serve.py                        container entry point (role switch / all-in-one)
├── demo.yaml                       step-by-step runbook
├── deployment.yaml                 step-by-step deployment guide (setup, CI/CD, manual, rollback)
└── .github/workflows/deployment-cicd.yaml
```

## The pieces

| Piece | What it is | Talks to |
|---|---|---|
| **Orchestrator** (`agents/orchestrator`) | ADK `SequentialAgent`; runs the four agents in a fixed order | the agents, over **A2A** |
| **Remote A2A agents** (`agents/remote_a2a/*`) | Gemini `LlmAgent`s, each its own Cloud Run service with a public agent card | their one tool (`tool.py`), over **MCP** |
| **Analyst** (`agents/analyst`) | Gemini `LlmAgent` chatbot with 2 tools (plan data, demand vs supply) | `shared/reports` (in-process tools) |
| **MCP tools server** (`mcp_server`) | FastMCP, Streamable HTTP, stateless JSON; serves each agent's `tool.py` | `engine/` + GCS |
| **engine/** | Deterministic maths: consolidation, forecast, supply, cost, workbook | — |

Gemini decides *which* tool to call and writes narratives/answers; every number is
computed by `engine/`, so results are exact and repeatable.

## Services (deploy/deploy_multi.sh)

| Cloud Run service | `SERVICE_ROLE` | Code |
|---|---|---|
| `adk-orchestrator` | `orchestrator` | `agents/orchestrator/main.py` → `ui/app.py` |
| `adk-data-steward` | `data-steward` | `agents/remote_a2a/data_steward/main.py` |
| `adk-forecaster` | `forecaster` | `agents/remote_a2a/forecaster/main.py` |
| `adk-stock-planner` | `stock-planner` | `agents/remote_a2a/stock_planner/main.py` |
| `adk-cost` | `cost` | `agents/remote_a2a/cost/main.py` |
| `adk-mcp-tools` | `mcp` | `mcp_server/server.py` (`/mcp`) |

## Run

```bash
# Cloud Run — six services (Gemini via the runtime service account, no API key)
bash deploy/deploy_multi.sh

# Local — everything in one process (needs: gcloud auth application-default login)
pip install -r requirements.txt
python serve.py          # agents on :8101-8104 (A2A), MCP over stdio, UI on :8080
```

## Configuration

| Env var | Meaning |
|---|---|
| `SERVICE_ROLE` | which service this container runs (unset = all-in-one) |
| `MCP_URL` | MCP tools server base URL → agents use Streamable HTTP (unset = stdio) |
| `RUN_STORE` | `gs://bucket` (multi-service) or a local path |
| `PUBLIC_URL` | an agent's own URL, advertised in its A2A agent card |
| `DATA_STEWARD_URL` … `COST_URL` | where the orchestrator finds each agent |
| `ADK_MODEL` | Gemini model (default `gemini-2.5-flash`) |

## Notes
- Services are public for the demo (`--no-invoker-iam-check`). For production add Cloud
  Run IAM between services (ID tokens), sign-in on the UI, and Model Armor.
- BigQuery/TimesFM and the openFDA shortage feed live in the original `sop_forecast`
  project and are not wired into this build.
