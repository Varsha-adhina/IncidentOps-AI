"""Structured log ingestion, parsing, grouping, and anomaly detection."""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

BLOCK_ID_RE = re.compile(r"(blk_-?\d+)")
HDFS_LINE_RE = re.compile(
    r"^(?P<date>\d{6})\s+(?P<time>\d{6})\s+(?P<pid>\d+)\s+(?P<level>INFO|WARN|WARNING|ERROR|FATAL|DEBUG)\s+(?P<component>[^:]+):\s*(?P<message>.*)$"
)
ISO_LINE_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?Z?)\s+(?:\[?(?P<level>INFO|WARN|WARNING|ERROR|FATAL|CRITICAL|DEBUG)\]?)\s*(?:(?P<component>[a-zA-Z0-9_.$/-]+)[:\s-]+)?(?P<message>.*)$",
    re.IGNORECASE,
)
GENERIC_LEVEL_RE = re.compile(r"\b(FATAL|CRITICAL|ERROR|WARN|WARNING|INFO|DEBUG)\b", re.IGNORECASE)

ANOMALY_PATTERNS: List[Tuple[str, re.Pattern[str], float, str]] = [
    ("exception_trace", re.compile(r"(?:Exception|Error:|Throwable|Traceback|Unexpected error)", re.IGNORECASE), 0.35, "Unhandled exception, error, or stack trace signal"),
    ("network_timeout", re.compile(r"(?:SocketTimeoutException|timed?\s*out|Connection reset|Connection refused|EOFException|Unexpected EOF|Interrupted)", re.IGNORECASE), 0.35, "Network, RPC, or responder thread interruption/timeout"),
    ("write_pipeline_failure", re.compile(r"(?:writeBlock.*received exception|PacketResponder.*Exception|Failed to transfer|Receiving block.*failed|Exception writing block|Exception in receiveBlock|Receiving empty packet)", re.IGNORECASE), 0.40, "HDFS DataNode replication pipeline failure"),
    ("checksum_or_corruption", re.compile(r"(?:ChecksumException|corrupt|invalid block|Block.*is not valid|BlockInfo not found)", re.IGNORECASE), 0.45, "Data checksum mismatch, missing metadata, or block corruption"),
    ("resource_exhaustion", re.compile(r"(?:No space left on device|OutOfMemoryError|QueuePool limit|too many open files|SafeModeException)", re.IGNORECASE), 0.45, "Storage, memory, or pool resource exhaustion"),
    ("block_lifecycle_abort", re.compile(r"(?:Redundant addStoredBlock|does not belong to any file|Adding an already existing block|PendingReplicationMonitor timed out|Serving block .* failed|Reopen Block)", re.IGNORECASE), 0.45, "Inconsistent or aborted HDFS block replication lifecycle"),
    ("http_5xx", re.compile(r"\b50[0-9]\b|Service Unavailable|Gateway Timeout", re.IGNORECASE), 0.30, "Upstream HTTP 5xx service failure"),
]

NORMAL_HDFS_SIGNALS = (
    "Receiving block",
    "Received block",
    "PacketResponder",
    "terminating",
    "NameSystem.allocateBlock",
    "NameSystem.addStoredBlock: blockMap updated",
)


@dataclass
class ParsedLogEvent:
    line_number: int
    timestamp: str
    severity: str
    service: str
    message: str
    raw_line: str
    block_id: Optional[str] = None
    template_id: Optional[str] = None
    is_anomaly_signal: bool = False
    matched_patterns: List[str] = field(default_factory=list)


@dataclass
class ProcessedLogBundle:
    log_format: str
    total_events: int
    error_events: int
    predicted_label: str  # "Anomaly" | "Normal"
    anomaly_score: float
    severity: str  # "critical" | "high" | "medium" | "low"
    primary_service: str
    block_ids: List[str]
    grouped_incidents: List[Dict[str, Any]]
    anomalous_patterns: List[Dict[str, Any]]
    events: List[ParsedLogEvent]
    evidence_events: List[ParsedLogEvent]
    summary_text: str


