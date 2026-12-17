# IncidentOps AI — Intelligent Incident Investigation & Response

**IncidentOps AI** is an **AI-Powered Incident Response Agent** designed to help software engineers and SRE/IT teams investigate production failures without troubleshooting recurring issues from scratch.

---

## What This Project Is About

When technical failures occur in distributed systems, engineering teams often spend hours sifting through raw logs, re-investigating issues that already happened months ago, and repeating troubleshooting steps that previously failed. Basic LLM chatbots and plain log parsers lack long-term operational memory, hallucinate fixes without evidence, and cannot safely guide remediation.

**IncidentOps AI** solves this by combining structured log analysis, **Hindsight** long-term agent memory, **Groq** LLM reasoning, and human-in-the-loop safety controls into a single closed-loop system that:
- **Ingests & structures raw logs** (`.txt`, `.log`, `.csv`, `.json`) to detect abnormal patterns and extract line-level evidence.
- **Remembers past incidents** — retrieving both *verified resolutions* (what fixed similar failures) and *failed attempts* (what did not work and why).
- **Investigates root causes transparently** — explaining *why* a cause is suspected, citing exact log line numbers, and separating *possible* hypotheses from *confirmed* causes.
- **Recommends safe, non-duplicate troubleshooting steps** — blocking unsupported restarts/maintenance actions when evidence is insufficient and preventing blind repetition of previously failed steps.
- **Learns continuously from engineers** — requiring human Approve/Modify/Reject decisions, verifying follow-up logs before closing an incident, and retaining final outcomes in Hindsight for future incidents.

### End-to-End 10-Stage Pipeline

```mermaid
flowchart TD
    S1["1. Incident Data Ingestion (TXT, LOG, CSV, JSON)"] --> S2["2. Log Processing & Anomaly Grouping"]
    S2 --> S3["3. Hindsight Memory Retrieval (Verified Resolutions & Failed Attempts)"]
    S3 --> S4["4. Groq-Powered Investigation (Evidence + Memory Context)"]
    S4 --> S5["5. Root Cause Analysis (Possible vs Confirmed + Evidence Lines)"]
    S5 --> S6["6. Safe Recommendation Generation (Deduplicated & Evidence-Gated)"]
    S6 --> S7{"7. Human Approval Gate (Approve / Modify / Reject)"}
    S7 --> S8["8. Resolution Verification (Follow-Up Logs Check)"]
    S8 -->|Resolved cleanly| S9A["9a. Retain Verified Resolution in Hindsight"]
    S8 -->|Errors persist / Failed| S9B["9b. Retain Failed Attempt & Reason in Hindsight"]
    S9A --> S10["10. Continuous Improvement on Future Incidents"]
    S9B --> S10
    S10 -.->|Recalled on next matching failure| S3
```

---

## Key Capabilities

1. **Multi-Format Incident Ingestion (`POST /api/incidents/upload`, `/api/incidents/ingest`)**
   - Supports `.txt`, `.log`, `.csv`, and `.json` / `.jsonl` log files via drag-and-drop upload or structured API ingestion.
2. **Structured Log Processing & Anomaly Detection (`backend/app/services/log_processor.py`)**
   - Extracts timestamps, severity levels, services/components, and `blk_...` / trace correlation IDs.
   - Groups related events, filters benign warnings (such as `WARN Got exception while serving` read-stream closes in HDFS), detects error/sequence anomalies, and extracts exact line-numbered log evidence.
3. **Hindsight Long-Term Memory (`backend/app/services/hindsight_memory.py`)**
   - Integrates `hindsight-client` using native async SDK operations (`aget_version`, `acreate_bank`, `aretain`, `arecall`, `areflect`, `aclose`) on a dedicated single-event-loop runner (`_HindsightLoopRunner`) for thread-safe FastAPI execution.
   - Explicitly recalls both **verified resolutions** and **failed attempts** (`recall_failed_attempts`), retaining concise incident summaries and outcomes with strict provenance tracking.
   - Falls back cleanly to local `fastembed` (`BAAI/bge-small-en-v1.5`) + keyword retrieval in SQLite (`memory_records`) when the Hindsight server is offline.
4. **Groq-Powered Root Cause Analysis & Safety Controls (`backend/app/services/groq_investigator.py`)**
   - Uses the `groq` Python SDK grounded on log evidence lines, retrieved historical memories, and matched knowledge-base runbooks, with Ollama and deterministic evidence-based fallbacks.
   - Distinguishes `possible` vs `confirmed` root causes with confidence scores and exact line references (`L1`, `L2`, ...).
   - **Failed-Attempt Learning:** Injects `prior_failed_attempts` into the investigation prompt, blocks blind repetition of previously unsuccessful actions, proposes alternative troubleshooting steps, or requires explicit justification (`repeats_failed_action`, `prior_failed_incident_id`, `prior_failed_reason`, `repeat_justification`) when re-running a step is necessary.
   - **Duplicate Filtering & Evidence Diversity:** Deduplicates overlapping steps (e.g., multiple disk I/O checks) and selects distinct, evidence-relevant diagnostic categories.
   - **Operational Action Evidence Gate:** Blocks unsupported operational actions (maintenance mode, decommissioning, restarts, safemode leave, lease recovery, config edits) unless backed by strong direct log evidence, preferring read-only diagnostic checks otherwise.
5. **Human-in-the-Loop Approval & Verification (`backend/app/services/incident_pipeline.py`)**
   - Automated command execution is disabled; developers must **Approve**, **Modify**, or **Reject** recommendations.
   - Verification checks follow-up logs and refuses to mark an incident `verified_resolved` if active error signals remain.
