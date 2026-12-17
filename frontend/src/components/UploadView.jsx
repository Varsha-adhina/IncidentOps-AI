import React, { useRef, useState } from "react";
import { CheckCircle2, FileText, Play, UploadCloud, X } from "lucide-react";
import { api } from "../api";

const SAMPLES = {
  hdfs_timeout: {
    title: "DataNode writeBlock SocketTimeout on Block blk_-1608999687919862906",
    service: "hdfs-datanode",
    format: "log",
    description: "Batch pipeline write timeout reported by DataNode PacketResponder.",
    content: `081109 203615 148 INFO dfs.DataNode$DataXceiver: Receiving block blk_-1608999687919862906 src: /10.250.19.102:54106 dest: /10.250.19.102:50010
081109 203615 148 INFO dfs.FSNamesystem: BLOCK* NameSystem.allocateBlock: /mnt/hadoop/mapred/system/job_200811092030_0001/job.jar. blk_-1608999687919862906
081109 203645 148 WARN dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_-1608999687919862906 Exception java.net.SocketTimeoutException: 60000 millis timeout while waiting for channel to be ready for read.
081109 203645 148 ERROR dfs.DataNode$DataXceiver: writeBlock blk_-1608999687919862906 received exception java.io.IOException: Connection reset by peer
081109 203646 148 INFO dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_-1608999687919862906 terminating`,
  },
  json_pool: {
    title: "Payment API 503 Cascade & DB Pool Exhaustion",
    service: "payment-api",
    format: "json",
    description: "Synthetic JSON application logs showing SQLAlchemy connection pool saturation.",
    content: JSON.stringify(
      [
        {
          timestamp: "2026-12-16T14:20:01Z",
          severity: "INFO",
          service: "payment-api",
          trace_id: "req-8821",
          message: "Processing checkout order_id=44192",
        },
        {
          timestamp: "2026-12-16T14:20:11Z",
          severity: "WARN",
          service: "payment-api",
          trace_id: "req-8821",
          message: "Slow query deadlock detected on orders table (>9500ms)",
        },
        {
          timestamp: "2026-12-16T14:20:31Z",
          severity: "ERROR",
          service: "payment-api",
          trace_id: "req-8821",
          message: "HTTP 503 Service Unavailable: SQLAlchemy QueuePool limit of size 10 overflow 20 reached, connection timed out",
        },
      ],
      null,
      2
    ),
  },
  csv_checksum: {
    title: "CSV Export: DataNode ChecksumException During Read",
    service: "hdfs-datanode",
    format: "csv",
    description: "Structured CSV log extract demonstrating CSV ingestion and parsing.",
    content: `timestamp,level,service,block_id,message
2026-12-16T15:00:01Z,INFO,dfs.DataNode$DataXceiver,blk_7503483334202473044,Serving block blk_7503483334202473044 to /10.251.30.12
2026-12-16T15:00:02Z,ERROR,dfs.DataNode$DataXceiver,blk_7503483334202473044,Got error while serving blk_7503483334202473044: org.apache.hadoop.fs.ChecksumException: Checksum error at 1048576
2026-12-16T15:00:03Z,WARN,dfs.FSNamesystem,blk_7503483334202473044,Reporting bad block replica on /10.251.30.12:50010`,
  },
};