def _normalize_severity(raw: Optional[str], message: str) -> str:
    lvl = (raw or "").strip().upper()
    if lvl in {"FATAL", "CRITICAL"}:
        return "FATAL"
    if lvl in {"ERROR", "ERR"}:
        return "ERROR"
    if lvl in {"WARN", "WARNING"}:
        return "WARN"
    if lvl in {"INFO", "DEBUG"}:
        return lvl
    m = GENERIC_LEVEL_RE.search(message)
    if m:
        found = m.group(1).upper()
        return "WARN" if found == "WARNING" else found
    if any(p.search(message) for _, p, _, _ in ANOMALY_PATTERNS):
        return "ERROR"
    return "INFO"


def _detect_format(filename: Optional[str], content: str) -> str:
    if filename:
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext in {"txt", "log", "csv", "json", "jsonl"}:
            return "json" if ext == "jsonl" else ext
    stripped = content.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        return "json"
    first_line = stripped.splitlines()[0] if stripped.splitlines() else ""
    if "," in first_line and any(h in first_line.lower() for h in ("timestamp", "level", "message", "severity", "service", "blockid", "content")):
        return "csv"
    return "log"


def _parse_json_records(content: str) -> List[Dict[str, Any]]:
    stripped = content.strip()
    if not stripped:
        return []
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, list):
            return [r for r in parsed if isinstance(r, dict)]
        if isinstance(parsed, dict):
            for key in ("logs", "events", "records", "items"):
                if isinstance(parsed.get(key), list):
                    return [r for r in parsed[key] if isinstance(r, dict)]
            return [parsed]
    except json.JSONDecodeError:
        pass
    records: List[Dict[str, Any]] = []
    for line in stripped.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                records.append(obj)
        except json.JSONDecodeError:
            records.append({"message": line})
    return records


def _extract_event_from_dict(idx: int, row: Dict[str, Any]) -> ParsedLogEvent:
    lowered = {str(k).lower(): v for k, v in row.items()}
    ts = str(lowered.get("timestamp") or lowered.get("time") or lowered.get("date") or lowered.get("@timestamp") or "")
    service = str(lowered.get("service") or lowered.get("component") or lowered.get("logger") or lowered.get("source") or "application")
    msg = str(lowered.get("message") or lowered.get("content") or lowered.get("msg") or lowered.get("error") or json.dumps(row))
    raw_lvl = str(lowered.get("severity") or lowered.get("level") or lowered.get("lvl") or "")
    severity = _normalize_severity(raw_lvl, msg)
    block_val = lowered.get("block_id") or lowered.get("blockid") or lowered.get("trace_id") or lowered.get("request_id")
    if not block_val:
        m = BLOCK_ID_RE.search(msg)
        block_val = m.group(1) if m else None
    template_id = lowered.get("eventid") or lowered.get("template_id")
    raw_line = json.dumps(row, ensure_ascii=False)
    return _score_event(
        ParsedLogEvent(
            line_number=idx,
            timestamp=ts,
            severity=severity,
            service=service,
            message=msg,
            raw_line=raw_line,
            block_id=str(block_val) if block_val else None,
            template_id=str(template_id) if template_id else None,
        )
    )


def _score_event(ev: ParsedLogEvent) -> ParsedLogEvent:
    # In HDFS, WARN "Got exception while serving ... to ..." is a normal client read-close event
    if ev.severity == "WARN" and "Got exception while serving" in ev.message:
        ev.matched_patterns = []
        ev.is_anomaly_signal = False
        return ev

    matched: List[str] = []
    text = f"{ev.severity} {ev.message}"
    for name, regex, _, _ in ANOMALY_PATTERNS:
        if regex.search(text):
            matched.append(name)
    if ev.severity in {"ERROR", "FATAL", "CRITICAL"} and not matched:
        matched.append("error_severity_level")
    ev.matched_patterns = matched
    ev.is_anomaly_signal = len(matched) > 0 or ev.severity in {"ERROR", "FATAL", "CRITICAL"}
    return ev


