import React, { useEffect, useState } from "react";
import LockedSetting from "./LockedSetting";

const TOKEN_KEY = "autopm-token";
let mode = "dev";

export function authHeaders() {
  if (mode === "dev") return { "X-Dev-User": "demo-project-manager" };
  const token = localStorage.getItem(TOKEN_KEY);
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export function signOutIfExpired(response) {
  if (response.status === 401 && mode === "local" && localStorage.getItem(TOKEN_KEY)) {
    localStorage.removeItem(TOKEN_KEY);
    window.location.reload();
  }
}

async function request(apiUrl, path, options = {}) {
  const response = await fetch(`${apiUrl}/api/v1/auth${path}`, {
    ...options,
    headers: { "Content-Type": "application/json", ...authHeaders() },
  });
  if (!response.ok) {
    signOutIfExpired(response);
    const detail = (await response.json()).detail;
    throw new Error(Array.isArray(detail) ? detail.map((item) => `${item.loc.at(-1)}: ${item.msg}`).join("; ") : detail);
  }
  return response.status === 204 ? null : response.json();
}

export function AuthGate({ apiUrl, children }) {
  const [status, setStatus] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    request(apiUrl, "/status").then((result) => { mode = result.mode; setStatus(result); })
      .catch((err) => setError(err.message));
  }, [apiUrl]);

  if (!status) return <p className={error ? "alert" : "hint"}>{error || "Loading..."}</p>;
  if (mode !== "local" || localStorage.getItem(TOKEN_KEY)) return children;

  async function submit(event) {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(event.currentTarget));
    setBusy(true);
    setError("");
    try {
      if (status.setup_required) {
        await request(apiUrl, "/setup", { method: "POST", body: JSON.stringify(values) });
        setStatus({ ...status, setup_required: false });
      }
      const { token } = await request(apiUrl, "/login", { method: "POST", body: JSON.stringify(values) });
      localStorage.setItem(TOKEN_KEY, token);
      window.location.reload();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  }

  return (
    <div className="login-page">
      <form className="panel login-card" onSubmit={submit}>
        <p className="eyebrow">AUTOPM AI</p>
        <h1>{status.setup_required ? "Create administrator" : "Sign in"}</h1>
        {status.setup_required && <>
          <p className="hint">This first account takes over the existing projects. Use at least 10 password characters.</p>
          <label>Name<input name="display_name" required autoComplete="name" /></label>
        </>}
        <label>Email<input name="email" type="email" required autoComplete="username" /></label>
        <label>Password<input name="password" type="password" required maxLength={128}
          minLength={status.setup_required ? 10 : undefined}
          autoComplete={status.setup_required ? "new-password" : "current-password"} /></label>
        {error && <p className="alert" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{status.setup_required ? "Create account" : "Sign in"}</button>
      </form>
    </div>
  );
}

function JiraSettings({ apiUrl }) {
  const [connection, setConnection] = useState(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);

  async function call(method, body) {
    const response = await fetch(`${apiUrl}/api/v1/jira`, {
      method, body: body && JSON.stringify(body),
      headers: { "Content-Type": "application/json", ...authHeaders() },
    });
    if (!response.ok) {
      signOutIfExpired(response);
      const detail = (await response.json()).detail;
      throw new Error(Array.isArray(detail) ? detail.map((item) => `${item.loc.at(-1)}: ${item.msg}`).join("; ") : detail);
    }
    return response.status === 204 ? { connected: false } : response.json();
  }

  useEffect(() => {
    call("GET").then(setConnection).catch((err) => setError(err.message));
  }, [apiUrl]);

  async function run(method, body, done) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      setConnection(await call(method, body));
      setMessage(done);
      setEditing(false);
    } catch (err) {
      setError(err.message);
    }
    setBusy(false);
  }

  function save(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    if (!values.api_token) delete values.api_token;
    form.elements.api_token.value = "";
    run("PUT", values, "Jira connected. Open a project's Jira tab.");
  }

  function disconnect() {
    if (window.confirm("Disconnect Jira and delete the saved token and tickets?")) {
      run("DELETE", undefined, "Jira disconnected.");
    }
  }

  const locked = connection?.connected && !editing;
  return (
    <section className="panel">
      <h2>Jira connection</h2>
      <p className="hint">Only visible to you. Tickets are created only after you approve them. Create a classic API token (without scopes) at{" "}
        <a href="https://id.atlassian.com/manage-profile/security/api-tokens" target="_blank" rel="noreferrer">Atlassian account settings</a>.</p>
      {locked && (
        <LockedSetting title="Jira Cloud" badge="Connected"
          details={[["Site", connection.site_url], ["Email", connection.email], ["API token", "••••••••"]]}>
          <button className="secondary" type="button" onClick={() => { setEditing(true); setMessage(""); }}>Edit</button>
          <button className="delete-document" type="button" disabled={busy} onClick={disconnect}>Disconnect</button>
        </LockedSetting>
      )}
      {connection && !locked && (
        <form onSubmit={save}>
          <label>Jira site URL<input name="site_url" type="url" required placeholder="https://yourname.atlassian.net" defaultValue={connection.site_url} /></label>
          <label>Jira email<input name="email" type="email" required autoComplete="off" defaultValue={connection.email} /></label>
          <label>API token<input name="api_token" type="password" required={!connection.connected} autoComplete="new-password"
            placeholder={connection.connected ? "Leave empty to keep the saved token" : ""} /></label>
          <div className="agent-buttons">
            <button className="primary" disabled={busy}>{connection.connected ? "Save changes" : "Connect"}</button>
            {connection.connected && <button className="secondary" type="button" disabled={busy}
              onClick={() => { setEditing(false); setError(""); }}>Cancel</button>}
          </div>
        </form>
      )}
      {error && <p className="alert" role="alert">{error}</p>}
      {message && <p className="hint" role="status">{message}</p>}
    </section>
  );
}

