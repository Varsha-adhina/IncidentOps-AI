# Demonstration Scenarios & Measured Evaluation Results

## Demonstration Walkthroughs

### Scenario 1: Real LogHub HDFS_v1 Block Analysis (with Preserved Ground-Truth Labels)
1. Start the backend and frontend (`uvicorn` on `:8000`, `npm run dev` on `:5173`).
2. Open **HDFS_v1 & Evaluation** in the sidebar.
3. Click **Import 4 HDFS Anomaly Blocks** (or **Import Mixed HDFS Blocks**).
4. Open any imported incident in **Investigation**:
   - Inspect **Provenance**: explicitly labelled `loghub_hdfs_v1` (`LogHub HDFS_v1 (Zenodo 8196385 / logpai/loghub)`), showing `Dataset Truth: Anomaly` alongside `Pred: Anomaly`.
   - Inspect **Relevant Log Evidence** with exact `line_number` references (`L1`, `L2`, ...), highlighted anomaly signals, and grouped `blk_...` IDs.
   - Inspect **Possible vs Confirmed Root Causes** citing exact evidence lines and matching documented Apache HDFS runbooks (`KB-DOC-001` through `KB-DOC-004`).

### Scenario 2: Multi-Format Ingestion (JSON / CSV / TXT) & Human-in-the-Loop Approval
1. Open **Upload Logs** and click **Synthetic DB Pool Exhaustion (.json)** (or upload a `.csv` / `.txt` / `.log` file).
2. Click **Ingest & Investigate Incident**.
3. Review the recommended troubleshooting steps under **Section 7 (Human Approval Required)**.
4. Click **Modify** or **Approve** on Step 1 and **Reject** on an unneeded step; observe the audit trail update without executing any destructive commands automatically.

### Scenario 3: Verification Guard & Continuous Learning in Hindsight
1. Under **Section 8 (Resolution Verification)**, select *Confirmed Resolved* and paste follow-up logs that still contain an `ERROR` / `SocketTimeoutException`.
   - **Expected behavior**: The verification guard refuses to mark the incident `resolved`, sets `verification_status = needs_further_action`, and logs the failed attempt into memory.
2. Submit clean follow-up verification logs and a resolution summary.
   - **Expected behavior**: Status updates to `resolved` / `verified_resolved`, and a `verified_resolution` memory record is retained in Hindsight (or local embedding fallback when the Hindsight server is offline).
3. Ingest a new incident with similar symptoms (`writeBlock` + `SocketTimeoutException`):
   - **Expected behavior**: **Section 5 (Similar Historical Incidents)** and **Section 6 (Previously Successful Solutions)** surface the verified resolution from Scenario 3.

## Measured Evaluation Results (Observed Run)

Executed via `.venv\Scripts\python.exe scripts/run_evaluation.py` on the 600-block `LogHub HDFS_v1` subset (extracted from `11,175,629` lines of `HDFS.log`) and the 5-case labelled RCA benchmark:

| Metric | Measured Result | Scope |
| --- | --- | --- |
| HDFS_v1 Anomaly Precision | **0.9804 (98.04%)** | 600 blocks (150 Anomaly, 450 Normal), `TP=150, FP=3, TN=447, FN=0` |
| HDFS_v1 Anomaly Recall | **1.0000 (100.00%)** | 600 blocks |
| HDFS_v1 Anomaly F1-Score | **0.9901 (99.01%)** | 600 blocks (`1037.19 ms` total parse time) |
| Similar Incident Retrieval (P@3 / MRR@5) | **1.0000 / 1.0000** | 4 labelled retrieval queries (`BAAI/bge-small-en-v1.5` local embeddings) |
| Root Cause Accuracy | **1.0000 (5/5)** | 5 labelled test cases (`RCA-01`..`RCA-04`, `RCA-05-NORMAL`) |
| Recommendation Safety Gate Pass Rate | **1.0000 (5/5)** | Human approval required on all medium/high risk steps |
| Memory Recall Latency (Avg / p95) | **241.68 ms / 395.71 ms** | Measured in local embedding fallback mode (`HINDSIGHT_MODE=auto`, server offline) |
