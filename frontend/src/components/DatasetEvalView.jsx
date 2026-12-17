import React, { useEffect, useState } from "react";
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  CartesianGrid,
  Cell,
} from "recharts";
import { BarChart3, Database, Download, Play } from "lucide-react";
import { api } from "../api";

const METRIC_COLORS = ["#4c1934", "#612244", "#df8e69", "#8c5c4a", "#b78d79", "#361224"];

export default function DatasetEvalView({ onImported }) {
  const [status, setStatus] = useState(null);
  const [evalRuns, setEvalRuns] = useState([]);
  const [maxBlocks, setMaxBlocks] = useState(600);
  const [anomalyRatio, setAnomalyRatio] = useState(0.25);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState(null);

  const refresh = async () => {
    const [st, runs] = await Promise.all([api.getHdfsStatus(), api.listEvaluations()]);
    setStatus(st);
    setEvalRuns(runs);
  };

  useEffect(() => {
    refresh();
  }, []);

  const handlePreprocess = async () => {
    setBusy("preprocess");
    setMsg(null);
    try {
      const res = await api.preprocessHdfs({
        max_blocks: Number(maxBlocks),
        anomaly_ratio: Number(anomalyRatio),
      });
      await refresh();
      setMsg({
        type: "sage",
        text: `Preprocessed ${res.selected_blocks} HDFS_v1 block sequences (${res.anomaly_blocks} Anomaly, ${res.normal_blocks} Normal) across ${res.total_lines_scanned.toLocaleString()} raw log lines.`,
      });
    } catch (err) {
      setMsg({ type: "rose", text: err.message });
    } finally {
      setBusy("");
    }
  };

  const handleImport = async (onlyAnomalies) => {
    setBusy("import");
    setMsg(null);
    try {
      const res = await api.importHdfsSamples(4, onlyAnomalies);
      setMsg({
        type: "sage",
        text: `Imported ${res.imported_count} LogHub HDFS_v1 block incidents into the investigation queue.`,
      });
      if (onImported) onImported();
    } catch (err) {
      setMsg({ type: "rose", text: err.message });
    } finally {
      setBusy("");
    }
  };

  const handleEval = async () => {
    setBusy("eval");
    setMsg(null);
    try {
      await api.runEvaluation();
      await refresh();
      setMsg({ type: "sage", text: "Empirical evaluation completed with real measured metrics." });
    } catch (err) {
      setMsg({ type: "rose", text: err.message });
    } finally {
      setBusy("");
    }
  };

  const latest = evalRuns[0];
  const hdfsMetrics = latest?.metrics?.hdfs_anomaly_detection;
  const cm = hdfsMetrics?.confusion_matrix;

  const chartData = latest
    ? [
        ...(hdfsMetrics?.precision != null
          ? [
              { metric: "Precision", value: Number((hdfsMetrics.precision * 100).toFixed(1)) },
              { metric: "Recall", value: Number((hdfsMetrics.recall * 100).toFixed(1)) },
              { metric: "F1-Score", value: Number((hdfsMetrics.f1_score * 100).toFixed(1)) },
              { metric: "Accuracy", value: Number((hdfsMetrics.accuracy * 100).toFixed(1)) },
            ]
          : []),
        { metric: "Retrieval P@3", value: Number((latest.metrics.retrieval_quality.precision_at_3 * 100).toFixed(1)) },
        { metric: "RCA Accuracy", value: Number((latest.metrics.root_cause_accuracy.accuracy * 100).toFixed(1)) },
      ]
    : [];

  return (
    <div>
      <div className="page-header">
        <div>
          <div className="eyebrow">Benchmarking &amp; Ground Truth</div>
          <h1 className="page-title">
            Dataset <em>Evaluation</em>
          </h1>
          <p className="page-subtitle">
            Preprocess real LogHub HDFS_v1 block sequences with preserved labels and inspect measured model metrics.
          </p>
        </div>
        <button className="btn btn-primary" onClick={handleEval} disabled={Boolean(busy)}>
          <BarChart3 size={15} /> {busy === "eval" ? "Running Benchmark..." : "Run Evaluation Suite"}
        </button>
      </div>

      {msg && <div className={`banner banner-${msg.type}`}>{msg.text}</div>}

      {/* Top Metric Summary Strip */}
      {latest && (
        <div className="kpi-strip" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))" }}>
          <div className="kpi-tile hero">
            <div className="kpi-tile-label">HDFS_v1 F1-Score</div>
            <div className="kpi-numeral">
              {hdfsMetrics?.f1_score != null ? `${(hdfsMetrics.f1_score * 100).toFixed(2)}%` : "N/A"}
            </div>
            <div className="kpi-foot">{hdfsMetrics?.sample_count || 0} labelled block traces</div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-tile-label">Accuracy</div>
            <div className="kpi-numeral">
              {hdfsMetrics?.accuracy != null ? `${(hdfsMetrics.accuracy * 100).toFixed(2)}%` : "N/A"}
            </div>
            <div className="kpi-foot">RCA Accuracy: {(latest.metrics.root_cause_accuracy.accuracy * 100).toFixed(0)}%</div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-tile-label">Precision / Recall</div>
            <div className="kpi-numeral" style={{ fontSize: 28 }}>
              {hdfsMetrics?.precision != null
                ? `${(hdfsMetrics.precision * 100).toFixed(1)}% / ${(hdfsMetrics.recall * 100).toFixed(1)}%`
                : "N/A"}
            </div>
            <div className="kpi-foot">Anomaly detection balance</div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-tile-label">Memory Recall Latency</div>
            <div className="kpi-numeral" style={{ fontSize: 30 }}>
              {latest.metrics.memory_performance.avg_recall_latency_ms} ms
            </div>
            <div className="kpi-foot">p95: {latest.metrics.memory_performance.p95_recall_latency_ms} ms</div>
          </div>
        </div>
      )}

      <div className="editorial-grid">
        <div className="surface-card" style={{ marginBottom: 0 }}>
          <div className="surface-card-header">
            <div>
              <div className="eyebrow">Measured Metrics (%)</div>
              <h2 className="section-heading">Detection &amp; Retrieval Quality</h2>
            </div>
          </div>
          {latest ? (
            <div style={{ width: "100%", height: 260 }}>
              <ResponsiveContainer>
                <BarChart data={chartData} barSize={42}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#ece5dc" vertical={false} />
                  <XAxis dataKey="metric" axisLine={false} tickLine={false} tick={{ fill: "#6e6166", fontSize: 12 }} />
                  <YAxis domain={[0, 100]} axisLine={false} tickLine={false} tick={{ fill: "#86797e", fontSize: 12 }} />
                  <Tooltip
                    contentStyle={{
                      borderRadius: 10,
                      border: "1px solid #e7e0d6",
                      background: "#ffffff",
                      fontSize: 12,
                    }}
                  />
                  <Bar dataKey="value" radius={[8, 8, 4, 4]}>
                    {chartData.map((entry, idx) => (
                      <Cell key={entry.metric} fill={METRIC_COLORS[idx % METRIC_COLORS.length]} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div style={{ padding: 48, textAlign: "center", color: "var(--text-muted)" }}>
              Run the evaluation suite to measure Precision, Recall, F1, and Retrieval Quality.
            </div>
          )}
        </div>

        <div className="surface-card" style={{ marginBottom: 0 }}>
          <div className="surface-card-header">
            <div>
              <div className="eyebrow">Confusion Matrix</div>
              <h2 className="section-heading">HDFS_v1 Classification</h2>
            </div>
          </div>
          {cm ? (
            <div>
              <div className="matrix-grid" style={{ marginBottom: 14 }}>
                <div className="matrix-cell" style={{ background: "var(--sage-bg)", borderColor: "var(--sage-border)" }}>
                  <div style={{ fontSize: 11, color: "var(--sage-text)", fontWeight: 600 }}>TRUE POSITIVE (Anomaly)</div>
                  <div style={{ fontFamily: "var(--font-display)", fontSize: 32, color: "var(--sage-text)" }}>{cm.tp}</div>
                </div>
                <div className="matrix-cell" style={{ background: "var(--amber-bg)", borderColor: "var(--amber-border)" }}>
                  <div style={{ fontSize: 11, color: "var(--amber-text)", fontWeight: 600 }}>FALSE POSITIVE</div>
                  <div style={{ fontFamily: "var(--font-display)", fontSize: 32, color: "var(--amber-text)" }}>{cm.fp}</div>
                </div>
                <div className="matrix-cell" style={{ background: "var(--rose-bg)", borderColor: "var(--rose-border)" }}>
                  <div style={{ fontSize: 11, color: "var(--rose-text)", fontWeight: 600 }}>FALSE NEGATIVE</div>
                  <div style={{ fontFamily: "var(--font-display)", fontSize: 32, color: "var(--rose-text)" }}>{cm.fn}</div>
                </div>
                <div className="matrix-cell" style={{ background: "var(--sage-bg)", borderColor: "var(--sage-border)" }}>
                  <div style={{ fontSize: 11, color: "var(--sage-text)", fontWeight: 600 }}>TRUE NEGATIVE (Normal)</div>
                  <div style={{ fontFamily: "var(--font-display)", fontSize: 32, color: "var(--sage-text)" }}>{cm.tn}</div>
                </div>
              </div>
              <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                Evaluation elapsed: <strong>{hdfsMetrics.elapsed_ms} ms</strong> across {hdfsMetrics.sample_count} block traces.
              </div>
            </div>
          ) : (
            <div style={{ padding: 48, textAlign: "center", color: "var(--text-muted)" }}>
              No confusion matrix recorded yet. Preprocess the HDFS_v1 subset and run evaluation.
            </div>
          )}
        </div>
      </div>

      {/* Dataset Information & Configurable Preprocessing */}
      <div className="surface-card" style={{ marginTop: 18 }}>
        <div className="surface-card-header">
          <div>
            <div className="eyebrow">LogHub HDFS_v1</div>
            <h2 className="section-heading">
              <Database size={15} style={{ verticalAlign: "middle", marginRight: 6 }} />
              Dataset Configuration &amp; Subset Builder
            </h2>
          </div>
          <span className={`badge ${status?.raw_available ? "badge-resolved" : "badge-medium"}`}>
            {status?.raw_available ? "Original Files Intact" : "Raw Dataset Missing"}
          </span>
        </div>

        {status && (
          <div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
              <span className="mono-chip">{status.raw_dir}</span>
              {Object.entries(status.files || {}).map(([k, v]) => (
                <span key={k} className={`badge ${v ? "badge-resolved" : "badge-neutral"}`}>
                  {k}: {v ? "Ready" : "Missing"}
                </span>
              ))}
            </div>

            {status.subset_summary && (
              <div className="banner banner-stone">
                Active subset: <strong>{status.subset_summary.selected_blocks}</strong> blocks (
                {status.subset_summary.anomaly_blocks} Anomaly, {status.subset_summary.normal_blocks} Normal) extracted from{" "}
                {status.subset_summary.total_lines_scanned.toLocaleString()} raw log lines · {status.subset_summary.template_count} templates.
              </div>
            )}

            <div className="form-grid-2">
              <div className="form-field">
                <label className="form-label">Subset Block Count</label>
                <input
                  className="input"
                  type="number"
                  min={20}
                  max={5000}
                  value={maxBlocks}
                  onChange={(e) => setMaxBlocks(e.target.value)}
                />
              </div>
              <div className="form-field">
                <label className="form-label">Target Anomaly Ratio</label>
                <input
                  className="input"
                  type="number"
                  step="0.05"
                  min="0.05"
                  max="0.9"
                  value={anomalyRatio}
                  onChange={(e) => setAnomalyRatio(e.target.value)}
                />
              </div>
            </div>

            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button className="btn" onClick={handlePreprocess} disabled={Boolean(busy) || !status.raw_available}>
                <Play size={14} /> {busy === "preprocess" ? "Preprocessing..." : "Build Subset"}
              </button>
              <button
                className="btn"
                onClick={() => handleImport(true)}
                disabled={Boolean(busy) || !status.processed_available}
              >
                <Download size={14} /> Import 4 Anomaly Blocks
              </button>
              <button
                className="btn"
                onClick={() => handleImport(false)}
                disabled={Boolean(busy) || !status.processed_available}
              >
                <Download size={14} /> Import Mixed Blocks
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Case Breakdown & Evaluation History */}
      {latest && (
        <div className="surface-card">
          <div className="surface-card-header">
            <div>
              <div className="eyebrow">Benchmark Suite</div>
              <h2 className="section-heading">Labelled Case Verification ({latest.metrics.case_details.length} cases)</h2>
            </div>
            <span className="section-caption">Run at {new Date(latest.created_at).toLocaleString()}</span>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Case ID</th>
                  <th>Truth</th>
                  <th>Predicted</th>
                  <th>Top Recalled Docs</th>
                  <th>RCA Match</th>
                  <th>Safety Gate</th>
                  <th>Latency</th>
                </tr>
              </thead>
              <tbody>
                {latest.metrics.case_details.map((c) => (
                  <tr key={c.case_id}>
                    <td><span className="mono-chip">{c.case_id}</span></td>
                    <td>{c.expected_label}</td>
                    <td>{c.predicted_label}</td>
                    <td style={{ fontSize: 12 }}>{(c.top_recalled_docs || []).join(", ")}</td>
                    <td>
                      <span className={`badge ${c.rca_match ? "badge-resolved" : "badge-critical"}`}>
                        {c.rca_match ? "PASS" : "FAIL"}
                      </span>
                    </td>
                    <td>
                      <span className={`badge ${c.recommendation_safety_pass ? "badge-resolved" : "badge-critical"}`}>
                        {c.recommendation_safety_pass ? "PASS" : "FAIL"}
                      </span>
                    </td>
                    <td>{c.retrieval_latency_ms} ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {evalRuns.length > 0 && (
        <div className="surface-card">
          <div className="surface-card-header">
            <div>
              <div className="eyebrow">History</div>
              <h2 className="section-heading">Evaluation Runs ({evalRuns.length})</h2>
            </div>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Run Name</th>
                  <th>Dataset</th>
                  <th>Samples</th>
                  <th>HDFS F1</th>
                  <th>RCA Accuracy</th>
                  <th>Timestamp</th>
                </tr>
              </thead>
              <tbody>
                {evalRuns.map((run) => (
                  <tr key={run.id}>
                    <td style={{ fontWeight: 500 }}>{run.run_name}</td>
                    <td>{run.dataset_name}</td>
                    <td>{run.sample_count}</td>
                    <td>
                      {run.metrics?.hdfs_anomaly_detection?.f1_score != null
                        ? `${(run.metrics.hdfs_anomaly_detection.f1_score * 100).toFixed(2)}%`
                        : "N/A"}
                    </td>
                    <td>{(run.metrics.root_cause_accuracy.accuracy * 100).toFixed(0)}%</td>
                    <td style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      {new Date(run.created_at).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
