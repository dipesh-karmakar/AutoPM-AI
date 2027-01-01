import React, { useEffect, useRef, useState } from "react";
import LockedSetting from "./LockedSetting";
import Paged from "./Paged";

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
      <p className="hint">{rows.length} categories · {total} tickets</p>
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

export default function ProjectJira({ api, projectId, role, openSettings }) {
  const base = `/api/v1/projects/${projectId}`;
  const canLink = ["manager", "admin"].includes(role);
  const canPropose = canLink || role === "member";
  const [data, setData] = useState(null);
  const [jiraProjects, setJiraProjects] = useState(null);
  const [changing, setChanging] = useState(false);
  const [chosenSource, setSource] = useState(null);
  const [riskTests, setRiskTests] = useState(false);
  const [filters, setFilters] = useState({});
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const loadRequest = useRef(0);
  const picking = data?.connected && (!data.project_key || changing);

  async function load() {
    const request = ++loadRequest.current;
    const result = await api(`${base}/jira`);
    if (request === loadRequest.current) setData(result);
  }

  useEffect(() => {
    load().catch((err) => setError(err.message));
  }, []);

  useEffect(() => {
    if (picking && canLink) api("/api/v1/jira/projects").then(setJiraProjects).catch((err) => setError(err.message));
  }, [picking]);

  useEffect(() => {
    if (!data?.executing) return undefined;
    const timer = setInterval(() => load().catch((err) => setError(err.message)), 3000);
    return () => clearInterval(timer);
  }, [data?.executing?.id]);

  async function run(label, action) {
    setBusy(label);
    setError("");
    setMessage("");
    try {
      await action();
    } catch (err) {
      setError(err.message);
    }
    await load().catch((err) => setError(err.message));
    setBusy("");
  }

  const refresh = () => run("refresh", async () => {
    await api("/api/v1/jira/refresh", { method: "POST" });
    setFilters({});
  });

  function link(event) {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(event.currentTarget));
    run("link", async () => {
      await api(`${base}/jira`, { method: "PUT", body: JSON.stringify(values) });
      setChanging(false);
      setFilters({});
    });
  }

  const source = chosenSource ?? data?.sources?.[0]?.id ?? "";

  const propose = (event) => {
    event.preventDefault();
    run("propose", () => api(`${base}/jira/proposals`, {
      method: "POST", body: JSON.stringify({
        from_schedule: source === "schedule",
        wbs_draft_id: source && source !== "schedule" ? source : null,
        include_risk_tests: riskTests,
      }),
    }));
  };

  const decide = (action, decision) => {
    if (decision === "approve") setData((current) => ({ ...current, preview: null, executing: action }));
    return run(action.id, async () => {
      const result = await api(`${base}/agent/actions/${action.id}/${decision}`, { method: "POST" });
      if (decision === "approve") setMessage(result.result);
    });
  };

  function toggle(name, value) {
    setFilters((current) => ({ ...current, [name]: current[name] === value ? undefined : value }));
  }

  if (!data?.connected) {
    return (
      <section className="panel workspace-placeholder">
        <h2>Jira</h2>
        {error ? <p className="alert" role="alert">{error}</p> : <p>{data ? "Connect your Jira Cloud account first." : "Loading..."}</p>}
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
  const creating = Boolean(data.executing);
  const pending = data.executing || data.preview;
  const projectName = data.issues[0]?.project;

  return (
    <div className="jira-page">
      {error && <p className="alert" role="alert">{error}</p>}
      {message && <p className="hint" role="status">{message}</p>}
      {picking ? (
        <section className="panel">
          <h2>Link a Jira project</h2>
          {!canLink ? <p className="hint">A project manager or admin has to link the Jira project.</p> : <>
            <p className="hint">Not listed? Create the project in <a href={data.site_url} target="_blank" rel="noreferrer">Jira</a>, then reopen this tab.</p>
            <form onSubmit={link}>
              <label>Jira project
                <select name="project_key" required defaultValue="">
                  <option value="" disabled>{jiraProjects ? "Select a project" : "Loading..."}</option>
                  {jiraProjects?.map((item) => <option key={item.key} value={item.key}>{item.name} ({item.key})</option>)}
                </select>
              </label>
              <div className="agent-buttons">
                <button className="primary" disabled={Boolean(busy)}>Link project</button>
                {changing && <button className="secondary" type="button" onClick={() => setChanging(false)}>Cancel</button>}
              </div>
            </form>
          </>}
        </section>
      ) : <>
        <section className="panel">
          <LockedSetting title={`Jira project ${projectName ? `${projectName} (${data.project_key})` : data.project_key}`} badge="Linked"
            details={[["Site", data.site_url], ["Last refreshed", fetched ? fetched.toLocaleString() : "Not yet"]]}>
            <button className="primary" type="button" disabled={Boolean(busy) || creating} onClick={refresh}>{busy === "refresh" ? "Refreshing..." : "Refresh tickets"}</button>
            {canLink && <button className="secondary" type="button" disabled={Boolean(busy) || creating} onClick={() => setChanging(true)}>Change</button>}
          </LockedSetting>
          {data.truncated && <p className="hint">Only the most recently updated tickets of your account are kept.</p>}
        </section>
        {canPropose && (
          <section className="panel">
            <h2>Create tickets</h2>
            <p className="hint">Preview first. Nothing is created in Jira until you approve. The AI Assistant and MCP can also propose tickets.</p>
            <p className="hint">New tickets created from the schedule link to its tasks automatically. Existing tickets skipped as duplicates are not linked automatically.</p>
            <form className="jira-create" onSubmit={propose}>
              <label>Create from
                <select value={source} disabled={Boolean(busy) || creating} onChange={(event) => setSource(event.target.value)}>
                  {data.sources.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
                  <option value="">Nothing else, risk samples only</option>
                </select>
              </label>
              <label className="jira-check"><input type="checkbox" checked={riskTests} disabled={Boolean(busy) || creating} onChange={(event) => setRiskTests(event.target.checked)} />Optional: add six sample [TEST] risk tickets</label>
              <button className="secondary" disabled={Boolean(busy) || creating || (!source && !riskTests)}>{pending ? "Replace preview" : "Preview tickets"}</button>
            </form>
            {pending && (
              <article className="jira-proposal">
                <div className="locked-heading">
                  <strong>{pending.tickets.length} tickets for {pending.project_key}</strong>
                  <span className="jira-status">{creating ? "Creating..." : "Not created yet"}</span>
                </div>
                <p className="hint">From: {pending.source || "unknown"} · {["Epic", "Story", "Task", "Bug"]
                  .map((type) => [type, pending.tickets.filter((ticket) => ticket.type === type).length])
                  .filter(([, count]) => count)
                  .map(([type, count]) => `${type}: ${count}`).join(", ")}</p>
                {creating && <p className="hint" role="status">Ticket creation is in progress. You can leave this page and return to check its status.</p>}
                <Paged rows={pending.tickets} label="Ticket preview">{(page, start) => (
                  <div className="wbs-table-wrap jira-preview" role="region" aria-label="Ticket preview" tabIndex={0}>
                    <table className="jira-table">
                      <thead><tr>{["Type", "Summary", "Parent", "Due", "Priority"].map((name) => <th key={name}>{name}</th>)}</tr></thead>
                      <tbody>
                        {page.map((ticket, index) => (
                          <tr key={start + index}>
                            <td>{ticket.type}</td>
                            <td className={`jira-level-${ticket.type.toLowerCase()}`}>{ticket.summary}</td>
                            <td>{ticket.parent || ticket.epic || "-"}</td>
                            <td>{ticket.due || "-"}</td>
                            <td>{ticket.priority || "-"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}</Paged>
                <div className="agent-buttons">
                  <button className="primary" type="button" disabled={Boolean(busy) || creating} onClick={() => decide(pending, "approve")}>{creating ? "Creating..." : "Approve and create"}</button>
                  <button className="secondary" type="button" disabled={Boolean(busy) || creating} onClick={() => decide(pending, "reject")}>Discard</button>
                </div>
              </article>
            )}
            {data.history.length > 0 && <>
              <h3>Ticket creation history</h3>
              <p className="hint">Showing {data.history.length} of {data.history_total ?? data.history.length} completed requests</p>
              <div className="wbs-table-wrap" role="region" aria-label="Ticket creation history" tabIndex={0}>
                <table className="jira-table">
                  <thead><tr>{["Requested", "Source", "Status", "Result"].map((name) => <th key={name}>{name}</th>)}</tr></thead>
                  <tbody>
                    {data.history.map((item) => (
                      <tr key={item.id}>
                        <td>{item.created_at ? new Date(/Z|\+/.test(item.created_at) ? item.created_at : `${item.created_at}Z`).toLocaleString() : "-"}</td>
                        <td>{item.source || "Unknown source"}</td>
                        <td><span className={`jira-status ${item.status === "failed" ? "failed" : "done"}`}>{item.status === "failed" ? "Failed" : "Approved"}</span></td>
                        <td>{item.result}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>}
          </section>
        )}
      </>}
      {!data.project_key || changing ? null : !data.issues.length ? <section className="panel"><p className="hint">No tickets loaded for {data.project_key}.</p></section> : <>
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
        </div>
        <section className="panel">
          <div className="agent-buttons">
            <button className="secondary" type="button" disabled={Boolean(busy) || creating} onClick={refresh}>{busy === "refresh" ? "Refreshing..." : "Refresh list"}</button>
          </div>
          <label>Search {issues.length} of {data.issues.length} tickets
            <input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Key or summary" />
          </label>
          <Paged key={`${search}|${JSON.stringify(filters)}`} rows={issues} label="Jira tickets">{(page) => <div className="wbs-table-wrap" role="region" aria-label="Jira tickets" tabIndex={0}>
            <table className="jira-table">
              <thead><tr>{["Key", "Summary", "Status", "Priority", "Assignee", "Due"].map((name) => <th key={name}>{name}</th>)}</tr></thead>
              <tbody>
                {page.map((issue) => (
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
          </div>}</Paged>
        </section>
      </>}
    </div>
  );
}
