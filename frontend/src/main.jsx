/*
# @file      main.jsx
# @brief     Displays command centre, project list, and project workspace screens.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3
*/

import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import WbsTab from "./WbsTab";
import RisksTab from "./RisksTab";
import GanttTab from "./GanttTab";
import ProjectOverview from "./ProjectOverview";
import ModelPanel from "./ModelPanel";
import AgentPanel from "./AgentPanel";
import ProjectJira from "./ProjectJira";
import useAiOperation from "./useAiOperation";
import { AuthGate, Settings, authHeaders, signOutIfExpired } from "./auth";
import "./styles.css";

const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000";

async function api(path, options = {}) {
  const response = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: {
      ...(options.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...authHeaders(),
      ...options.headers,
    },
  });
  if (!response.ok) {
    signOutIfExpired(response);
    const detail = (await response.json()).detail;
    throw new Error(Array.isArray(detail) ? detail.map((item) => item.msg).join("; ") : detail || "Request failed");
  }
  return response.status === 204 ? null : response.json();
}

function CommandCentre({ projects, openProject, createProject, name, setName, customer, setCustomer }) {
  return (
    <>
      <header>
        <div>
          <p className="eyebrow">PROJECT PORTFOLIO</p>
          <h1>Command Centre</h1>
        </div>
        <span className="status">DEVELOPMENT</span>
      </header>
      <section className="metrics">
        <article><span>Active projects</span><strong>{projects.length}</strong></article>
        <article><span>Overdue activities</span><strong>—</strong></article>
        <article><span>Open risks</span><strong>—</strong></article>
        <article><span>Upcoming milestones</span><strong>—</strong></article>
      </section>
      <section className="grid">
        <form className="panel" onSubmit={createProject}>
          <h2>Create project</h2>
          <label>Project name<input value={name} onChange={(event) => setName(event.target.value)} required /></label>
          <label>Customer<input value={customer} onChange={(event) => setCustomer(event.target.value)} /></label>
          <button className="primary" type="submit">Create project</button>
        </form>
        <div className="panel">
          <h2>Project portfolio</h2>
          {projects.length === 0 ? (
            <p className="empty">No projects available.</p>
          ) : projects.map((project) => (
            <button className="portfolio-row" key={project.id} onClick={() => openProject(project)}>
              <div>
                <h3>{project.name}</h3>
                <p>{project.customer || "Customer not specified"}</p>
              </div>
              <span>{project.status}</span>
            </button>
          ))}
        </div>
      </section>
    </>
  );
}

function ProjectsPage({ projects, loading, openProject }) {
  return (
    <>
      <header>
        <div>
          <p className="eyebrow">PROJECT MANAGEMENT</p>
          <h1>Projects</h1>
        </div>
        <span className="status">{projects.length} ACTIVE</span>
      </header>
      <section>
        <div className="panel project-list">
          <h2>All projects</h2>
          {loading ? <p>Loading...</p> : projects.length === 0 ? (
            <p className="empty">No projects yet.</p>
          ) : projects.map((project) => (
            <button className="project-row" key={project.id} onClick={() => openProject(project)}>
              <div>
                <h3>{project.name}</h3>
                <p>{project.customer || "Customer not specified"}</p>
              </div>
              <span>{project.status}</span>
            </button>
          ))}
        </div>
      </section>
    </>
  );
}

