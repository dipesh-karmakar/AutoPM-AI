import React, { useEffect, useState } from "react";
import Paged from "./Paged";
import useAiOperation from "./useAiOperation";

const ENDED = {
  failed: "The last analysis failed.",
  stopped: "The last analysis was stopped.",
  interrupted: "The last analysis was interrupted by a server restart. Run it again.",
};

export default function RiskAnalysis({ api, projectId, model, modelsLoading, renderModelPanel, register, jiraLinked, onJiraRefreshed, onUse }) {
  const base = `/api/v1/projects/${projectId}`;
  const aiOperation = useAiOperation(api, projectId);
  const [analysis, setAnalysis] = useState(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const running = starting || analysis?.status === "running";

  async function load() {
    setAnalysis((await api(`${base}/risks/analysis`)).analysis);
  }

  useEffect(() => { load().catch((err) => setError(err.message)); }, [projectId]);

  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(() => load().catch((err) => setError(err.message)), 3000);
    return () => clearInterval(timer);
  }, [running]);

  async function analyse() {
    const online = model.startsWith("online/");
    if (online && !window.confirm("Send this project's risk register, Jira ticket titles, assignees, due dates and schedule status to the selected online provider? Provider charges and data policies apply.")) return;
    setStarting(true);
    setError("");
    try {
      if (jiraLinked) {
        await api("/api/v1/jira/refresh", { method: "POST" });
        await onJiraRefreshed();
      }
      await aiOperation.run(`${base}/risks/analysis`, { model, allow_external: online });
    } catch (err) {
      setError(err.message);
    }
    await load().catch((err) => setError(err.message));
    setStarting(false);
  }

  async function stop() {
    try {
      if (aiOperation.canStop) {
        const message = await aiOperation.stop();
        if (message) setError(message);
      } else {
        await api(`${base}/ai/operations/${analysis.operation_id}/stop`, { method: "POST" });
      }
    } catch (err) {
      setError(err.message);
    }
  }

  const items = analysis?.items || [];
  const canStop = aiOperation.canStop || (!starting && analysis?.status === "running");

  return <>
    <section className="panel">
      <div className="panel-heading risk-ai-heading"><h2>AI risk analysis</h2>
        <div className="agent-buttons">
          {renderModelPanel(running)}
          <button className="primary" type="button" disabled={running || !model || modelsLoading} onClick={analyse}>
            {running ? "Analysing..." : "Analyse with AI"}
          </button>
          {running && <button className="secondary" type="button" disabled={!canStop || aiOperation.stopping} onClick={stop}>
            {aiOperation.stopping ? "Stopping..." : "Stop"}</button>}
        </div>
      </div>
      <p className="hint">Refreshes Jira, then sends open register risks, ticket signals and schedule status to the selected model. Suggestions are unverified; nothing changes until you save it.</p>
      {error && <p className="alert" role="alert">{error}</p>}
      {running && <p className="hint" role="status">
        {analysis?.status === "running" && analysis.selected
          ? `Analysed ${items.length} of ${analysis.selected} items.` : "Collecting current data..."} You can switch tabs and return.
      </p>}
      {!running && ENDED[analysis?.status] && <p className="hint">{ENDED[analysis.status]} {analysis.error}</p>}
      {analysis?.points?.length > 0 && <>
        <h3>Analysis points</h3>
        <ul>{analysis.points.map((point, index) => <li key={index}>{point}</li>)}</ul>
      </>}
      {items.length > 0 && <>
        <p className="hint">
          Showing {items.length} of {analysis.total} risk items, highest severity first · {analysis.model} · {new Date(/Z|\+/.test(analysis.updated_at) ? analysis.updated_at : `${analysis.updated_at}Z`).toLocaleString()}
        </p>
        <Paged rows={items} label="AI risk suggestions">{(page) => <div className="wbs-table-wrap risk-analysis" role="region" aria-label="AI risk suggestions" tabIndex={0}>
          <table className="jira-table">
            <thead><tr><th>Risk</th><th>Severity</th><th>AI analysis</th><th>Suggested mitigation</th><th>Action</th></tr></thead>
            <tbody>{page.map((item) => {
              const risk = register.find((entry) => item.ref === `register:${entry.id}`
                || (item.issue_key && entry.issue_key === item.issue_key && entry.status !== "closed")
                || entry.title === item.title);
              const saved = risk && item.suggestion && risk.mitigation === item.suggestion;
              return <tr key={item.ref}>
                <td>{item.issue_key ? `${item.issue_key} · ` : ""}{item.title}</td>
                <td>{item.severity}</td><td>{item.analysis}</td><td>{item.suggestion || "—"}</td>
                <td>{saved ? "Saved" : item.suggestion ? <button className="secondary" type="button" onClick={() => onUse(item, risk)}>
                  {risk ? "Use mitigation" : "Add to register"}</button> : "—"}</td>
              </tr>;
            })}</tbody>
          </table>
        </div>}</Paged>
      </>}
    </section>
  </>;
}