6. **Editorial Frontend Dashboard (`frontend/`)**
   - Clean, responsive React + Vite + Recharts UI featuring **Overview**, **Incidents**, **Log Analysis**, tabbed **Investigation** (`Summary`, `Evidence`, `Root Cause Analysis`, collapsible `Recommendations`, `Verification`, `History`), **Recommendations**, **Memory**, and **Dataset Evaluation**.

---

## Dataset Provenance & Integrity (`LogHub HDFS_v1`)

- **Source:** [LogHub HDFS_v1 (Zenodo 8196385)](https://zenodo.org/records/8196385) / [logpai/loghub](https://github.com/logpai/loghub/tree/master/HDFS)
- Original dataset files in `data/raw/HDFS_v1/` (`HDFS.log`, `preprocessed/anomaly_label.csv`, `preprocessed/Event_traces.csv`, `preprocessed/HDFS.log_templates.csv`) are **never modified**.
- `HDFS_v1` provides ground-truth `Normal`/`Anomaly` block labels without remediation steps. Troubleshooting runbooks are stored separately in `data/knowledge_base/incidents_kb.json` with explicit `source_type` and `provenance` fields (`loghub_hdfs_v1`, `documented_postmortem`, `synthetic`, `uploaded_log`).

---

## Verified Benchmark & Test Results

### 1. LogHub `HDFS_v1` & Pipeline Evaluation (`scripts/run_evaluation.py`)

Measured on **600** untruncated block traces (**150** Anomaly, **450** Normal) extracted from **11,175,629** lines of `HDFS.log` plus the 5-case labelled RCA benchmark:

| Metric | Measured Result | Scope / Notes |
| --- | --- | --- |
| **HDFS_v1 Precision** | **98.04%** (`0.9804`) | `TP=150, FP=3, TN=447, FN=0` across 600 blocks |
| **HDFS_v1 Recall** | **100.00%** (`1.0000`) | Zero missed anomaly blocks in the 600-block subset |
| **HDFS_v1 F1-Score** | **99.01%** (`0.9901`) | `1.04s–2.35s` evaluation time |
| **HDFS_v1 Accuracy** | **99.50%** (`0.9950`) | `597 / 600` correct |
| **Root Cause Accuracy** | **100%** (`5 / 5`) | Labelled RCA benchmark suite |
| **Safety Gate Pass Rate** | **100%** (`5 / 5`) | Rationale + human-approval gating verified |
| **Memory Recall Latency** | **241.68 ms** avg (`395.71 ms` p95) | Local `BAAI/bge-small-en-v1.5` fallback (`17.2s` avg on live Hindsight Docker TEMPR) |
| **Static KB Retrieval `P@3` / `MRR@5`** | `1.00 / 1.00` (clean KB) · `0.50 / 0.375` (with live incidents) | When real incidents exist in Hindsight, live recall surfaces similar past incidents ahead of static KB entries |

### 2. Automated Test Suite (`pytest`)
- **12 / 12 tests passing** across `backend/tests/`:
  - `test_pipeline.py` — multi-format ingestion, grouping, verification guard, repeat memory recall
  - `test_hindsight_integration.py` — single-loop async/threadpool safety and live Hindsight `1.3.2` health/retain/recall
  - `test_failed_attempt_learning.py` — failed-attempt recall, Groq prompt injection, blind-repeat replacement, justified-repeat gating
  - `test_recommendation_dedup.py` — duplicate recommendation filtering and evidence-driven step diversity
  - `test_operational_safety.py` — blocking unsupported maintenance/decommissioning/restarts in favor of read-only checks

---

## Configuration & Setup

1. **Create `.env` from the template:**
   ```powershell
   Copy-Item .env.example .env
   ```
2. **Configure Free-Tier External Services (Optional):**
   - **Groq API:** Create a free key at https://console.groq.com/keys and set `GROQ_API_KEY=...` (and `GROQ_MODEL`, e.g., `llama-3.3-70b-versatile` or `openai/gpt-oss-120b`) in `.env`.
   - **Hindsight Server (Self-Hosted via Docker):**
     Run the official Hindsight memory server (`ghcr.io/vectorize-io/hindsight:latest`) locally via Docker (`8888` = API, `9999` = Hindsight Web UI):
     ```powershell
     docker run -d --name hindsight --restart unless-stopped `
       -p 8888:8888 -p 9999:9999 `
       -e HINDSIGHT_API_LLM_PROVIDER=groq `
       -e HINDSIGHT_API_LLM_GROQ_SERVICE_TIER=on_demand `
       -e HINDSIGHT_API_LLM_API_KEY=$env:GROQ_API_KEY `
       -v "$env:USERPROFILE\.hindsight-docker:/home/hindsight/.pg0" `
       ghcr.io/vectorize-io/hindsight:latest
     ```
     - Verify the Hindsight Docker container is healthy:
       ```powershell
       curl.exe http://127.0.0.1:8888/health
       ```
     - Set `HINDSIGHT_BASE_URL=http://127.0.0.1:8888` in `.env` (`HINDSIGHT_API_LLM_GROQ_SERVICE_TIER=on_demand` avoids Groq's `service_tier: auto` error on standard/free-tier orgs). If the Docker container is stopped or unreachable, **IncidentOps AI** automatically falls back to local `fastembed` embeddings.

---

## Running the Application

### 1. Download & Evaluate Dataset (first time)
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
npm install
npm run dev
```
Open `http://localhost:5173`.

### 4. Run Tests & Production Frontend Build
```powershell
.venv\Scripts\python.exe -m pytest backend/tests/ -v
cd frontend; npm run build
```