function KnowledgePanel({ projectId, documentKey, canImport, uploadPanel, documentPanels, models, providers, model, setModel, modelsLoading, modelError, setModelError, loadModels }) {
  const aiOperation = useAiOperation(api, projectId);
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState([]);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState("");
  const conversationRef = useRef(null);
  const previousDocuments = useRef(documentKey);
  const answerRequest = useRef(0);

  useEffect(() => {
    const conversation = conversationRef.current;
    if (conversation) conversation.scrollTop = conversation.scrollHeight;
  }, [messages.length]);

  function loadHistory() {
    const requestId = answerRequest.current;
    api(`/api/v1/projects/${projectId}/chat/documents`).then((turns) => {
      if (requestId !== answerRequest.current) return;
      setMessages((current) => (current.length ? current : turns.map((turn) => ({ ...turn, status: "complete" }))));
    }).catch((err) => setError(err.message));
  }

  useEffect(loadHistory, []);

  useEffect(() => {
    if (previousDocuments.current === documentKey) return;
    previousDocuments.current = documentKey;
    answerRequest.current += 1;
    const pending = messages.find((message) => message.status === "pending");
    setMessages([]);
    if (pending) {
      setQuestion((current) => current || pending.question);
      setError("Documents changed while answering. Please resend your question.");
    }
    loadHistory();
  }, [documentKey]);

  async function clearChat() {
    try {
      await api(`/api/v1/projects/${projectId}/chat/documents`, { method: "DELETE" });
      answerRequest.current += 1;
      setMessages([]);
      setError("");
    } catch (err) {
      setError(err.message);
    }
  }

  async function askQuestion(event) {
    event.preventDefault();
    const text = question.trim();
    if (text.length < 2) {
      setError("Enter a question with at least 2 characters.");
      return;
    }
    const online = model.startsWith("online/");
    const destination = model.startsWith("online/openrouter/") ? "OpenRouter and its upstream model provider" : "the selected online provider";
    if (online && !window.confirm(`Send this question, recent chat history and matching document passages to ${destination}? Provider charges and data policies apply.`)) return;
    setError("");
    setQuestion("");
    setMessages((current) => [...current, { question: text, model, status: "pending" }]);
    setAsking(true);
    const history = messages
      .filter((message) => message.status === "complete")
      .slice(-3)
      .map((message) => ({ question: message.question, answer: Array.from(message.answer).slice(0, 1500).join("") }));
    const requestId = ++answerRequest.current;
    try {
      const answer = await aiOperation.run(`/api/v1/projects/${projectId}/knowledge/answer`, {
        question: text, model, history, allow_external: online,
      });
      if (requestId === answerRequest.current) {
        setMessages((current) => current.map((message, index) => (
          index === current.length - 1 ? { ...message, ...answer, status: "complete" } : message
        )));
      }
    } catch (err) {
      if (requestId === answerRequest.current) {
        setMessages((current) => current.map((message, index) => (
          index === current.length - 1 ? {
            ...message, error: err.message, status: err.message.startsWith("Stopped") ? "stopped" : "error",
          } : message
        )));
      }
    } finally {
      setAsking(false);
    }
  }

  return (
    <section className="document-layout">
    <div className="document-sidebar">
    {uploadPanel}
    <ModelPanel apiUrl={API_URL} projectId={projectId} canImport={canImport} models={models} providers={providers} model={model}
      setModel={setModel} modelsLoading={modelsLoading} modelError={modelError} setModelError={setModelError}
      loadModels={loadModels} disabled={asking} />
    </div>
    <div className="document-content">
    {documentPanels}
    <section className="panel knowledge-panel" aria-labelledby="knowledge-heading">
      <div className="chat-heading">
        <div>
          <p className="eyebrow">AI ASSISTANT</p>
          <h2 id="knowledge-heading">Ask about project documents</h2>
        </div>
        <button className="secondary chat-clear" type="button" disabled={!messages.length || asking} onClick={clearChat}>Clear chat</button>
      </div>
      <p className="hint chat-disclaimer">Answers use matching project passages. Verify sources, especially drafts. Internet search is not connected; generated links are unverified.</p>
      <div className="chat-conversation" role="log" aria-label="Document question conversation" aria-live="polite" tabIndex={0} ref={conversationRef}>
        {messages.length === 0 && (
          <div className="chat-empty">
            <span className="chat-avatar" aria-hidden="true">AI</span>
            <h3>What would you like to know?</h3>
            <p>Ask a question about the documents in this project.</p>
          </div>
        )}
        {messages.map((message, index) => (
          <div className="chat-exchange" key={index}>
            <div className="chat-user">
              <span className="chat-label">You</span>
              <p>{message.question}</p>
            </div>
            <div className="chat-response">
              <span className="chat-avatar" aria-hidden="true">AI</span>
              <div className="chat-response-content">
                <span className="chat-label">AI assistant</span>
                {message.status === "pending" && <p className="chat-pending">Searching documents and preparing an answer. Indexing or model processing may take several minutes...</p>}
                {message.status === "error" && <p className="alert" role="alert">{message.error}</p>}
                {message.status === "stopped" && <p className="hint" role="status">{message.error}</p>}
                {message.status === "complete" && (
                  <>
                    {message.citation_status === "no_matches" && <h3>No matching passages</h3>}
                    {message.citation_status === "unsupported" && <h3>No supporting passages</h3>}
                    <p className="chat-answer">{message.answer}</p>
                    {message.citation_status === "uncited" && <p className="hint citation-warning">The model did not cite a source for this answer.</p>}
                    {message.citation_status === "invalid" && <p className="alert" role="alert">The model's citations are invalid or inconsistent. Check this answer carefully.</p>}
                    {message.sources.length > 0 && (
                      <>
                        <details className="answer-details">
                          <summary>Cited passages ({message.sources.length})</summary>
                          <div className="answer-details-content" role="region" aria-label="Source passages" tabIndex={0}>
                            {message.sources.map((source) => (
                              <article className="source-card" key={`${source.document_id}-${source.citation_number}`}>
                                <div className="source-heading">
                                  <span className="source-number">[{source.citation_number}]</span>
                                  <div>
                                    <h4>{source.document_name}</h4>
                                    <p className="hint">v{source.version} · {source.approval_status} · {source.page_number != null ? `PDF page ${source.page_number}` : "Page unavailable"}</p>
                                  </div>
                                </div>
                                <p className="source-text">{source.text}</p>
                              </article>
                            ))}
                          </div>
                        </details>
                        <details className="answer-details">
                          <summary>AI model thought</summary>
                          <div className="answer-details-content" role="region" aria-label="AI model thought" tabIndex={0}>
                            <p>Model thought traces are not available in this app. The answer was generated using {message.model || "the selected model"} and semantically matched document passages.</p>
                          </div>
                        </details>
                      </>
                    )}
                  </>
                )}
              </div>
            </div>
          </div>
        ))}
      </div>
      <form className="chat-composer" onSubmit={askQuestion}>
        <label htmlFor="document-question">Your question</label>
        <div className="chat-input-row">
          <textarea
            id="document-question"
            value={question}
            onChange={(event) => { setQuestion(event.target.value); setError(""); }}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                if (!asking && model && !modelsLoading) event.currentTarget.form.requestSubmit();
              }
            }}
            maxLength={1000}
            rows={2}
            placeholder="Ask a question about your project documents..."
          />
          {asking ? (
            <button className="secondary" type="button" disabled={!aiOperation.canStop}
              onClick={async () => { const message = await aiOperation.stop(); if (message) setError(message); }}>
              {aiOperation.stopping ? "Stopping..." : model.startsWith("online/") ? "Stop" : "Stop & unload"}
            </button>
          ) : <button className="primary" type="submit" disabled={!model || modelsLoading}>Send</button>}
        </div>
        {error && <p className="alert" role="alert">{error}</p>}
        <p className="chat-footnote">Your chat is saved for this project; the last 3 exchanges are used for follow-up questions. Enter to send; Shift+Enter for a new line.</p>
      </form>
    </section>
    </div>
    </section>
  );
}

