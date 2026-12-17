import React, { useEffect, useState } from "react";
import {
  Activity,
  BarChart3,
  ChevronLeft,
  ChevronRight,
  Database,
  FileSearch,
  Info,
  List,
  ListChecks,
  Menu,
  Search,
  Shield,
  UploadCloud,
  X,
} from "lucide-react";
import { api } from "./api";
import OverviewView from "./components/OverviewView";
import IncidentsView from "./components/IncidentsView";
import UploadView from "./components/UploadView";
import InvestigationView from "./components/InvestigationView";
import RecommendationsView from "./components/RecommendationsView";
import MemoryView from "./components/MemoryView";
import DatasetEvalView from "./components/DatasetEvalView";

export default function App() {
  const [tab, setTab] = useState("overview");
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [aboutOpen, setAboutOpen] = useState(false);

  const [health, setHealth] = useState(null);
  const [metrics, setMetrics] = useState(null);
  const [incidents, setIncidents] = useState([]);
  const [selectedIncident, setSelectedIncident] = useState(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [error, setError] = useState("");

  const loadGlobal = async () => {
    try {
      const [h, m, list] = await Promise.all([
        api.getHealth(),
        api.getMetrics(),
        api.listIncidents(),
      ]);
      setHealth(h);
      setMetrics(m);
      setIncidents(list);
      setError("");
    } catch (err) {
      setError(`Backend connection error: ${err.message}`);
    }
  };

  useEffect(() => {
    loadGlobal();
  }, []);

  const navigateTo = (nextTab) => {
    setTab(nextTab);
    setMobileOpen(false);
  };

  const openIncident = async (id) => {
    try {
      const detail = await api.getIncident(id);
      setSelectedIncident(detail);
      navigateTo("investigation");
    } catch (err) {
      setError(err.message);
    }
  };

  const refreshIncidentAndGlobal = async (id) => {
    await Promise.all([openIncident(id), loadGlobal()]);
  };

  const handleGlobalSearchSubmit = (e) => {
    e.preventDefault();
    navigateTo("incidents");
  };

  const navItems = [
    { id: "overview", label: "Overview", icon: Activity },
    { id: "incidents", label: "Incidents", icon: List, count: incidents.length },
    { id: "upload", label: "Log Analysis", icon: UploadCloud },
    { id: "investigation", label: "Investigation", icon: FileSearch, disabled: !selectedIncident },
    { id: "recommendations", label: "Recommendations", icon: ListChecks, count: metrics?.totals?.awaiting_approval || 0 },
    { id: "memory", label: "Memory", icon: Database },
    { id: "dataset", label: "Dataset Evaluation", icon: BarChart3 },
  ];

  return (
    <div className="app-shell">
      <aside className={`sidebar ${collapsed ? "collapsed" : ""} ${mobileOpen ? "mobile-open" : ""}`}>
        <div className="sidebar-header">
          <div className="brand-lockup">
            <div className="brand-mark">
              <Shield size={18} />
            </div>
            {!collapsed && (
              <div>
                <div className="brand-name">IncidentOps AI</div>
                <div className="brand-subtitle">Intelligent Incident Investigation &amp; Response</div>
              </div>
            )}
          </div>
          <button
            type="button"
            className="icon-btn"
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            onClick={() => setCollapsed((c) => !c)}
          >
            {collapsed ? <ChevronRight size={15} /> : <ChevronLeft size={15} />}
          </button>
        </div>

        {!collapsed && <div className="nav-section-label">Workspace</div>}
        <nav className="nav-list">
          {navItems.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                className={`nav-item ${tab === item.id ? "active" : ""}`}
                disabled={item.disabled}
                title={collapsed ? item.label : undefined}
                onClick={() => navigateTo(item.id)}
              >
                <span className="nav-item-left">
                  <Icon size={16} />
                  {!collapsed && <span>{item.label}</span>}
                </span>
                {!collapsed && item.count !== undefined && (
                  <span className="nav-count">{item.count}</span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="sidebar-footer">
          {!collapsed && (
            <div className="system-card-mini">
              <div className="system-card-title">
                <span>System Health</span>
                <span className={`status-dot ${health ? "ok" : "warn"}`} />
              </div>
              <div className="health-row">
                <span className="health-dot-wrap">
                  <span className={`status-dot ${health?.hindsight?.connected ? "ok" : "warn"}`} />
                  Long-Term Memory
                </span>
                <span>{health?.hindsight?.connected ? "Live" : "Fallback"}</span>
              </div>
              <div className="health-row">
                <span className="health-dot-wrap">
                  <span className={`status-dot ${health?.groq_configured ? "ok" : "warn"}`} />
                  LLM Investigator
                </span>
                <span>{health?.groq_configured ? "Ready" : "Fallback"}</span>
              </div>
              <div className="health-row">
                <span className="health-dot-wrap">
                  <span className={`status-dot ${health?.hdfs_dataset?.processed_available ? "ok" : "warn"}`} />
                  HDFS_v1 Dataset
                </span>
                <span>{health?.hdfs_dataset?.processed_available ? "Ready" : "Pending"}</span>
              </div>
            </div>
          )}

          <button type="button" className="about-trigger" onClick={() => setAboutOpen(true)}>
            <Info size={14} />
            {!collapsed && <span>Technology Stack</span>}
          </button>
        </div>
      </aside>

      <div className="main-wrap">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="icon-btn mobile-menu-btn"
              onClick={() => setMobileOpen((v) => !v)}
              aria-label="Toggle navigation"
            >
              {mobileOpen ? <X size={16} /> : <Menu size={16} />}
            </button>
            <form className="topbar-search" onSubmit={handleGlobalSearchSubmit}>
              <Search size={15} />
              <input
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search incidents by ID, service, or title..."
              />
            </form>
          </div>

          <div className="topbar-right">
            <span className="pill-status hide-sm">
              <span className={`status-dot ${health?.hindsight?.connected ? "ok" : "warn"}`} />
              Memory: {health?.hindsight?.connected ? "Hindsight Live" : "Local Fallback"}
            </span>
            <span className="pill-status hide-sm">
              <span className={`status-dot ${health?.groq_configured ? "ok" : "warn"}`} />
              {health?.groq_configured ? health.groq_model : "Deterministic Fallback"}
            </span>
          </div>
        </header>

        <main className="main-content">
          {error && <div className="banner banner-rose">{error}</div>}

          {tab === "overview" && (
            <OverviewView
              metrics={metrics}
              health={health}
              incidents={incidents}
              onSelectIncident={openIncident}
              onNavigate={navigateTo}
            />
          )}

          {tab === "incidents" && (
            <IncidentsView
              incidents={incidents}
              searchQuery={searchQuery}
              onSearchChange={setSearchQuery}
              onOpenIncident={openIncident}
              onNavigate={navigateTo}
            />
          )}

          {tab === "upload" && (
            <UploadView
              onIncidentCreated={async (id) => {
                await loadGlobal();
                await openIncident(id);
              }}
            />
          )}

          {tab === "investigation" && (
            <InvestigationView
              incident={selectedIncident}
              onRefresh={refreshIncidentAndGlobal}
              onBack={() => navigateTo("incidents")}
            />
          )}

          {tab === "recommendations" && (
            <RecommendationsView
              incidents={incidents}
              onOpenIncident={openIncident}
              onGlobalRefresh={loadGlobal}
            />
          )}

          {tab === "memory" && <MemoryView onOpenIncident={openIncident} />}

          {tab === "dataset" && <DatasetEvalView onImported={loadGlobal} />}
        </main>
      </div>

      {aboutOpen && (
        <div className="modal-backdrop" onClick={() => setAboutOpen(false)}>
          <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
            <div className="surface-card-header">
              <div>
                <div className="eyebrow">Architecture &amp; Stack</div>
                <h2 className="section-heading">IncidentOps AI</h2>
              </div>
              <button type="button" className="icon-btn" onClick={() => setAboutOpen(false)}>
                <X size={15} />
              </button>
            </div>
            <p style={{ fontSize: 13.5, color: "var(--text-secondary)", marginTop: 0 }}>
              Intelligent Incident Investigation &amp; Response platform with human-in-the-loop safety gates and empirical dataset benchmarking.
            </p>
            <div style={{ display: "flex", flexDirection: "column", gap: 8, fontSize: 13 }}>
              <div className="banner banner-stone" style={{ marginBottom: 0 }}>
                <strong>Long-Term Memory:</strong> Hindsight (<span className="mono-chip">hindsight-client</span>) with local <span className="mono-chip">{health?.embedding_backend || "fastembed"}</span> fallback.
              </div>
              <div className="banner banner-stone" style={{ marginBottom: 0 }}>
                <strong>Root Cause Reasoning:</strong> Groq LLM (<span className="mono-chip">{health?.groq_model || "configured model"}</span>) with grounded evidence citations.
              </div>
              <div className="banner banner-stone" style={{ marginBottom: 0 }}>
                <strong>Benchmark Dataset:</strong> LogHub <span className="mono-chip">HDFS_v1</span> with preserved ground-truth anomaly labels.
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
