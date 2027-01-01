import React, { useEffect, useState } from "react";

const CATEGORIES = { new: "To do", indeterminate: "In progress", done: "Done" };
const COLORS = ["#477be5", "#18a887", "#e5a645", "#9b6ad6", "#e0697a", "#35a9c9", "#8c9f4b", "#a7b5c7"];

function today() {
  const now = new Date();
  return new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

const MATCHES = {
  category: (issue, value) => (value === "overdue"
    ? issue.category !== "done" && Boolean(issue.due) && issue.due < today()
    : issue.category === value),
  status: (issue, value) => issue.status === value,
  assignee: (issue, value) => (issue.assignee || "Unassigned") === value,
  priority: (issue, value) => (issue.priority || "None") === value,
  project: (issue, value) => issue.project === value,
};

function countBy(issues, name) {
  const counts = new Map();
  for (const issue of issues) {
    const value = issue[name] || (name === "assignee" ? "Unassigned" : "None");
    counts.set(value, (counts.get(value) || 0) + 1);
  }
  return [...counts].sort((a, b) => b[1] - a[1]);
}

function Chart({ title, name, issues, filters, toggle, donut }) {
  const rows = countBy(issues, name);
  const total = issues.length;
  let offset = 0;
  const stops = rows.map(([, count], index) => {
    const start = offset;
    offset += count / total * 100;
    return `${COLORS[index % COLORS.length]} ${start}% ${offset}%`;
  });
  return (
    <article className="panel jira-chart">
      <h3>{title}</h3>
      <div className="insights-content">
        {donut && (
          <div className="insights-ring" aria-hidden="true" style={{ background: total ? `conic-gradient(${stops.join(", ")})` : "#e8eef5" }}>
            <div><strong>{total}</strong><span>tickets</span></div>
          </div>
        )}
        <div className="insights-legend jira-bars">
          {rows.map(([value, count], index) => (
            <button type="button" key={value} className={`insights-filter${filters[name] === value ? " selected" : ""}`}
              aria-pressed={filters[name] === value} onClick={() => toggle(name, value)}>
              <span><i style={{ background: COLORS[index % COLORS.length] }} />{value}</span>
              <span className="insights-track" aria-hidden="true">
                <i style={{ width: `${count / total * 100}%`, background: COLORS[index % COLORS.length] }} />
              </span>
              <strong>{count}</strong>
            </button>
          ))}
        </div>
      </div>
    </article>
  );
}

export default function JiraPage({ api, openSettings }) {
  const [data, setData] = useState(null);
  const [filters, setFilters] = useState({});
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    api("/api/v1/jira").then(setData).catch((err) => setError(err.message));
  }, []);

  async function refresh() {
    setBusy(true);
    setError("");
    try {
      setData(await api("/api/v1/jira/refresh", { method: "POST" }));
      setFilters({});
    } catch (err) {
      setError(err.message);
    }
    setBusy(false);
  }

  function toggle(name, value) {
    setFilters((current) => ({ ...current, [name]: current[name] === value ? undefined : value }));
  }

  if (!data?.connected) {
    return (
      <section className="panel workspace-placeholder">
        <h1>Jira tickets</h1>
        {error ? <p className="alert" role="alert">{error}</p> : <p>{data ? "Connect your Jira Cloud account to see ticket status." : "Loading..."}</p>}
        {data && <button className="primary" type="button" onClick={openSettings}>Open Settings</button>}
      </section>
    );
  }

  const text = search.trim().toLowerCase();
  const issues = data.issues.filter((issue) =>
    Object.entries(filters).every(([name, value]) => !value || MATCHES[name](issue, value))
    && (!text || `${issue.key} ${issue.summary}`.toLowerCase().includes(text)));
  const cards = [[undefined, "All tickets"], ...Object.entries(CATEGORIES), ["overdue", "Overdue"]];
  // The server stores UTC without a zone suffix.
  const fetched = data.fetched_at && new Date(/Z|\+/.test(data.fetched_at) ? data.fetched_at : `${data.fetched_at}Z`);

  return (
    <div className="jira-page">
      <div className="jira-heading">
        <div>
          <p className="eyebrow">JIRA</p>
          <h1>Ticket status</h1>
          <p className="hint">{data.site_url} · {fetched ? `refreshed ${fetched.toLocaleString()}` : "not refreshed yet"}
            {data.truncated && " · showing the most recently updated tickets only"}</p>
        </div>
        <button className="primary" type="button" disabled={busy} onClick={refresh}>{busy ? "Refreshing..." : "Refresh"}</button>
      </div>
      {error && <p className="alert" role="alert">{error}</p>}
      {!data.issues.length ? <section className="panel"><p className="hint">{fetched ? "No tickets found for this account." : "Press Refresh to load your tickets."}</p></section> : <>
        <div className="metrics jira-metrics">
          {cards.map(([value, label]) => (
            <article key={label}>
              <button type="button" aria-pressed={filters.category === value}
                className={filters.category === value ? "selected" : ""}
                onClick={() => (value ? toggle("category", value) : setFilters({}))}>
                <span>{label}</span>
                <strong>{value ? data.issues.filter((issue) => MATCHES.category(issue, value)).length : data.issues.length}</strong>
              </button>
            </article>
          ))}
        </div>
        <div className="jira-charts">
          <Chart title="Status" name="status" donut issues={data.issues} filters={filters} toggle={toggle} />
          <Chart title="Priority" name="priority" donut issues={data.issues} filters={filters} toggle={toggle} />
          <Chart title="Assignee" name="assignee" issues={data.issues} filters={filters} toggle={toggle} />
          <Chart title="Project" name="project" issues={data.issues} filters={filters} toggle={toggle} />
        </div>
        <section className="panel">
          <label>Search {issues.length} of {data.issues.length} tickets
            <input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Key or summary" />
          </label>
          <div className="wbs-table-wrap" tabIndex={0}>
            <table className="jira-table">
              <thead><tr>{["Key", "Summary", "Status", "Priority", "Assignee", "Due"].map((name) => <th key={name}>{name}</th>)}</tr></thead>
              <tbody>
                {issues.map((issue) => (
                  <tr key={issue.key}>
                    <td><a href={issue.url} target="_blank" rel="noreferrer">{issue.key}</a></td>
                    <td>{issue.summary}</td>
                    <td><span className={`jira-status ${issue.category}`}>{issue.status}</span></td>
                    <td>{issue.priority || "None"}</td>
                    <td>{issue.assignee || "Unassigned"}</td>
                    <td className={MATCHES.category(issue, "overdue") ? "jira-overdue" : ""}>{issue.due || "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </>}
    </div>
  );
}