export function Settings({ apiUrl, projects }) {
  const [account, setAccount] = useState(null);
  const [tokens, setTokens] = useState([]);
  const [newToken, setNewToken] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (mode !== "local") return;
    Promise.all([request(apiUrl, "/account"), request(apiUrl, "/tokens")])
      .then(([profile, list]) => { setAccount(profile); setTokens(list); })
      .catch((err) => setError(err.message));
  }, [apiUrl]);

  async function run(action) {
    setError("");
    setMessage("");
    try { await action(); } catch (err) { setError(err.message); }
  }

  function createToken(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    run(async () => {
      const created = await request(apiUrl, "/tokens", { method: "POST", body: JSON.stringify(values) });
      setNewToken(created.token);
      setTokens((current) => [created, ...current]);
      form.reset();
    });
  }

  function revoke(id) {
    run(async () => {
      await request(apiUrl, `/tokens/${id}`, { method: "DELETE" });
      setTokens((current) => current.filter((item) => item.id !== id));
      setNewToken("");
    });
  }

  function addUser(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    if (!values.project_id) delete values.project_id;
    run(async () => {
      await request(apiUrl, "/users", { method: "POST", body: JSON.stringify(values) });
      setMessage(`Added ${values.email}.`);
      form.reset();
    });
  }

  function signOut() {
    run(async () => {
      await request(apiUrl, "/logout", { method: "POST" });
      localStorage.removeItem(TOKEN_KEY);
      window.location.reload();
    });
  }

  if (mode !== "local") return <section className="panel"><h2>Settings</h2><p className="hint">Accounts are available when password sign-in is enabled.</p></section>;

  return (
    <div className="settings">
      {error && <p className="alert" role="alert">{error}</p>}
      {message && <p className="hint" role="status">{message}</p>}
      <section className="panel">
        <h2>Account</h2>
        <p>{account?.display_name} · {account?.email}</p>
        <button className="secondary" onClick={signOut}>Sign out</button>
      </section>
      <JiraSettings apiUrl={apiUrl} />
      <section className="panel">
        <h2>MCP tokens</h2>
        <p className="hint">A token lets an MCP client read and change your projects with your permissions. Expires after 90 days.</p>
        <form onSubmit={createToken}>
          <label>Token name<input name="name" required maxLength={100} /></label>
          <button className="secondary">Create token</button>
        </form>
        {newToken && <label>Copy now; it is shown only once<input readOnly value={newToken} onFocus={(event) => event.target.select()} /></label>}
        {tokens.map((item) => (
          <div className="token-row" key={item.id}>
            <span>{item.name} · expires {new Date(item.expires_at).toLocaleDateString()}</span>
            <button className="delete-document" onClick={() => revoke(item.id)}>Revoke</button>
          </div>
        ))}
      </section>
      {account?.is_admin && (
        <section className="panel">
          <h2>Add user</h2>
          <form onSubmit={addUser}>
            <label>Name<input name="display_name" required /></label>
            <label>Email<input name="email" type="email" required autoComplete="off" /></label>
            <label>Temporary password<input name="password" type="password" required minLength={10} maxLength={128} autoComplete="new-password" /></label>
            <label>Project access<select name="project_id"><option value="">None</option>
              {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
            </select></label>
            <label>Role<select name="role"><option>viewer</option><option>member</option><option>manager</option><option>admin</option></select></label>
            <button className="secondary">Add user</button>
          </form>
        </section>
      )}
    </div>
  );
}
