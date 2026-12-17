"""Real empirical evaluation suite measuring anomaly detection, retrieval, RCA, and latency."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.db.models import EvaluationRun
from app.services.groq_investigator import investigate_incident
from app.services.hdfs_dataset import evaluate_hdfs_anomaly_detection, get_hdfs_dataset_status
from app.services.hindsight_memory import get_memory_service
from app.services.kb_loader import seed_kb_into_memory
from app.services.log_processor import process_logs

LABELLED_RCA_CASES: List[Dict[str, Any]] = [
    {
        "case_id": "RCA-01",
        "expected_kb": "kb-KB-DOC-001",
        "expected_keywords": ["pipeline", "socket", "timeout", "disk", "network"],
        "expected_label": "Anomaly",
        "log": (
            "081109 203615 148 INFO dfs.DataNode$DataXceiver: Receiving block blk_-1608999687919862906 src: /10.250.19.102:54106 dest: /10.250.19.102:50010\n"
            "081109 203645 148 WARN dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_-1608999687919862906 Exception java.net.SocketTimeoutException: 60000 millis timeout\n"
            "081109 203645 148 ERROR dfs.DataNode$DataXceiver: writeBlock blk_-1608999687919862906 received exception java.io.IOException: Connection reset by peer"
        ),
    },
    {
        "case_id": "RCA-02",
        "expected_kb": "kb-KB-DOC-004",
        "expected_keywords": ["checksum", "corrupt", "block", "disk"],
        "expected_label": "Anomaly",
        "log": (
            "081110 101500 201 INFO dfs.DataNode$DataXceiver: Serving block blk_7503483334202473044 to /10.251.30.12\n"
            "081110 101501 201 ERROR dfs.DataNode$DataXceiver: Got error while serving blk_7503483334202473044: org.apache.hadoop.fs.ChecksumException: Checksum error at 1048576"
        ),
    },
    {
        "case_id": "RCA-03",
        "expected_kb": "kb-KB-DOC-003",
        "expected_keywords": ["space", "safemode", "storage", "disk"],
        "expected_label": "Anomaly",
        "log": (
            "081110 112200 102 ERROR dfs.FSNamesystem: SafeModeException: Cannot create file /user/data/part-001. Name node is in safe mode.\n"
            "081110 112201 102 FATAL dfs.FSEditLog: Unable to flush edit log: java.io.IOException: No space left on device"
        ),
    },
    {
        "case_id": "RCA-04",
        "expected_kb": "kb-KB-SYN-002",
        "expected_keywords": ["pool", "lock", "database", "transaction"],
        "expected_label": "Anomaly",
        "log": (
            '{"timestamp": "2026-12-16T10:01:00Z", "level": "ERROR", "service": "payment-api", "message": "HTTP 503 Service Unavailable: SQLAlchemy QueuePool limit of size 10 overflow 20 reached, connection timed out"}\n'
            '{"timestamp": "2026-12-16T10:01:02Z", "level": "WARN", "service": "payment-api", "message": "Slow query deadlock detected on orders table"}'
        ),
    },
    {
        "case_id": "RCA-05-NORMAL",
        "expected_kb": None,
        "expected_keywords": ["normal", "no failure"],
        "expected_label": "Normal",
        "log": (
            "081109 203518 143 INFO dfs.DataNode$DataXceiver: Receiving block blk_-3544583377289625738 src: /10.250.10.6:40524 dest: /10.250.10.6:50010\n"
            "081109 203519 145 INFO dfs.DataNode$PacketResponder: PacketResponder 0 for block blk_-3544583377289625738 terminating\n"
            "081109 203519 145 INFO dfs.DataNode$DataXceiver: Received block blk_-3544583377289625738 of size 67108864 from /10.250.10.6"
        ),
    },
]


def run_full_evaluation(db: Session) -> Dict[str, Any]:
    """Run all empirical benchmarks and persist the EvaluationRun record."""
    seed_kb_into_memory(db)
    memory = get_memory_service()

    # 1. HDFS_v1 anomaly detection evaluation (if dataset preprocessed)
    hdfs_status = get_hdfs_dataset_status()
    hdfs_metrics: Dict[str, Any]
    if hdfs_status["processed_available"]:
        hdfs_metrics = evaluate_hdfs_anomaly_detection()
    else:
        hdfs_metrics = {
            "dataset": "LogHub HDFS_v1",
            "available": False,
            "note": "HDFS_v1 subset not yet preprocessed; run POST /api/dataset/hdfs/preprocess first.",
        }

    # 2. Retrieval quality + Latency + Root Cause Accuracy + Recommendation Quality on labelled cases
    latencies_ms: List[float] = []
    retrieval_hits_at_3 = 0
    retrieval_total = 0
    mrr_sum = 0.0
    rca_correct = 0
    rec_quality_passes = 0

    case_results: List[Dict[str, Any]] = []
    for case in LABELLED_RCA_CASES:
        bundle = process_logs(case["log"])
        t0 = time.perf_counter()
        recall = memory.recall_similar(db, query=f"{bundle.summary_text} {case['log'][:400]}", limit=5)
        lat_ms = round((time.perf_counter() - t0) * 1000, 2)
        latencies_ms.append(lat_ms)

        recalled_docs = [r.get("document_id") for r in recall["results"]]
        if case["expected_kb"]:
            retrieval_total += 1
            if case["expected_kb"] in recalled_docs[:3]:
                retrieval_hits_at_3 += 1
            if case["expected_kb"] in recalled_docs:
                rank = recalled_docs.index(case["expected_kb"]) + 1
                mrr_sum += 1.0 / rank

        inv = investigate_incident(bundle=bundle, recalled_memories=recall["results"])
        causes_text = " ".join(
            (rc.get("cause", "") + " " + rc.get("reasoning", "")).lower()
            for rc in inv.get("root_causes", [])
        )
        matched_kw = any(kw in causes_text for kw in case["expected_keywords"])
        label_ok = bundle.predicted_label == case["expected_label"]
        if matched_kw and label_ok:
            rca_correct += 1

        # Recommendation quality: non-empty, rationale present, medium/high risk steps require human approval
        recs = inv.get("recommendations", [])
        quality_ok = bool(recs) and all(
            bool(r.get("action")) and bool(r.get("rationale")) and (
                r.get("risk_level") == "low"
                or any("approval" in p.lower() for p in r.get("prerequisites", []))
            )
            for r in recs
        )
        if quality_ok:
            rec_quality_passes += 1

        case_results.append({
            "case_id": case["case_id"],
            "expected_label": case["expected_label"],
            "predicted_label": bundle.predicted_label,
            "expected_kb": case["expected_kb"],
            "top_recalled_docs": recalled_docs[:3],
            "rca_match": matched_kw and label_ok,
            "recommendation_safety_pass": quality_ok,
            "retrieval_latency_ms": lat_ms,
        })

    avg_latency = round(sum(latencies_ms) / max(1, len(latencies_ms)), 2)
    sorted_lat = sorted(latencies_ms)
    p95_latency = sorted_lat[min(len(sorted_lat) - 1, int(0.95 * len(sorted_lat)))] if sorted_lat else 0.0

    metrics = {
        "hdfs_anomaly_detection": hdfs_metrics,
        "retrieval_quality": {
            "labelled_queries": retrieval_total,
            "precision_at_3": round(retrieval_hits_at_3 / max(1, retrieval_total), 4),
            "mrr_at_5": round(mrr_sum / max(1, retrieval_total), 4),
            "embedding_backend": memory.check_health().get("mode"),
        },
        "root_cause_accuracy": {
            "total_cases": len(LABELLED_RCA_CASES),
            "correct_cases": rca_correct,
            "accuracy": round(rca_correct / len(LABELLED_RCA_CASES), 4),
        },
        "recommendation_quality": {
            "total_cases": len(LABELLED_RCA_CASES),
            "safety_and_rationale_pass_count": rec_quality_passes,
            "pass_rate": round(rec_quality_passes / len(LABELLED_RCA_CASES), 4),
        },
        "memory_performance": {
            "avg_recall_latency_ms": avg_latency,
            "p95_recall_latency_ms": p95_latency,
        },
        "case_details": case_results,
    }

    run = EvaluationRun(
        run_name="Full Incident Pipeline Benchmark",
        dataset_name="LogHub HDFS_v1 + Labelled RCA Suite",
        sample_count=hdfs_metrics.get("sample_count", len(LABELLED_RCA_CASES)),
        metrics_json=metrics,
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    return {
        "id": run.id,
        "run_name": run.run_name,
        "dataset_name": run.dataset_name,
        "sample_count": run.sample_count,
        "metrics": metrics,
        "created_at": run.created_at.isoformat(),
    }
