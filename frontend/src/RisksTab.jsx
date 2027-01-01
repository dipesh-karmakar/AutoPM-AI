import React, { useEffect, useRef, useState } from "react";
import Paged from "./Paged";
import RiskAnalysis from "./RiskAnalysis";

const EMPTY = { title: "", severity: "medium", evidence: "", owner: "", mitigation: "", status: "open", area: "", issue_key: null };
const KINDS = [["overdue", "Overdue"], ["upcoming", "Due within 7 days"], ["blocked", "Blocked"], ["unassigned", "Unassigned"]];
const STATES = { overdue: "Overdue", due_soon: "Due soon", on_track: "Not yet due", complete: "Done", unknown: "Unknown" };
const SIGNAL_CHART = [
  { key: "overdue", label: "Overdue", color: "#c64659" },
  { key: "upcoming", label: "Due within 7 days", color: "#db9529" },
  { key: "blocked", label: "Blocked", color: "#8056bd" },
  { key: "unassigned", label: "Unassigned", color: "#4686bf" },
];
const SEVERITY_CHART = [
  { key: "high", label: "High", color: "#c64659" },
  { key: "medium", label: "Medium", color: "#db9529" },
  { key: "low", label: "Low", color: "#188c74" },
];
const SCHEDULE_CHART = [
  { key: "overdue", label: "Overdue", color: "#c64659" },
  { key: "due_soon", label: "Due soon", color: "#db9529" },
  { key: "on_track", label: "Not yet due", color: "#4686bf" },
  { key: "complete", label: "Done", color: "#188c74" },
  { key: "unknown", label: "Unknown", color: "#8e9eb1" },
];

function BreakdownChart({ title, description, entries, items, field, selected, onSelect, unit, unavailable }) {
  const counts = Object.fromEntries(entries.map(({ key }) => [key, items.filter((item) => item[field] === key).length]));
  const total = Object.values(counts).reduce((sum, count) => sum + count, 0);
  let offset = 0;
  const stops = entries.map(({ key, color }) => {
    const start = offset;
    offset += total ? counts[key] / total * 100 : 0;
    return `${color} ${start}% ${offset}%`;
  });
  return <article className="panel risk-chart">
    <h3>{title}</h3>
    <p className="hint">{description}</p>
    {unavailable ? <p className="risk-chart-empty">{unavailable}</p> : <div className="insights-content">
      <div className="insights-ring" aria-hidden="true" style={{ background: total ? `conic-gradient(${stops.join(", ")})` : "#e8eef5" }}>
        <div><strong>{total}</strong><span>{unit}</span></div>
      </div>
      <div className="insights-legend" aria-label={`${title} filters`}>
        <button type="button" className={`insights-filter all${!selected ? " selected" : ""}`}
          aria-pressed={!selected} onClick={() => onSelect("")}>
          <span>All</span><strong>{total}</strong>
        </button>
        {entries.map(({ key, label, color }) => <button key={key} type="button"
          className={`insights-filter${selected === key ? " selected" : ""}`}
          aria-pressed={selected === key} onClick={() => onSelect(selected === key ? "" : key)}>
          <span><i style={{ background: color }} />{label}</span>
          <span className="insights-track" aria-hidden="true">
            <i style={{ width: `${total ? counts[key] / total * 100 : 0}%`, background: color }} />
          </span>
          <strong>{counts[key]}</strong>
        </button>)}
      </div>
    </div>}
  </article>;
}

