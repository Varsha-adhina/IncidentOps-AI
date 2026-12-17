# AI-Powered Incident Response Agent

An industry-oriented incident investigation and continuous learning platform built with **FastAPI**, **React + Vite + Recharts**, **Hindsight Long-Term Memory (`hindsight-client`)**, **Groq LLM**, and **Open-Source Local Embeddings (`fastembed`)**, grounded on the real **LogHub HDFS_v1** dataset.

## Architecture Overview

1. **Incident Data Ingestion (`POST /api/incidents/upload`, `/api/incidents/ingest`)**
   - Supports `.txt`, `.log`, `.csv`, and `.json` / `.jsonl` formats.
2. **Log Processing (`backend/app/services/log_processor.py`)**
   - Extracts timestamps, severity levels, services/components, `blk_...` block IDs / trace IDs, groups related events, detects error patterns and HDFS sequence anomalies, and computes an anomaly score.
3. **Hindsight Long-Term Memory (`backend/app/services/hindsight_memory.py`)**
   - Integrates the official `hindsight-client` SDK (`create_bank`, `retain`, `recall`, `reflect`, `get_version`).
   - Retains concise incident summaries, root causes, developer feedback, and verified resolutions (never dumping raw full log files).
   - Gracefully degrades to a local `fastembed` (`BAAI/bge-small-en-v1.5`) + keyword hybrid store in SQLite (`memory_records`) if the external Hindsight server is offline, explicitly flagging the active mode (`hindsight_tempr` vs `local_embedding_fallback`).
4. **Groq-Powered Investigation & Root Cause Analysis (`backend/app/services/groq_investigator.py`)**
   - Uses the official `groq` SDK (`llama-3.3-70b-versatile` with `llama-3.1-8b-instant` fallback) grounded on log line evidence and recalled Hindsight memories.
   - Falls back cleanly to local Ollama (`OLLAMA_BASE_URL`) or a deterministic evidence+KB analyzer if `GROQ_API_KEY` is unconfigured or unreachable.
   - Distinguishes `possible` vs `confirmed` root causes, reports confidence scores, and cites exact log line numbers.
5. **Human Approval & Resolution Verification (`backend/app/services/incident_pipeline.py`)**
   - Never auto-executes destructive commands. Developers can **Approve**, **Modify**, or **Reject** each recommended step.
   - Resolution verification accepts follow-up logs and refuses to mark an incident `verified_resolved` if the verification logs still contain active anomaly signals.
   - Records verified resolutions and failed attempts back into Hindsight for continuous improvement on recurring incidents.

## Dataset Provenance & Integrity (`LogHub HDFS_v1`)

- Source: [LogHub HDFS_v1 (Zenodo 8196385)](https://zenodo.org/records/8196385) / [logpai/loghub](https://github.com/logpai/loghub/tree/master/HDFS)
- Original dataset files in `data/raw/HDFS_v1/` (`HDFS.log`, `preprocessed/anomaly_label.csv`, `preprocessed/Event_traces.csv`, `preprocessed/HDFS.log_templates.csv`) are **never modified**.
- `HDFS_v1` provides ground-truth `Normal`/`Anomaly` block labels, not verified remediation steps. Therefore, remediation knowledge is stored separately in `data/knowledge_base/incidents_kb.json` with explicit `source_type` and `provenance` fields:
  - `loghub_hdfs_v1`: Real LogHub HDFS_v1 traces with preserved labels.
  - `documented_postmortem`: Publicly documented Apache HDFS troubleshooting procedures.
  - `synthetic`: Clearly labelled synthetic scenarios for testing missing cases.

## Configuration & Setup

1. **Copy environment template:**
   ```powershell
   Copy-Item .env.example .env
   ```
2. **Optional External Services (Zero-Cost Tiers):**
   - **Groq API (Free Tier):** Create a key at https://console.groq.com/keys and set `GROQ_API_KEY=...` in `.env`.
   - **Hindsight Server (Self-Hosted Docker):**
     ```powershell
     docker run -d --name hindsight -p 8888:8888 -p 9999:9999 `
       -e HINDSIGHT_API_LLM_PROVIDER=groq `
       -e HINDSIGHT_API_LLM_GROQ_SERVICE_TIER=on_demand `
       -e HINDSIGHT_API_LLM_API_KEY=$env:GROQ_API_KEY `
       ghcr.io/vectorize-io/hindsight:latest
     ```
     Then set `HINDSIGHT_BASE_URL=http://localhost:8888` in `.env` (or leave offline to use the built-in local embedding fallback).

## Running the Application

### 1. Download & Preprocess Dataset (once)
```powershell
.venv\Scripts\python.exe scripts/download_hdfs.py
.venv\Scripts\python.exe scripts/run_evaluation.py
```

### 2. Start Backend API (FastAPI)
```powershell
.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --reload
```

### 3. Start Frontend Dashboard (React + Vite)
```powershell
cd frontend
npm run dev
```
Open http://localhost:5173 in your browser.

### 4. Run Automated Tests
```powershell
.venv\Scripts\python.exe -m pytest backend/tests/test_pipeline.py -v
```