def _parse_text_line(idx: int, line: str) -> ParsedLogEvent:
    m_hdfs = HDFS_LINE_RE.match(line)
    if m_hdfs:
        ts = f"{m_hdfs.group('date')} {m_hdfs.group('time')}"
        msg = m_hdfs.group("message")
        block_match = BLOCK_ID_RE.search(msg)
        return _score_event(
            ParsedLogEvent(
                line_number=idx,
                timestamp=ts,
                severity=_normalize_severity(m_hdfs.group("level"), msg),
                service=m_hdfs.group("component").strip(),
                message=msg,
                raw_line=line,
                block_id=block_match.group(1) if block_match else None,
            )
        )

    m_iso = ISO_LINE_RE.match(line)
    if m_iso:
        msg = m_iso.group("message")
        block_match = BLOCK_ID_RE.search(msg)
        return _score_event(
            ParsedLogEvent(
                line_number=idx,
                timestamp=m_iso.group("ts"),
                severity=_normalize_severity(m_iso.group("level"), msg),
                service=(m_iso.group("component") or "application").strip(),
                message=msg,
                raw_line=line,
                block_id=block_match.group(1) if block_match else None,
            )
        )

    block_match = BLOCK_ID_RE.search(line)
    return _score_event(
        ParsedLogEvent(
            line_number=idx,
            timestamp="",
            severity=_normalize_severity(None, line),
            service="application",
            message=line,
            raw_line=line,
            block_id=block_match.group(1) if block_match else None,
        )
    )


def _detect_hdfs_sequence_anomalies(events: List[ParsedLogEvent]) -> Tuple[float, List[Dict[str, Any]]]:
    """Check HDFS block sequence invariants (incomplete writes, redundant blocks, exceptions)."""
    if not events:
        return 0.0, []

    extra_patterns: List[Dict[str, Any]] = []
    score_boost = 0.0

    # Group by block_id when available
    blocks: Dict[str, List[ParsedLogEvent]] = defaultdict(list)
    for ev in events:
        if ev.block_id:
            blocks[ev.block_id].append(ev)

    for blk, blk_events in blocks.items():
        joined = "\n".join(e.message for e in blk_events)
        has_alloc_or_recv = ("allocateBlock" in joined) or ("Receiving block" in joined)
        has_packet_term = "PacketResponder" in joined and "terminating" in joined
        has_received = "Received block" in joined
        has_delete = "ask " in joined and " to delete " in joined
        has_exception = any(e.is_anomaly_signal for e in blk_events)

        if has_alloc_or_recv and not has_exception and not has_received and not has_packet_term and len(blk_events) <= 2:
            score_boost = max(score_boost, 0.45)
            extra_patterns.append({
                "pattern": "incomplete_block_sequence",
                "description": f"Block {blk} started allocation/receive without completion or PacketResponder termination",
                "count": 1,
                "sample_lines": [e.line_number for e in blk_events[:3]],
            })
        if has_delete and len(blk_events) < 4:
            score_boost = max(score_boost, 0.35)
            extra_patterns.append({
                "pattern": "premature_block_deletion",
                "description": f"Block {blk} marked for deletion with short lifecycle ({len(blk_events)} events)",
                "count": 1,
                "sample_lines": [e.line_number for e in blk_events if "delete" in e.message][:3],
            })
    return score_boost, extra_patterns