function DocumentsTab({ projectId, documents, selectedFile, setSelectedFile, uploadDocument, searchText, setSearchText, searchDocuments, searchResults, searchStatus, searchedText, canDelete, canImport, deleteDocument, deletingDocumentId, models, providers, model, setModel, modelsLoading, modelError, setModelError, loadModels }) {
  const uploadPanel = (
      <form className="panel upload-panel" onSubmit={uploadDocument}>
        <h2>Upload document</h2>
        <p className="hint">PDF, DOCX, TXT, MD or CSV. Maximum 20 MB.</p>
        <label className="file-picker">
          <input
            className="file-input"
            type="file"
            accept=".pdf,.docx,.txt,.md,.csv"
            onChange={(event) => setSelectedFile(event.target.files[0] || null)}
          />
          <span>Choose file</span>
        </label>
        {selectedFile && <p className="selected-file">{selectedFile.name}</p>}
        <button className="primary" type="submit">Upload to project</button>
      </form>
  );
  const documentPanels = (
    <>
      <div className="panel document-panel">
        <div className="panel-heading">
          <h2>Project documents</h2>
          <span>{documents.length} files</span>
        </div>
        {documents.length === 0 ? (
          <p className="empty">No documents uploaded.</p>
        ) : documents.map((document) => (
          <article className="document-row" key={document.id}>
            <div className="document-icon">DOC</div>
            <div>
              <h3>{document.original_name}</h3>
              <p>{document.status} · {document.approval_status} · v{document.version}</p>
            </div>
            <span>{Math.round(document.size_bytes / 1024)} KB</span>
            {canDelete && (
              <button
                className="delete-document"
                type="button"
                disabled={deletingDocumentId === document.id}
                onClick={() => deleteDocument(document)}
                aria-label={`Delete ${document.original_name}`}
              >
                {deletingDocumentId === document.id ? "Deleting..." : "Delete"}
              </button>
            )}
          </article>
        ))}
      </div>

      <div className="panel search-panel">
        <h2>Search project knowledge</h2>
        <p className="hint">Search for an exact word or phrase in uploaded document text. This does not answer questions yet.</p>
        <form onSubmit={searchDocuments}>
          <input aria-label="Search uploaded documents" value={searchText} onChange={(event) => setSearchText(event.target.value)} placeholder="Enter a word or phrase" />
          <button className="primary" type="submit" disabled={searchStatus === "loading"}>{searchStatus === "loading" ? "Searching..." : "Search"}</button>
        </form>
        <div role="status" aria-live="polite">
          {searchStatus === "loading" && <p className="hint">Searching documents...</p>}
          {searchStatus === "complete" && searchResults.length === 0 && (
            <p className="empty">No results for "{searchedText}". Try a different word or phrase.</p>
          )}
        </div>
        {searchResults.map((result) => (
          <article className="search-result" key={result.document_id}>
            <h3>{result.document_name}</h3>
            <p>{result.snippet}</p>
            <span>v{result.version} · {result.approval_status}</span>
          </article>
        ))}
      </div>
    </>
  );
  return (
    <KnowledgePanel
      key={projectId}
      projectId={projectId}
      documentKey={JSON.stringify(documents.map((document) => document.id).sort())}
      canImport={canImport}
      uploadPanel={uploadPanel}
      documentPanels={documentPanels}
      models={models}
      providers={providers}
      model={model}
      setModel={setModel}
      modelsLoading={modelsLoading}
      modelError={modelError}
      setModelError={setModelError}
      loadModels={loadModels}
    />
  );
}

