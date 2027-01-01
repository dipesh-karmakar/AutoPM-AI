import React, { useEffect, useRef, useState } from "react";
import useAiOperation from "./useAiOperation";

export default function AgentPanel({ api, projects, onChanged }) {
  const [projectId, setProjectId] = useState("");
  const selected = projects.some((project) => project.id === projectId) ? projectId : projects[0]?.id;

  if (!selected) {
    return (
      <section className="panel workspace-placeholder">
        <h1>AI Assistant</h1>
        <p>Create a project first, then ask the assistant about it.</p>
      </section>
    );
  }
  return (
    <section className="panel knowledge-panel">
      <div className="chat-heading">
        <div>
          <p className="eyebrow">AI ASSISTANT</p>
          <h2>Project agent</h2>
        </div>
        <label className="agent-select">Project
          <select value={selected} onChange={(event) => setProjectId(event.target.value)}>
            {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
          </select>
        </label>
      </div>
      <p className="hint chat-disclaimer">Reads this project's data and proposes changes. Nothing changes until you approve it.</p>
      <AgentChat key={selected} api={api} projectId={selected} onChanged={onChanged} />
    </section>
  );
}

function AgentChat({ api, projectId, onChanged }) {
  const base = `/api/v1/projects/${projectId}`;
  const aiOperation = useAiOperation(api, projectId);
  const [models, setModels] = useState([]);
  const [model, setModel] = useState("");
  const [turns, setTurns] = useState([]);
  const [actions, setActions] = useState([]);
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState("");
  const [busyAction, setBusyAction] = useState("");
  const [error, setError] = useState("");
  const conversationRef = useRef(null);

  async function refresh() {
    const [history, proposals] = await Promise.all([api(`${base}/chat/agent`), api(`${base}/agent/actions`)]);
    setTurns(history);
    setActions(proposals);
  }

  useEffect(() => {
    refresh().catch((err) => setError(err.message));
    api(`${base}/models`).then((data) => {
      const names = data.models.map((item) => item.name);
      setModels(data.models);
      setModel(names.includes(data.default) ? data.default : names[0] || "");
      if (data.local_error) setError(data.local_error);
    }).catch((err) => setError(err.message));
  }, []);

  useEffect(() => {
    const conversation = conversationRef.current;
    if (conversation) conversation.scrollTop = conversation.scrollHeight;
  }, [turns.length, pending]);

  async function send(event) {
    event.preventDefault();
    const text = message.trim();
    if (text.length < 2 || !model || pending) return;
    const online = model.startsWith("online/");
    if (online && !window.confirm("Send this message, recent agent chat and any project data the agent reads to the online provider? Provider charges and data policies apply.")) return;
    setError("");
    setMessage("");
    setPending(text);
    try {
      await aiOperation.run(`${base}/agent/messages`, { message: text, model, allow_external: online });
      await refresh();
    } catch (err) {
      setError(err.message);
      setMessage(text);
    } finally {
      setPending("");
    }
  }

  async function decide(action, decision) {
    setBusyAction(action.id);
    setError("");
    try {
      await api(`${base}/agent/actions/${action.id}/${decision}`, { method: "POST" });
      if (decision === "approve") onChanged();
    } catch (err) {
      setError(err.message);
    }
    await refresh().catch((err) => setError(err.message));
    setBusyAction("");
  }

  async function clear() {
    try {
      await api(`${base}/chat/agent`, { method: "DELETE" });
      setTurns([]);
    } catch (err) {
      setError(err.message);
    }
  }

  return (
    <>
      <div className="agent-toolbar">
        <label className="agent-select">AI model
          <select value={model} onChange={(event) => setModel(event.target.value)} disabled={Boolean(pending)}>
            {models.map((item) => <option key={item.name} value={item.name}>{item.label || item.name}</option>)}
          </select>
        </label>
        <button className="secondary chat-clear" type="button" disabled={!turns.length || Boolean(pending)} onClick={clear}>Clear chat</button>
      </div>
      {models.length > 0 && !models.some((item) => item.name.startsWith("online/")) && (
        <p className="hint">Online models are set per project. Choose a project with an API key, or add one to this project under Documents → AI model.</p>
      )}
      <div className="chat-conversation" role="log" aria-label="Agent conversation" aria-live="polite" tabIndex={0} ref={conversationRef}>
        {!turns.length && !pending && (
          <div className="chat-empty">
            <span className="chat-avatar" aria-hidden="true">AI</span>
            <h3>How can I help with this project?</h3>
            <p>For example: "Summarise the WBS" or "Set the project status to ON_HOLD".</p>
          </div>
        )}
        {[...turns, ...(pending ? [{ question: pending }] : [])].map((turn, index) => (
          <div className="chat-exchange" key={index}>
            <div className="chat-user">
              <span className="chat-label">You</span>
              <p>{turn.question}</p>
            </div>
            <div className="chat-response">
              <span className="chat-avatar" aria-hidden="true">AI</span>
              <div className="chat-response-content">
                <span className="chat-label">AI agent</span>
                {turn.answer ? <p className="chat-answer">{turn.answer}</p> : <p className="chat-pending">Working...</p>}
              </div>
            </div>
          </div>
        ))}
      </div>
      {actions.length > 0 && (
        <div className="agent-actions">
          <h3>Proposed changes</h3>
          {actions.map((action) => (
            <article className="source-card" key={action.id}>
              <p className="source-text">{action.summary}</p>
              {action.status === "pending" ? (
                <div className="agent-buttons">
                  <button className="primary" type="button" disabled={Boolean(busyAction)} onClick={() => decide(action, "approve")}>Approve</button>
                  <button className="secondary" type="button" disabled={Boolean(busyAction)} onClick={() => decide(action, "reject")}>Reject</button>
                </div>
              ) : <p className="hint">{action.status}{action.result ? ` · ${action.result}` : ""}</p>}
            </article>
          ))}
        </div>
      )}
      <form className="chat-composer" onSubmit={send}>
        <label htmlFor="agent-message">Your message</label>
        <div className="chat-input-row">
          <textarea
            id="agent-message"
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                event.currentTarget.form.requestSubmit();
              }
            }}
            maxLength={4000}
            rows={2}
            placeholder="Ask about this project or request a change..."
          />
          {pending ? (
            <button className="secondary" type="button" disabled={!aiOperation.canStop}
              onClick={async () => { const problem = await aiOperation.stop(); if (problem) setError(problem); }}>
              {aiOperation.stopping ? "Stopping..." : "Stop"}
            </button>
          ) : <button className="primary" type="submit" disabled={!model}>Send</button>}
        </div>
        {error && <p className="alert" role="alert">{error}</p>}
      </form>
    </>
  );
}