export default function UploadView({ onIncidentCreated }) {
  const fileInputRef = useRef(null);
  const [title, setTitle] = useState("");
  const [service, setService] = useState("");
  const [format, setFormat] = useState("log");
  const [description, setDescription] = useState("");
  const [rawContent, setRawContent] = useState("");
  const [file, setFile] = useState(null);
  const [dragging, setDragging] = useState(false);

  const [loading, setLoading] = useState(false);
  const [uploadPct, setUploadPct] = useState(0);
  const [stageLabel, setStageLabel] = useState("");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");
  const [createdId, setCreatedId] = useState(null);

  const loadSample = (key) => {
    const s = SAMPLES[key];
    setTitle(s.title);
    setService(s.service);
    setFormat(s.format);
    setDescription(s.description);
    setRawContent(s.content);
    setFile(null);
    setError("");
    setSuccessMsg("");
    setCreatedId(null);
  };

  const handleFilePick = (picked) => {
    if (!picked) return;
    setFile(picked);
    setError("");
    setSuccessMsg("");
    setCreatedId(null);
  };

  const handleDrop = (e) => {
    e.preventDefault();
    setDragging(false);
    const dropped = e.dataTransfer?.files?.[0];
    if (dropped) {
      handleFilePick(dropped);
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError("");
    setSuccessMsg("");
    setCreatedId(null);
    setLoading(true);
    setUploadPct(25);
    setStageLabel("Uploading and parsing log events...");

    const timer1 = setTimeout(() => {
      setUploadPct(60);
      setStageLabel("Recalling similar incidents and failed attempts from memory...");
    }, 550);
    const timer2 = setTimeout(() => {
      setUploadPct(85);
      setStageLabel("Investigating root causes and building safe troubleshooting plan...");
    }, 1400);

    try {
      let created;
      if (file) {
        const fd = new FormData();
        fd.append("file", file);
        if (title) fd.append("title", title);
        if (description) fd.append("description", description);
        if (service) fd.append("service", service);
        created = await api.uploadIncidentFile(fd);
      } else {
        if (!rawContent.trim()) {
          throw new Error("Please drop a log file or paste raw log content to analyze.");
        }
        created = await api.ingestIncident({
          title: title || undefined,
          description,
          raw_content: rawContent,
          explicit_format: format,
          service: service || undefined,
        });
      }
      clearTimeout(timer1);
      clearTimeout(timer2);
      setUploadPct(100);
      setStageLabel("Analysis complete.");
      setCreatedId(created.id);
      setSuccessMsg(
        `Incident ${created.id} created (${created.predicted_label}, ${created.error_events}/${created.total_events} error signals). Opening workspace...`
      );
      await onIncidentCreated(created.id);
    } catch (err) {
      clearTimeout(timer1);
      clearTimeout(timer2);
      setUploadPct(0);
      setStageLabel("");
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <div className="eyebrow">Log Ingestion</div>
          <h1 className="page-title">
            Log <em>Analysis</em>
          </h1>
          <p className="page-subtitle">
            Upload diagnostic logs or paste event streams to parse anomalies, recall historical context, and investigate root causes.
          </p>
        </div>
      </div>

      {/* Supported Formats & Quick Scenarios */}
      <div className="surface-card">
        <div className="surface-card-header">
          <div>
            <h2 className="section-heading">Sample Scenarios</h2>
            <span className="section-caption">
              Supported formats: <span className="mono-chip">.txt</span> <span className="mono-chip">.log</span>{" "}
              <span className="mono-chip">.csv</span> <span className="mono-chip">.json</span>{" "}
              <span className="mono-chip">.jsonl</span>
            </span>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button type="button" className="btn btn-sm" onClick={() => loadSample("hdfs_timeout")}>
              <FileText size={13} /> HDFS WriteBlock Timeout
            </button>
            <button type="button" className="btn btn-sm" onClick={() => loadSample("json_pool")}>
              <FileText size={13} /> Synthetic DB Pool Exhaustion
            </button>
            <button type="button" className="btn btn-sm" onClick={() => loadSample("csv_checksum")}>
              <FileText size={13} /> HDFS Checksum CSV
            </button>
          </div>
        </div>

        <form onSubmit={handleSubmit}>
          {error && <div className="banner banner-rose">{error}</div>}
          {successMsg && (
            <div className="banner banner-sage" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
              <span>
                <CheckCircle2 size={15} style={{ verticalAlign: "middle", marginRight: 6 }} />
                {successMsg}
              </span>
              {createdId && (
                <span className="mono-chip">{createdId}</span>
              )}
            </div>
          )}

          {/* Drag and Drop Area */}
          <div
            className={`dropzone ${dragging ? "dragging" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={handleDrop}
            onClick={() => fileInputRef.current?.click()}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept=".txt,.log,.csv,.json,.jsonl"
              style={{ display: "none" }}
              onChange={(e) => handleFilePick(e.target.files?.[0] || null)}
            />
            <UploadCloud size={28} color="#4c1934" style={{ marginBottom: 8 }} />
            {file ? (
              <div>
                <div style={{ fontWeight: 600, fontSize: 14 }}>{file.name}</div>
                <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
                  {(file.size / 1024).toFixed(1)} KB ready for ingestion
                </div>
                <button
                  type="button"
                  className="btn btn-sm"
                  style={{ marginTop: 10 }}
                  onClick={(e) => {
                    e.stopPropagation();
                    setFile(null);
                  }}
                >
                  <X size={13} /> Remove file
                </button>
              </div>
            ) : (
              <div>
                <div style={{ fontWeight: 600, fontSize: 14 }}>
                  Drag &amp; drop a log file here, or click to browse
                </div>
                <div style={{ fontSize: 12.5, color: "var(--text-muted)", marginTop: 4 }}>
                  Accepts TXT, LOG, CSV, and JSON/JSONL files. Or paste raw log text below.
                </div>
              </div>
            )}
          </div>

          {/* Progress & Investigation Status */}
          {(loading || uploadPct > 0) && (
            <div className="banner banner-plum">
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12.5, fontWeight: 600, marginBottom: 6 }}>
                <span>{stageLabel}</span>
                <span>{uploadPct}%</span>
              </div>
              <div className="progress-track">
                <div className="progress-fill" style={{ width: `${uploadPct}%` }} />
              </div>
            </div>
          )}

          <div className="form-grid-2">
            <div className="form-field">
              <label className="form-label">Incident Title (optional)</label>
              <input
                className="input"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="e.g., Rack 4 DataNode Write Timeout"
              />
            </div>
            <div className="form-field">
              <label className="form-label">Service Override (optional)</label>
              <input
                className="input"
                value={service}
                onChange={(e) => setService(e.target.value)}
                placeholder="Auto-detected from log lines if empty"
              />
            </div>
          </div>

          <div className="form-grid-2">
            <div className="form-field">
              <label className="form-label">Log Format (for pasted text)</label>
              <select className="select" value={format} onChange={(e) => setFormat(e.target.value)} disabled={Boolean(file)}>
                <option value="log">LOG (Syslog / HDFS)</option>
                <option value="txt">TXT (Plain Text)</option>
                <option value="csv">CSV (Structured)</option>
                <option value="json">JSON / JSONL</option>
              </select>
            </div>
            <div className="form-field">
              <label className="form-label">Incident Context / Operator Notes</label>
              <input
                className="input"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Recent deployments, impacted jobs, or symptom notes..."
              />
            </div>
          </div>

          <div className="form-field">
            <label className="form-label">Raw Log Content {file ? `(Using uploaded file: ${file.name})` : ""}</label>
            <textarea
              className="textarea"
              value={rawContent}
              onChange={(e) => setRawContent(e.target.value)}
              placeholder="Paste raw log lines, CSV rows, or JSON events here..."
              disabled={Boolean(file)}
            />
          </div>

          <button className="btn btn-primary" type="submit" disabled={loading}>
            <Play size={14} /> {loading ? "Analyzing & Investigating..." : "Start Log Analysis"}
          </button>
        </form>
      </div>
    </div>
  );
}
