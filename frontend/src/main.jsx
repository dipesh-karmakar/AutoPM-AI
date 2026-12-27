/*
# @file      main.jsx
# @brief     Displays command centre, project list, and project workspace screens.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3
*/

import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000";

async function api(path, options = {}) {
  const response = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-Dev-User": "demo-project-manager",
      ...options.headers,
    },
  });
  if (!response.ok) {
    throw new Error((await response.json()).detail || "Request failed");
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
        <span className="status">SYSTEM OK</span>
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

function DocumentsTab({ documents, selectedFile, setSelectedFile, uploadDocument, searchText, setSearchText, searchDocuments, searchResults, canDelete, deleteDocument, deletingDocumentId }) {
  return (
    <section className="document-layout">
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
        <form onSubmit={searchDocuments}>
          <input value={searchText} onChange={(event) => setSearchText(event.target.value)} placeholder="Search uploaded documents" />
          <button className="primary" type="submit">Search</button>
        </form>
        {searchResults.map((result) => (
          <article className="search-result" key={result.document_id}>
            <h3>{result.document_name}</h3>
            <p>{result.snippet}</p>
            <span>v{result.version} · {result.approval_status}</span>
          </article>
        ))}
      </div>
    </section>
  );
}

function ProjectWorkspace({ project, tab, setTab, documents, selectedFile, setSelectedFile, uploadDocument, searchText, setSearchText, searchDocuments, searchResults, canDelete, deleteDocument, deletingDocumentId }) {
  const tabs = ["Overview", "Documents", "WBS", "Risks", "Schedule", "Reports"];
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
      {tab === "Documents" ? (
        <DocumentsTab
          documents={documents}
          selectedFile={selectedFile}
          setSelectedFile={setSelectedFile}
          uploadDocument={uploadDocument}
          searchText={searchText}
          setSearchText={setSearchText}
          searchDocuments={searchDocuments}
          searchResults={searchResults}
          canDelete={canDelete}
          deleteDocument={deleteDocument}
          deletingDocumentId={deletingDocumentId}
        />
      ) : (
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
  const [selectedFile, setSelectedFile] = useState(null);
  const [me, setMe] = useState(null);
  const [name, setName] = useState("");
  const [customer, setCustomer] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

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
    try {
      const result = await api(`/api/v1/projects/${projectId}/documents`);
      setDocuments(result);
    } catch (err) {
      setError(err.message);
    }
  }

  async function openProject(project) {
    setSelectedProject(project);
    setProjectTab("Overview");
    setSearchResults([]);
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
        headers: { "X-Dev-User": "demo-project-manager" },
        body: formData,
      });
      if (!response.ok) {
        throw new Error((await response.json()).detail || "Upload failed");
      }
      setSelectedFile(null);
      await loadDocuments(selectedProject.id);
    } catch (err) {
      setError(err.message);
    }
  }

  async function searchDocuments(event) {
    event.preventDefault();
    if (!selectedProject || searchText.length < 2) {
      setError("Enter at least 2 characters");
      return;
    }
    try {
      const result = await api(
        `/api/v1/projects/${selectedProject.id}/documents/search?q=${encodeURIComponent(searchText)}`
      );
      setSearchResults(result.results);
    } catch (err) {
      setError(err.message);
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
      setDocuments((current) => current.filter((item) => item.id !== document.id));
      setSearchResults((current) => current.filter((item) => item.document_id !== document.id));
    } catch (err) {
      setError(err.message);
    } finally {
      setDeletingDocumentId("");
    }
  }

  function navigate(page) {
    setActivePage(page);
  }

  return (
    <div className="app-shell">
      <aside>
        <div className="brand">AutoPM <span>AI</span></div>
        <nav>
          <button className={activePage === "Command Centre" ? "active" : ""} onClick={() => navigate("Command Centre")}>Command Centre</button>
          <button className={activePage === "Projects" ? "active" : ""} onClick={() => navigate("Projects")}>Projects</button>
          <button className={activePage === "AI Assistant" ? "active" : ""} onClick={() => navigate("AI Assistant")}>AI Assistant</button>
        </nav>
        <div className="profile">{me?.user?.display_name || "Loading..."}</div>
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
            canDelete={["member", "manager", "admin"].includes(
              me?.projects?.find((project) => project.id === selectedProject.id)?.role
            )}
            deleteDocument={deleteDocument}
            deletingDocumentId={deletingDocumentId}
          />
        )}
        {activePage === "AI Assistant" && (
          <section className="panel workspace-placeholder">
            <h1>AI Assistant</h1>
            <p>Project knowledge assistant will be added after document grounding is completed.</p>
          </section>
        )}
      </main>
    </div>
  );
}

createRoot(document.getElementById("root")).render(<App />);
