/*
# @file      main.jsx
# @brief     Displays the simple AutoPM-AI project command centre.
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

function App() {
  const [projects, setProjects] = useState([]);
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

  async function submitProject(event) {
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

  return (
    <div className="app-shell">
      <aside>
        <div className="brand">AutoPM <span>AI</span></div>
        <nav>
          <button className="active">Command Centre</button>
          <button>Projects</button>
          <button>AI Assistant</button>
        </nav>
        <div className="profile">{me?.user?.display_name || "Loading..."}</div>
      </aside>
      <main>
        <header>
          <div>
            <p className="eyebrow">PROJECT COMMAND CENTRE</p>
            <h1>Projects</h1>
          </div>
          <span className="status">SYSTEM OK</span>
        </header>

        {error && <div className="alert">{error}</div>}

        <section className="metrics">
          <article><span>Active projects</span><strong>{projects.length}</strong></article>
          <article><span>Overdue activities</span><strong>—</strong></article>
          <article><span>Open risks</span><strong>—</strong></article>
          <article><span>Upcoming milestones</span><strong>—</strong></article>
        </section>

        <section className="grid">
          <form className="panel" onSubmit={submitProject}>
            <h2>Create project</h2>
            <label>Project name<input value={name} onChange={(e) => setName(e.target.value)} required /></label>
            <label>Customer<input value={customer} onChange={(e) => setCustomer(e.target.value)} /></label>
            <button className="primary" type="submit">Create project</button>
          </form>

          <div className="panel project-list">
            <h2>Active projects</h2>
            {loading ? <p>Loading...</p> : projects.length === 0 ? (
              <p className="empty">No projects yet. Create the first one.</p>
            ) : projects.map((project) => (
              <article key={project.id}>
                <div>
                  <h3>{project.name}</h3>
                  <p>{project.customer || "Customer not specified"}</p>
                </div>
                <span>{project.status}</span>
              </article>
            ))}
          </div>
        </section>
      </main>
    </div>
  );
}

createRoot(document.getElementById("root")).render(<App />);

