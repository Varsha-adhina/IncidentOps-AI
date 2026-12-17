"""Preprocessing and evaluation pipeline for the LogHub HDFS_v1 dataset.

Reads original HDFS_v1 files read-only without modifying them, groups raw logs into
block-level sequences (`blk_...`), preserves ground-truth `Normal`/`Anomaly` labels
from `anomaly_label.csv`, enriches with `Event_traces.csv` and `HDFS_templates.csv`,
and measures real anomaly detection precision, recall, and F1-score.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from app.core.config import get_settings
from app.services.log_processor import BLOCK_ID_RE, process_logs


def _resolve_dataset_files(raw_dir: Path) -> Dict[str, Optional[Path]]:
    """Locate HDFS_v1 files regardless of nested folder layout inside the zip."""
    if not raw_dir.exists():
        return {"log": None, "labels": None, "traces": None, "templates": None}

    def find_first(patterns: List[str]) -> Optional[Path]:
        for pat in patterns:
            matches = list(raw_dir.rglob(pat))
            if matches:
                return matches[0]
        return None

    return {
        "log": find_first(["HDFS.log"]),
        "labels": find_first(["anomaly_label.csv"]),
        "traces": find_first(["Event_traces.csv"]),
        "templates": find_first(["HDFS_templates.csv", "HDFS.log_templates.csv", "*templates*.csv"]),
    }


def get_hdfs_dataset_status() -> Dict[str, Any]:
    settings = get_settings()
    raw_dir = Path(settings.hdfs_raw_dir)
    processed_file = Path(settings.hdfs_processed_dir) / "hdfs_subset.json"
    files = _resolve_dataset_files(raw_dir)
    return {
        "raw_dir": str(raw_dir),
        "raw_available": bool(files["log"] and files["labels"]),
        "files": {k: (str(v) if v else None) for k, v in files.items()},
        "processed_subset_path": str(processed_file),
        "processed_available": processed_file.exists(),
        "configured_subset_blocks": settings.hdfs_subset_blocks,
        "configured_anomaly_ratio": settings.hdfs_anomaly_ratio,
        "configured_max_raw_lines": settings.hdfs_max_raw_lines,
    }


def preprocess_hdfs_subset(
    max_blocks: Optional[int] = None,
    anomaly_ratio: Optional[float] = None,
    max_raw_lines: Optional[int] = None,
) -> Dict[str, Any]:
    """Build a configurable block-grouped subset of HDFS_v1 preserving original labels."""
    settings = get_settings()
    raw_dir = Path(settings.hdfs_raw_dir)
    processed_dir = Path(settings.hdfs_processed_dir)
    processed_dir.mkdir(parents=True, exist_ok=True)

    n_blocks = max_blocks or settings.hdfs_subset_blocks
    target_anom_ratio = anomaly_ratio if anomaly_ratio is not None else settings.hdfs_anomaly_ratio
    line_cap = max_raw_lines or settings.hdfs_max_raw_lines

    files = _resolve_dataset_files(raw_dir)
    if not files["log"] or not files["labels"]:
        raise FileNotFoundError(
            f"HDFS_v1 dataset files not found in {raw_dir}. Run scripts/download_hdfs.py first."
        )

    # 1. Load ground-truth block labels (Normal / Anomaly)
    labels_df = pd.read_csv(files["labels"])
    label_map: Dict[str, str] = dict(zip(labels_df["BlockId"].astype(str), labels_df["Label"].astype(str)))

    # 2. Load templates metadata if available
    templates: List[Dict[str, str]] = []
    if files["templates"]:
        tdf = pd.read_csv(files["templates"])
        templates = tdf.head(100).to_dict(orient="records")

    # 3. Load Event_traces.csv subset if available (for sequence/latency metadata)
    trace_map: Dict[str, Dict[str, Any]] = {}
    if files["traces"]:
        for chunk in pd.read_csv(files["traces"], chunksize=50000):
            for _, row in chunk.iterrows():
                bid = str(row.get("BlockId", ""))
                if bid:
                    trace_map[bid] = {
                        "features": str(row.get("Features", "")),
                        "latency": row.get("Latency"),
                        "time_interval": row.get("TimeInterval"),
                    }
            if len(trace_map) >= n_blocks * 6:
                break

    # 4. Two-phase bounded scan of HDFS.log (read-only) so selected block lifecycles are complete:
    # Phase A: discover candidate block IDs appearing early in the log
    scan_cap = max(line_cap, 2000000)
    discovery_lines = min(300000, scan_cap)
    seen_order: Dict[str, int] = {}
    total_lines_scanned = 0

    with files["log"].open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            total_lines_scanned += 1
            m = BLOCK_ID_RE.search(line)
            if m:
                bid = m.group(1)
                if bid in label_map and bid not in seen_order:
                    seen_order[bid] = total_lines_scanned
            if total_lines_scanned >= discovery_lines and sum(
                1 for b in seen_order if label_map.get(b) == "Anomaly"
            ) >= int(n_blocks * target_anom_ratio):
                break

    anomaly_candidates = [b for b in seen_order if label_map.get(b) == "Anomaly"]
    normal_candidates = [b for b in seen_order if label_map.get(b) == "Normal"]

    target_anom_count = max(1, int(n_blocks * target_anom_ratio))
    selected_anom = anomaly_candidates[:target_anom_count]
    remaining_slots = max(0, n_blocks - len(selected_anom))
    selected_norm = normal_candidates[:remaining_slots]
    selected_ids = selected_anom + selected_norm
    selected_set = set(selected_ids)

    # Phase B: collect complete lines for the selected block IDs across HDFS.log
    scan_cap = max_raw_lines if max_raw_lines is not None else 12000000
    block_lines: Dict[str, List[str]] = defaultdict(list)
    total_lines_scanned = 0
    with files["log"].open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            total_lines_scanned += 1
            if "blk_" in line:
                m = BLOCK_ID_RE.search(line)
                if m:
                    bid = m.group(1)
                    if bid in selected_set:
                        block_lines[bid].append(line.rstrip("\r\n"))
            if total_lines_scanned >= scan_cap:
                break

    records: List[Dict[str, Any]] = []
    for bid in selected_ids:
        raw_lines = block_lines[bid]
        trace_info = trace_map.get(bid, {})
        records.append({
            "block_id": bid,
            "original_label": label_map[bid],
            "source_type": "loghub_hdfs_v1",
            "dataset_origin": "HDFS_v1",
            "provenance": "LogHub HDFS_v1 (Zenodo 8196385 / logpai/loghub) - original label preserved; no official remediation labels exist in dataset.",
            "line_count": len(raw_lines),
            "event_trace": trace_info.get("features", ""),
            "raw_log": "\n".join(raw_lines),
        })

    out_payload = {
        "dataset": "LogHub HDFS_v1",
        "source_url": "https://zenodo.org/records/8196385",
        "total_lines_scanned": total_lines_scanned,
        "total_labels_in_csv": len(label_map),
        "selected_blocks": len(records),
        "anomaly_blocks": len(selected_anom),
        "normal_blocks": len(selected_norm),
        "template_count": len(templates),
        "templates_sample": templates[:25],
        "records": records,
    }
    out_path = processed_dir / "hdfs_subset.json"
    out_path.write_text(json.dumps(out_payload, indent=2), encoding="utf-8")
    return {
        "processed_path": str(out_path),
        "total_lines_scanned": total_lines_scanned,
        "selected_blocks": len(records),
        "anomaly_blocks": len(selected_anom),
        "normal_blocks": len(selected_norm),
        "template_count": len(templates),
    }


def load_processed_hdfs_subset() -> Dict[str, Any]:
    settings = get_settings()
    out_path = Path(settings.hdfs_processed_dir) / "hdfs_subset.json"
    if not out_path.exists():
        raise FileNotFoundError("Processed HDFS subset not found. Run preprocessing first.")
    return json.loads(out_path.read_text(encoding="utf-8"))


def evaluate_hdfs_anomaly_detection(limit: Optional[int] = None) -> Dict[str, Any]:
    """Run the log processor on the preserved-label HDFS_v1 subset and compute real metrics."""
    payload = load_processed_hdfs_subset()
    records = payload.get("records", [])
    if limit:
        records = records[:limit]

    tp = fp = tn = fn = 0
    started = time.perf_counter()
    sample_errors: List[Dict[str, Any]] = []

    for rec in records:
        bundle = process_logs(rec["raw_log"], filename=f"{rec['block_id']}.log", explicit_format="log")
        truth = rec["original_label"]
        pred = bundle.predicted_label
        if truth == "Anomaly" and pred == "Anomaly":
            tp += 1
        elif truth == "Normal" and pred == "Anomaly":
            fp += 1
            if len(sample_errors) < 5:
                sample_errors.append({"block_id": rec["block_id"], "truth": truth, "pred": pred, "score": bundle.anomaly_score})
        elif truth == "Normal" and pred == "Normal":
            tn += 1
        else:
            fn += 1
            if len(sample_errors) < 5:
                sample_errors.append({"block_id": rec["block_id"], "truth": truth, "pred": pred, "score": bundle.anomaly_score})

    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    accuracy = (tp + tn) / max(1, tp + fp + tn + fn)

    return {
        "dataset": "LogHub HDFS_v1",
        "sample_count": len(records),
        "confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1_score": round(f1, 4),
        "accuracy": round(accuracy, 4),
        "elapsed_ms": elapsed_ms,
        "misclassified_samples": sample_errors,
    }