function ProjectWorkspace({ project, tab, setTab, documents, selectedFile, setSelectedFile, uploadDocument, searchText, setSearchText, searchDocuments, searchResults, searchStatus, searchedText, canDelete, canImport, deleteDocument, deletingDocumentId, setWbsDirty, role, openSettings }) {
  const tabs = ["Overview", "Documents", "WBS", "Schedule", "Jira", "Risks", "Reports"];
  const [documentsOpenedFor, setDocumentsOpenedFor] = useState(null);
  const [wbsOpenedFor, setWbsOpenedFor] = useState(null);
  const [scheduleOpenedFor, setScheduleOpenedFor] = useState(null);
  // Remounts the Schedule tab so it shows a version sent from the WBS tab.
  const [scheduleVersion, setScheduleVersion] = useState(0);
  const [models, setModels] = useState([]);
  const [providers, setProviders] = useState([]);
  const [model, setModel] = useState("");
  const [modelsLoading, setModelsLoading] = useState(true);
  const [modelError, setModelError] = useState("");

  async function loadModels(preferred = "") {
    setModelsLoading(true);
    setModelError("");
    try {
      const data = await api(`/api/v1/projects/${project.id}/models`);
      setModels(data.models);
      setProviders(data.providers || []);
      if (data.local_error) setModelError(data.local_error);
      setModel((current) => {
        const names = data.models.map((item) => item.name);
        const firstLocal = data.models.find((item) => !item.online)?.name;
        return [preferred, current, data.default, firstLocal].find((name) => names.includes(name)) || "";
      });
    } catch (err) {
      setModels([]);
      setModel("");
      setModelError(err.message);
    } finally {
      setModelsLoading(false);
    }
  }

  useEffect(() => {
    loadModels();
  }, [project.id]);

  useEffect(() => {
    if (tab === "Documents") setDocumentsOpenedFor(project.id);
    if (tab === "WBS") setWbsOpenedFor(project.id);
    if (tab === "Schedule") setScheduleOpenedFor(project.id);
  }, [project.id, tab]);

  return (
    <>
      <header className="project-header">
        <div>
          <p className="eyebrow">{project.customer || "PROJECT WORKSPACE"}</p>
          <h1>{project.name}</h1>
        </div>
        <span className="status">{project.status}</span>
      </header>
      <nav className="project-tabs">
        {tabs.map((item) => (
          <button key={item} className={tab === item ? "active" : ""} onClick={() => setTab(item)}>{item}</button>
        ))}
      </nav>
      {tab === "Overview" && <ProjectOverview project={project} documents={documents} api={api} openTab={setTab} />}
      {(tab === "Documents" || documentsOpenedFor === project.id) && (
        <div hidden={tab !== "Documents"}>
          <DocumentsTab
            key={project.id}
            projectId={project.id}
            documents={documents}
            selectedFile={selectedFile}
            setSelectedFile={setSelectedFile}
            uploadDocument={uploadDocument}
            searchText={searchText}
            setSearchText={setSearchText}
            searchDocuments={searchDocuments}
            searchResults={searchResults}
            searchStatus={searchStatus}
            searchedText={searchedText}
            canDelete={canDelete}
            canImport={canImport}
            deleteDocument={deleteDocument}
            deletingDocumentId={deletingDocumentId}
            models={models}
            providers={providers}
            model={model}
            setModel={setModel}
            modelsLoading={modelsLoading}
            modelError={modelError}
            setModelError={setModelError}
            loadModels={loadModels}
          />
        </div>
      )}
      {(tab === "WBS" || wbsOpenedFor === project.id) && (
        <div hidden={tab !== "WBS"}>
          <WbsTab
            key={project.id}
            api={api}
            projectId={project.id}
            documents={documents}
            canEdit={canDelete}
            model={model}
            modelsLoading={modelsLoading}
            renderModelPanel={(disabled) => (
              <ModelPanel apiUrl={API_URL} projectId={project.id} canImport={canImport} models={models} providers={providers} model={model}
                setModel={setModel} modelsLoading={modelsLoading} modelError={modelError} setModelError={setModelError}
                loadModels={loadModels} disabled={disabled} />
            )}
            setWorkspaceDirty={setWbsDirty}
            onScheduleSent={() => { setScheduleVersion((current) => current + 1); setTab("Schedule"); }}
          />
        </div>
      )}
      {(tab === "Schedule" || scheduleOpenedFor === project.id) && (
        <div hidden={tab !== "Schedule"}>
          <GanttTab key={`${project.id}-${scheduleVersion}`} api={api} projectId={project.id} canEdit={canDelete} />
        </div>
      )}
      {tab === "Jira" && <ProjectJira key={project.id} api={api} projectId={project.id} role={role} openSettings={openSettings} />}
      {tab === "Risks" && <RisksTab key={project.id} api={api} projectId={project.id} role={role} model={model}
        modelsLoading={modelsLoading} renderModelPanel={(disabled) => (
          <ModelPanel compact apiUrl={API_URL} projectId={project.id} canImport={canImport} models={models} providers={providers} model={model}
            setModel={setModel} modelsLoading={modelsLoading} modelError={modelError} setModelError={setModelError}
            loadModels={loadModels} disabled={disabled} />
        )} />}
      {!["Overview", "Documents", "WBS", "Schedule", "Jira", "Risks"].includes(tab) && (
        <section className="panel workspace-placeholder">
          <h2>{tab}</h2>
          <p>This project module will be added in the next implementation phase.</p>
        </section>
      )}
    </>
  );
}