def process_logs(
    content: str,
    filename: Optional[str] = None,
    explicit_format: Optional[str] = None,
    max_evidence_lines: int = 80,
) -> ProcessedLogBundle:
    """Parse raw TXT/LOG/CSV/JSON logs, group related events, and detect anomalies."""
    fmt = (explicit_format or _detect_format(filename, content)).lower()
    events: List[ParsedLogEvent] = []

    if fmt == "json":
        rows = _parse_json_records(content)
        for idx, row in enumerate(rows, start=1):
            events.append(_extract_event_from_dict(idx, row))
    elif fmt == "csv":
        reader = csv.DictReader(io.StringIO(content))
        for idx, row in enumerate(reader, start=1):
            events.append(_extract_event_from_dict(idx, dict(row)))
    else:
        for idx, raw_line in enumerate(content.splitlines(), start=1):
            line = raw_line.strip()
            if not line:
                continue
            events.append(_parse_text_line(idx, line))

    if not events:
        return ProcessedLogBundle(
            log_format=fmt,
            total_events=0,
            error_events=0,
            predicted_label="Normal",
            anomaly_score=0.0,
            severity="low",
            primary_service="unknown",
            block_ids=[],
            grouped_incidents=[],
            anomalous_patterns=[],
            events=[],
            evidence_events=[],
            summary_text="No parseable log events found in input.",
        )

    # Aggregate pattern occurrences
    pattern_desc = {name: desc for name, _, _, desc in ANOMALY_PATTERNS}
    pattern_weight = {name: weight for name, _, weight, _ in ANOMALY_PATTERNS}
    pattern_lines: Dict[str, List[int]] = defaultdict(list)
    for ev in events:
        for pat in ev.matched_patterns:
            pattern_lines[pat].append(ev.line_number)

    anomalous_patterns: List[Dict[str, Any]] = []
    max_pat_weight = 0.0
    for pat, lines in sorted(pattern_lines.items(), key=lambda x: -len(x[1])):
        w = pattern_weight.get(pat, 0.25)
        max_pat_weight = max(max_pat_weight, w)
        anomalous_patterns.append({
            "pattern": pat,
            "description": pattern_desc.get(pat, "Error or warning severity log signal"),
            "count": len(lines),
            "sample_lines": lines[:8],
        })

    seq_boost, seq_patterns = _detect_hdfs_sequence_anomalies(events)
    anomalous_patterns.extend(seq_patterns)

    error_events = sum(1 for e in events if e.is_anomaly_signal)
    warn_events = sum(1 for e in events if e.severity == "WARN")
    error_ratio = error_events / max(1, len(events))

    # Compute bounded anomaly score
    raw_score = max_pat_weight + min(0.45, error_ratio * 0.9) + (0.12 if warn_events > 0 else 0.0)
    raw_score = max(raw_score, seq_boost)
    if error_events > 0:
        raw_score = max(raw_score, 0.55)
    anomaly_score = round(min(1.0, raw_score), 4)
    predicted_label = "Anomaly" if anomaly_score >= 0.45 else "Normal"

    if anomaly_score >= 0.8:
        severity = "critical"
    elif anomaly_score >= 0.6:
        severity = "high"
    elif anomaly_score >= 0.45:
        severity = "medium"
    else:
        severity = "low"

    service_counts = Counter(e.service for e in events if e.service)
    primary_service = service_counts.most_common(1)[0][0] if service_counts else "unknown"

    # Group events into correlated incident groups (by block_id or service)
    grouped_map: Dict[str, List[ParsedLogEvent]] = defaultdict(list)
    for ev in events:
        key = ev.block_id or f"service:{ev.service}"
        grouped_map[key].append(ev)

    block_ids = sorted({e.block_id for e in events if e.block_id})
    grouped_incidents: List[Dict[str, Any]] = []
    for key, grp in list(grouped_map.items())[:25]:
        grp_errors = sum(1 for e in grp if e.is_anomaly_signal)
        grouped_incidents.append({
            "group_key": key,
            "event_count": len(grp),
            "error_count": grp_errors,
            "services": sorted({e.service for e in grp}),
            "first_line": grp[0].line_number,
            "last_line": grp[-1].line_number,
            "status": "anomalous" if grp_errors > 0 or seq_boost >= 0.45 else "normal",
        })

    # Prioritize anomaly-bearing lines + surrounding context for evidence
    anomaly_indices = [i for i, e in enumerate(events) if e.is_anomaly_signal]
    selected_idx = set()
    for idx in anomaly_indices:
        for neighbor in range(max(0, idx - 1), min(len(events), idx + 2)):
            selected_idx.add(neighbor)
    if len(selected_idx) < min(max_evidence_lines, len(events)):
        for idx in range(min(len(events), max_evidence_lines)):
            selected_idx.add(idx)
            if len(selected_idx) >= max_evidence_lines:
                break

    evidence_events = [events[i] for i in sorted(selected_idx)[:max_evidence_lines]]

    summary_parts = [
        f"Parsed {len(events)} log events ({fmt.upper()} format) primarily from service '{primary_service}'.",
        f"Detected {error_events} anomalous/error events and {warn_events} warnings across {len(grouped_incidents)} correlated group(s).",
    ]
    if block_ids:
        summary_parts.append(f"Block IDs observed: {', '.join(block_ids[:5])}{'...' if len(block_ids) > 5 else ''}.")
    if anomalous_patterns:
        pat_names = ", ".join(p["pattern"] for p in anomalous_patterns[:4])
        summary_parts.append(f"Key abnormal patterns: {pat_names}.")

    return ProcessedLogBundle(
        log_format=fmt,
        total_events=len(events),
        error_events=error_events,
        predicted_label=predicted_label,
        anomaly_score=anomaly_score,
        severity=severity,
        primary_service=primary_service,
        block_ids=block_ids,
        grouped_incidents=grouped_incidents,
        anomalous_patterns=anomalous_patterns,
        events=events,
        evidence_events=evidence_events,
        summary_text=" ".join(summary_parts),
    )