export default function RisksTab({ api, projectId, role, model, modelsLoading, renderModelPanel }) {
  const formRef = useRef(null);
  const base = `/api/v1/projects/${projectId}/risks`;
  const canEdit = ["member", "manager", "admin"].includes(role);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [filters, setFilters] = useState({ severity: "", owner: "", area: "" });
  const [form, setForm] = useState(null);
  const [editing, setEditing] = useState(null);
  const [linking, setLinking] = useState(null);
  const [selectedIssue, setSelectedIssue] = useState("");
  const [signalFilter, setSignalFilter] = useState("");
  const [comparisonFilter, setComparisonFilter] = useState("");

  async function load() {
    setData(await api(base));
  }

  useEffect(() => { load().catch((err) => setError(err.message)); }, [projectId]);
  useEffect(() => { if (form) formRef.current?.scrollIntoView({ block: "nearest" }); }, [editing, form?.title]);

  async function refresh() {
    setBusy(true);
    setError("");
    try {
      await api("/api/v1/jira/refresh", { method: "POST" });
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function save(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api(editing ? `${base}/${editing}` : base, {
        method: editing ? "PUT" : "POST", body: JSON.stringify(form),
      });
      setForm(null);
      setEditing(null);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function linkTask(uid, issueKey) {
    setBusy(true);
    setError("");
    try {
      await api(`${base}/schedules/${data.schedule.id}/tasks/${uid}/link`, {
        method: "PUT", body: JSON.stringify({ issue_key: issueKey || null }),
      });
      await load();
      setLinking(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  if (!data) return <section className="panel">{error ? <p className="alert" role="alert">{error}</p> : "Loading risks..."}</section>;
  const all = [...data.signals, ...data.register];
  const matches = (item) => (!filters.severity || item.severity === filters.severity)
    && (!filters.owner || (item.owner || "(Unassigned)") === filters.owner)
    && (!filters.area || (item.area || "(Unspecified)") === filters.area);
  const options = (field, empty) => [...new Set(all.map((item) => item[field] || empty))].sort();
  const shownSignals = data.signals.filter((item) => matches(item) && (!signalFilter || item.kind === signalFilter));
  const register = data.register.filter(matches);
  const severityItems = data.register.filter((item) => (!filters.owner || (item.owner || "(Unassigned)") === filters.owner)
    && (!filters.area || (item.area || "(Unspecified)") === filters.area));
  const signalItems = data.signals.filter(matches);
  const comparisons = data.comparisons.filter((row) => !comparisonFilter || row.state === comparisonFilter);
  const openForm = (item = EMPTY, id = null) => {
    setEditing(id);
    setForm(Object.fromEntries(Object.keys(EMPTY).map((field) => [field, item[field] ?? EMPTY[field]])));
  };
  const change = (field, value) => setForm((current) => ({ ...current, [field]: value }));

  const useSuggestion = (item, risk) => {
    if (risk) {
      openForm({ ...risk, mitigation: item.suggestion }, risk.id);
    } else {
      openForm({
        ...EMPTY, title: item.title.slice(0, 255), severity: item.severity, evidence: item.evidence.slice(0, 5000),
        owner: item.owner, area: item.area, issue_key: item.issue_key, mitigation: item.suggestion,
      });
    }
  };

  return <div className="risk-page">
    <section className="panel">
      <div className="panel-heading"><div><p className="eyebrow">PROJECT HEALTH</p><h2>Risks</h2></div>
        <button className="secondary" type="button" disabled={!data.connected || busy} onClick={refresh}>
          {busy ? "Working..." : "Refresh Jira"}
        </button>
      </div>
      {error && <p className="alert" role="alert">{error}</p>}
      {!data.connected ? <p className="hint">Connect Jira in Settings to see ticket signals.</p>
        : !data.project_key ? <p className="hint">Link a Jira project on the Jira tab.</p>
          : <p className="hint">Jira {data.project_key}: {data.fetched_at ? `last refreshed ${new Date(data.fetched_at).toLocaleString()}` : "not refreshed yet"}.
            {data.truncated && " The snapshot is truncated; some tickets may be missing."}</p>}
      <p className="hint">Signals are suggestions, not confirmed risks. Blocked means a Jira status or label named “blocked”. Due soon means within seven calendar days.</p>
      <div className="metrics risk-metrics">
        {KINDS.map(([kind, label]) => <article key={kind}><span>{label}</span>
          <strong>{data.project_key && data.fetched_at ? data.signals.filter((item) => item.kind === kind).length : "—"}</strong></article>)}
        <article><span>Schedule overdue</span><strong>{data.comparisons.some((row) => row.state !== "unknown")
          ? data.comparisons.filter((row) => row.state === "overdue").length : "—"}</strong></article>
      </div>
    </section>
    {canEdit && <RiskAnalysis api={api} projectId={projectId} model={model} modelsLoading={modelsLoading}
      renderModelPanel={renderModelPanel} register={data.register} jiraLinked={Boolean(data.connected && data.project_key)}
      onJiraRefreshed={load} onUse={useSuggestion} />}
    <div className="risk-charts">
      <BreakdownChart title="Ticket signals" description="A ticket may have more than one signal."
        entries={SIGNAL_CHART} items={signalItems} field="kind" selected={signalFilter} onSelect={setSignalFilter}
        unit="signals" unavailable={!data.connected || !data.project_key || !data.fetched_at ? "Connect, link and refresh Jira to see signals." : null} />
      <BreakdownChart title="Register severity" description="All registered risks, including closed. Select a severity to filter."
        entries={SEVERITY_CHART} items={severityItems} field="severity" selected={filters.severity}
        onSelect={(value) => setFilters({ ...filters, severity: value })} unit="risks" />
      <BreakdownChart title="Schedule comparison" description="Leaf tasks, compared with Jira status. Unknown is not a risk."
        entries={SCHEDULE_CHART} items={data.comparisons} field="state" selected={comparisonFilter}
        onSelect={setComparisonFilter} unit="tasks" unavailable={!data.schedule ? "Import a schedule to see comparisons." : null} />
    </div>
    <section className="panel">
      <h2>Filters</h2>
      <p className="hint">These filters apply to ticket signals and the risk register. Select a chart category to filter its table.</p>
      <div className="risk-filters">
        <label>Severity<select value={filters.severity} onChange={(e) => setFilters({ ...filters, severity: e.target.value })}>
          <option value="">All</option>{["high", "medium", "low"].map((value) => <option key={value} value={value}>{value}</option>)}
        </select></label>
        <label>Owner<select value={filters.owner} onChange={(e) => setFilters({ ...filters, owner: e.target.value })}>
          <option value="">All</option>{options("owner", "(Unassigned)").map((value) => <option key={value} value={value}>{value}</option>)}
        </select></label>
        <label>Area<select value={filters.area} onChange={(e) => setFilters({ ...filters, area: e.target.value })}>
          <option value="">All</option>{options("area", "(Unspecified)").map((value) => <option key={value} value={value}>{value}</option>)}
        </select></label>
      </div>
    </section>
    <section className="panel">
      <h2>Ticket signals</h2>
      {signalFilter && <p className="hint">Showing {SIGNAL_CHART.find((item) => item.key === signalFilter)?.label}. Select All on the chart to clear.</p>}
      {data.connected && data.project_key && data.fetched_at
        ? <p className="hint">Showing {shownSignals.length} of {data.signals.length} signals</p>
        : <p className="hint">Connect, link and refresh Jira to see signals.</p>}
      {!shownSignals.length ? data.connected && data.project_key && data.fetched_at
        ? <p className="hint">No signals match these filters.</p> : null : <Paged key={`${signalFilter}|${JSON.stringify(filters)}`} rows={shownSignals} label="Ticket signals">{(page) => <div className="wbs-table-wrap" role="region" aria-label="Ticket signals" tabIndex={0}>
        <table className="jira-table"><thead><tr><th>Ticket</th><th>Signal</th><th>Severity</th><th>Owner</th><th>Area</th><th>Evidence</th>{canEdit && <th>Action</th>}</tr></thead>
          <tbody>{page.map((item) => <tr key={item.id}>
            <td>{item.issue_key} · {item.title}</td><td>{item.kind}</td><td>{item.severity}</td>
            <td>{item.owner || "Unassigned"}</td><td>{item.area}</td><td>{item.evidence}</td>
            {canEdit && <td><button className="secondary" type="button" onClick={() => openForm({ ...EMPTY, ...item })}>Add risk</button></td>}
          </tr>)}</tbody></table>
      </div>}</Paged>}
    </section>
    <section className="panel">
      <h2>Plan vs actual</h2>
      {!data.schedule ? <p className="hint">Import a schedule to compare it with Jira.</p> : <>
        <p className="hint">Latest schedule: {data.schedule.name}. Status is compared with scheduled finish, not a percent-complete estimate. Unlinked or unavailable tickets are unknown.</p>
        {comparisonFilter && <p className="hint">Showing {STATES[comparisonFilter]}. Select All on the chart to clear.</p>}
        <p className="hint">Showing {comparisons.length} of {data.comparisons.length} tasks</p>
        {linking && <div className="risk-form">
          <label>Jira ticket for {linking.name}
            <select value={selectedIssue} disabled={busy} onChange={(event) => setSelectedIssue(event.target.value)}>
              <option value="">Unlinked</option>
              {data.issues.map((issue) => <option key={issue.key} value={issue.key}>{issue.key} · {issue.summary}</option>)}
            </select>
          </label>
          {linking.issue_key && !data.issues.some((issue) => issue.key === linking.issue_key) &&
            <p className="hint">The current ticket is unavailable in your Jira snapshot.</p>}
          <div className="agent-buttons">
            <button className="secondary" type="button" disabled={busy} onClick={() => linkTask(linking.uid, selectedIssue)}>Save link</button>
            <button className="secondary" type="button" disabled={busy} onClick={() => setLinking(null)}>Cancel</button>
          </div>
        </div>}
        {!comparisons.length ? <p className="hint">No schedule tasks match this selection.</p> : <Paged key={comparisonFilter} rows={comparisons} label="Schedule comparisons">{(page) => <div className="wbs-table-wrap" role="region" aria-label="Schedule comparisons" tabIndex={0}>
          <table className="jira-table"><thead><tr><th>Task</th><th>Area</th><th>Scheduled finish</th><th>Jira</th><th>Jira status</th><th>Comparison</th>{canEdit && <th>Link ticket</th>}</tr></thead>
            <tbody>{page.map((row) => <tr key={row.uid}>
              <td>{row.name}{row.milestone ? " · Milestone" : ""}</td><td>{row.area || "—"}</td>
              <td>{row.finish?.slice(0, 10) || "Unknown"}</td><td>{row.issue_key || "Unlinked"}</td>
              <td>{row.jira_status || "Unknown"}</td><td>{STATES[row.state]}</td>
              {canEdit && <td><button className="secondary" type="button" disabled={busy}
                aria-label={`Link Jira ticket for ${row.name}`} onClick={() => {
                  setLinking(row);
                  setSelectedIssue(data.issues.some((issue) => issue.key === row.issue_key) ? row.issue_key : "");
                }}>{row.issue_key ? "Change" : "Link"}</button></td>}
            </tr>)}</tbody></table>
        </div>}</Paged>}
        <p className="hint">Tickets created from this schedule link automatically. Existing tickets can be linked manually. WBS tickets link after you export that WBS and import its Project XML into Schedule.</p>
      </>}
    </section>
    <section className="panel">
      <div className="panel-heading"><h2>Risk register</h2>
        {canEdit && <button className="secondary" type="button" onClick={() => openForm()}>Add risk</button>}</div>
      <p className="hint">Showing {register.length} of {data.register.length} risks</p>
      {form && <form className="risk-form" ref={formRef} onSubmit={save}>
        <label>Title<input required maxLength={255} value={form.title} onChange={(e) => change("title", e.target.value)} /></label>
        <div className="risk-filters">
          <label>Severity<select value={form.severity} onChange={(e) => change("severity", e.target.value)}>
            {["high", "medium", "low"].map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
          <label>Status<select value={form.status} onChange={(e) => change("status", e.target.value)}>
            {["open", "monitoring", "closed"].map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
          <label>Owner<input maxLength={255} value={form.owner} onChange={(e) => change("owner", e.target.value)} /></label>
          <label>Area<input maxLength={255} value={form.area} onChange={(e) => change("area", e.target.value)} /></label>
        </div>
        <label>Evidence<textarea maxLength={5000} value={form.evidence} onChange={(e) => change("evidence", e.target.value)} /></label>
        <label>Mitigation<textarea maxLength={5000} value={form.mitigation} onChange={(e) => change("mitigation", e.target.value)} /></label>
        {form.issue_key && <p className="hint">Jira ticket: {form.issue_key}</p>}
        <div className="agent-buttons"><button className="primary" disabled={busy}>Save risk</button>
          <button className="secondary" type="button" disabled={busy} onClick={() => setForm(null)}>Cancel</button></div>
      </form>}
      {!register.length ? <p className="hint">No registered risks match these filters.</p> : <Paged key={JSON.stringify(filters)} rows={register} label="Risk register">{(page) => <div className="wbs-table-wrap" role="region" aria-label="Risk register" tabIndex={0}>
        <table className="jira-table"><thead><tr><th>Risk</th><th>Severity</th><th>Status</th><th>Owner</th><th>Area</th><th>Evidence</th><th>Mitigation</th>{canEdit && <th>Action</th>}</tr></thead>
          <tbody>{page.map((item) => <tr key={item.id}><td>{item.title}{item.issue_key && ` · ${item.issue_key}`}</td>
            <td>{item.severity}</td><td>{item.status}</td><td>{item.owner || "Unassigned"}</td><td>{item.area || "—"}</td>
            <td>{item.evidence || "—"}</td><td>{item.mitigation || "—"}</td>
            {canEdit && <td><button className="secondary" type="button" onClick={() => openForm(item, item.id)}>Edit</button></td>}
          </tr>)}</tbody></table>
      </div>}</Paged>}
    </section>
  </div>;
}