function App() {
  const [projects, setProjects] = useState([]);
  const [selectedProject, setSelectedProject] = useState(null);
  const [activePage, setActivePage] = useState("Command Centre");
  const [projectTab, setProjectTab] = useState("Overview");
  const [documents, setDocuments] = useState([]);
  const [deletingDocumentId, setDeletingDocumentId] = useState("");
  const [searchText, setSearchText] = useState("");
  const [searchResults, setSearchResults] = useState([]);
  const [searchStatus, setSearchStatus] = useState("idle");
  const [searchedText, setSearchedText] = useState("");
  const searchRequest = useRef(0);
  const documentsRequest = useRef(0);
  const [selectedFile, setSelectedFile] = useState(null);
  const [me, setMe] = useState(null);
  const [name, setName] = useState("");
  const [customer, setCustomer] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [wbsDirty, setWbsDirty] = useState(false);

  async function load() {
    setLoading(true);
    setError("");
    try {
      const [profile, projectList] = await Promise.all([
        api("/api/v1/me"),
        api("/api/v1/projects"),
      ]);
      setMe(profile);
      setProjects(projectList);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
  }, []);

  async function loadDocuments(projectId) {
    const requestId = ++documentsRequest.current;
    try {
      const result = await api(`/api/v1/projects/${projectId}/documents`);
      if (requestId === documentsRequest.current) setDocuments(result);
    } catch (err) {
      if (requestId === documentsRequest.current) setError(err.message);
    }
  }

  async function openProject(project) {
    searchRequest.current += 1;
    setSelectedProject(project);
    setProjectTab("Overview");
    setDocuments([]);
    setSearchText("");
    setSearchResults([]);
    setSearchStatus("idle");
    setSearchedText("");
    setActivePage("Project");
    await loadDocuments(project.id);
  }

  async function createProject(event) {
    event.preventDefault();
    setError("");
    try {
      await api("/api/v1/projects", {
        method: "POST",
        body: JSON.stringify({ name, customer: customer || null }),
      });
      setName("");
      setCustomer("");
      await load();
    } catch (err) {
      setError(err.message);
    }
  }

  async function uploadDocument(event) {
    event.preventDefault();
    if (!selectedProject || !selectedFile) {
      setError("Select a project and a document");
      return;
    }
    setError("");
    const formData = new FormData();
    formData.append("file", selectedFile);
    try {
      const response = await fetch(`${API_URL}/api/v1/projects/${selectedProject.id}/documents`, {
        method: "POST",
        headers: authHeaders(),
        body: formData,
      });
      if (!response.ok) {
        signOutIfExpired(response);
        throw new Error((await response.json()).detail || "Upload failed");
      }
      searchRequest.current += 1;
      setSearchResults([]);
      setSearchStatus("idle");
      setSelectedFile(null);
      await loadDocuments(selectedProject.id);
    } catch (err) {
      setError(err.message);
    }
  }

  async function searchDocuments(event) {
    event.preventDefault();
    const query = searchText.trim();
    if (!selectedProject || query.length < 2) {
      searchRequest.current += 1;
      setSearchResults([]);
      setSearchStatus("idle");
      setError("Enter at least 2 characters");
      return;
    }
    const requestId = ++searchRequest.current;
    setError("");
    setSearchResults([]);
    setSearchedText(query);
    setSearchStatus("loading");
    try {
      const result = await api(
        `/api/v1/projects/${selectedProject.id}/documents/search?q=${encodeURIComponent(query)}`
      );
      if (requestId === searchRequest.current) {
        setSearchResults(result.results);
        setSearchStatus("complete");
      }
    } catch (err) {
      if (requestId === searchRequest.current) {
        setSearchStatus("idle");
        setError(err.message);
      }
    }
  }

  async function deleteDocument(document) {
    if (!selectedProject || !window.confirm(`Permanently delete "${document.original_name}"?`)) {
      return;
    }

    setError("");
    setDeletingDocumentId(document.id);
    try {
      await api(`/api/v1/projects/${selectedProject.id}/documents/${document.id}`, {
        method: "DELETE",
      });
      searchRequest.current += 1;
      setDocuments((current) => current.filter((item) => item.id !== document.id));
      setSearchResults([]);
      setSearchStatus("idle");
    } catch (err) {
      setError(err.message);
    } finally {
      setDeletingDocumentId("");
    }
  }

  function navigate(page) {
    if (activePage === "Project" && wbsDirty && !window.confirm("Discard unsaved WBS changes?")) return;
    setWbsDirty(false);
    setActivePage(page);
  }

  return (
    <div className="app-shell">
      <aside>
        <div className="brand"><span className="brand-mark">A</span><div>AutoPM <span>AI</span><small>PROJECT INTELLIGENCE</small></div></div>
        <p className="nav-label">WORKSPACE</p>
        <nav>
          <button className={activePage === "Command Centre" ? "active" : ""} onClick={() => navigate("Command Centre")}>Command Centre</button>
          <button className={activePage === "Projects" ? "active" : ""} onClick={() => navigate("Projects")}>Projects</button>
          <button className={activePage === "AI Assistant" ? "active" : ""} onClick={() => navigate("AI Assistant")}>AI Assistant</button>
          <button className={activePage === "Settings" ? "active" : ""} onClick={() => navigate("Settings")}>Settings</button>
        </nav>
        <div className="profile"><span className="avatar">{me?.user?.display_name?.[0]?.toUpperCase() || "D"}</span><div><strong>{me?.user?.display_name || "Loading..."}</strong><small>Development workspace</small></div></div>
      </aside>
      <main>
        {error && <div className="alert">{error}</div>}
        {activePage === "Command Centre" && (
          <CommandCentre
            projects={projects}
            openProject={openProject}
            createProject={createProject}
            name={name}
            setName={setName}
            customer={customer}
            setCustomer={setCustomer}
          />
        )}
        {activePage === "Projects" && (
          <ProjectsPage
            projects={projects}
            loading={loading}
            openProject={openProject}
          />
        )}
        {activePage === "Project" && selectedProject && (
          <ProjectWorkspace
            key={selectedProject.id}
            project={selectedProject}
            tab={projectTab}
            setTab={setProjectTab}
            documents={documents}
            selectedFile={selectedFile}
            setSelectedFile={setSelectedFile}
            uploadDocument={uploadDocument}
            searchText={searchText}
            setSearchText={setSearchText}
            searchDocuments={searchDocuments}
            searchResults={searchResults}
            searchStatus={searchStatus}
            searchedText={searchedText}
            canDelete={["member", "manager", "admin"].includes(
              me?.projects?.find((project) => project.id === selectedProject.id)?.role
            )}
            canImport={me?.projects?.find((project) => project.id === selectedProject.id)?.role === "admin"}
            deleteDocument={deleteDocument}
            deletingDocumentId={deletingDocumentId}
            setWbsDirty={setWbsDirty}
            role={me?.projects?.find((project) => project.id === selectedProject.id)?.role}
            openSettings={() => navigate("Settings")}
          />
        )}
        {activePage === "Settings" && <Settings apiUrl={API_URL} projects={projects.filter((project) =>
          me?.projects?.find((item) => item.id === project.id)?.role === "admin"
        )} />}
        {activePage === "AI Assistant" && <AgentPanel api={api} projects={projects} onChanged={load} />}
      </main>
    </div>
  );
}

createRoot(document.getElementById("root")).render(<AuthGate apiUrl={API_URL}><App /></AuthGate>);
