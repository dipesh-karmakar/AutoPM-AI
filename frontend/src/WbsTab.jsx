/*
# @file      WbsTab.jsx
# @brief     Generates and edits project WBS draft versions.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3
*/

import React, { useEffect, useState } from "react";
import useAiOperation from "./useAiOperation";

function editableDraft(draft) {
  return {
    ...draft,
    items: draft.items.map((item) => ({ ...item, dependenciesText: item.dependencies.join("\n") })),
  };
}

function newItem(parentId, type) {
  return {
    id: crypto.randomUUID(), parent_id: parentId, title: `New ${type}`,
    description: "", owner: "", effort_days: null, dependencies: [], dependenciesText: "",
    source_ids: [], source_ref: null, user_edited: true,
  };
}

function WbsItemEditor({ item, number, depth, type, sources, parentOptions, imported, canEdit, busy, onChange, onAddChild, onRemove }) {
  const [open, setOpen] = useState(false);
  const childType = { Project: "Epic", Epic: "Story", Story: "Task" }[type];
  return (
    <>
      <tr className={item.parent_id ? "" : "wbs-workstream-row"}>
        <th scope="row" className="wbs-code">{number}</th>
        <td>
          <div className="wbs-title-cell" style={{ paddingLeft: `${Math.min(depth, 6) * 16}px` }}>
            <input aria-label={`Title for ${number}`} value={item.title} disabled={!canEdit || busy}
              onChange={(event) => onChange("title", event.target.value)} />
            <div className="wbs-cell-meta">
              <span className={`wbs-type wbs-type-${type.toLowerCase()}`}>{type}</span>
              {item.source_ref && <span className="wbs-source-ref">{item.source_ref}</span>}
              {item.jira_key && <span className="wbs-source-ref">Jira: {item.jira_key}</span>}
              {item.user_edited && <span className="wbs-edited">EDITED</span>}
            </div>
          </div>
        </td>
        <td><textarea aria-label={`Description for ${number}`} rows={2} value={item.description} disabled={!canEdit || busy}
          onChange={(event) => onChange("description", event.target.value)} /></td>
        <td><input aria-label={`Owner for ${number}`} value={item.owner} disabled={!canEdit || busy}
          onChange={(event) => onChange("owner", event.target.value)} /></td>
        <td><input aria-label={`Effort in person-days for ${number}`} type="number" min="0" step="any"
          value={item.effort_days ?? ""} disabled={!canEdit || busy}
          onChange={(event) => onChange("effort_days", event.target.value === "" ? null : Number(event.target.value))} /></td>
        <td><textarea aria-label={`Dependencies for ${number}, one per line`} rows={2} value={item.dependenciesText}
          disabled={!canEdit || busy} onChange={(event) => onChange("dependenciesText", event.target.value)} /></td>
        <td className="wbs-row-actions">
          <button type="button" className="secondary" aria-expanded={open} aria-label={`${open ? "Hide" : "Show"} details for ${number}`}
            onClick={() => setOpen(!open)}>{open ? "Close" : "Details"}</button>
          {canEdit && childType && <button type="button" className="secondary" disabled={busy} aria-label={`Add ${childType} to ${number}`}
            onClick={() => onAddChild(childType)}>+ {childType}</button>}
        </td>
      </tr>
      {open && <tr className="wbs-details-row"><td colSpan={7}><div className="wbs-editor">
        <p className="hint">Item ID: {item.id}</p>
        <label>Parent item
          <select value={item.parent_id || ""} disabled={!canEdit || busy} onChange={(event) => onChange("parent_id", event.target.value || null)}>
            <option value="">Top level</option>
            {parentOptions(item).map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
          </select>
        </label>
        {item.source_ids.length > 0 ? (
          <details className="answer-details">
            <summary>Source passages ({item.source_ids.length})</summary>
            <div className="answer-details-content">
              {item.user_edited && <p className="hint">These were the original AI sources. Verify that they still support your edits.</p>}
              {item.source_ids.map((id) => {
                const source = sources.find((entry) => entry.id === id);
                return (
                  <article className="source-card" key={id}>
                    <h4>{source?.document_name || "Source unavailable"}</h4>
                    <p className="hint">{source ? `v${source.version} · ${source.approval_status} · ${source.page_number != null ? `PDF page ${source.page_number}` : "Page unavailable"}` : id}</p>
                    <p className="source-text">{source?.available ? source.text : "The source document is no longer available or has changed."}</p>
                  </article>
                );
              })}
            </div>
          </details>
        ) : !imported && item.parent_id && <p className="hint">No source reference; verify this item against the project documents.</p>}
        {canEdit && <button className="delete-document" type="button" disabled={busy} onClick={onRemove}>Remove item</button>}
      </div></td></tr>}
    </>
  );
}

export default function WbsTab({ api, projectId, documents, canEdit, model, modelsLoading, renderModelPanel, setWorkspaceDirty, onScheduleSent }) {
  const aiOperation = useAiOperation(api, projectId);
  const [scopeId, setScopeId] = useState("");
  const [supportIds, setSupportIds] = useState([]);
  const [drafts, setDrafts] = useState([]);
  const [draft, setDraft] = useState(null);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [importing, setImporting] = useState(false);
  const [importFile, setImportFile] = useState(null);
  const [importError, setImportError] = useState("");
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const readyDocuments = documents.filter((document) => document.status === "READY");
  const documentKey = JSON.stringify(readyDocuments.map((document) => document.id).sort());
  const base = `/api/v1/projects/${projectId}/wbs/drafts`;
  const [sending, setSending] = useState(false);
  const busy = loading || generating || saving || importing || sending;
  const [startDate, setStartDate] = useState(() => new Date().toLocaleDateString("en-CA"));

  const projectFile = () => api(`${base}/${draft.id}/project-xml?start=${startDate}`);

  async function sendToSchedule() {
    const schedules = `/api/v1/projects/${projectId}/schedules`;
    setError("");
    setNotice("");
    setSending(true);
    try {
      if ((await api(schedules)).length && !window.confirm("Add this WBS as the new latest schedule version? Jira links made on the current schedule are not carried over.")) return;
      const file = await projectFile();
      const body = new FormData();
      body.append("file", new Blob([file.content], { type: "application/xml" }), file.filename);
      await api(`${schedules}/import`, { method: "POST", body });
      onScheduleSent();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setSending(false);
    }
  }

  async function saveProjectFile() {
    setError("");
    try {
      const file = await projectFile();
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([file.content], { type: "application/xml" }));
      link.download = file.filename;
      link.click();
      URL.revokeObjectURL(link.href);
      setNotice(`Saved ${file.filename}.`);
    } catch (failure) {
      setError(failure.message);
    }
  }

  function clearDirty() {
    setDirty(false);
    setWorkspaceDirty(false);
  }

  function markDirty() {
    setDirty(true);
    setWorkspaceDirty(true);
    setNotice("");
  }

  async function loadDraft(id) {
    const result = await api(`${base}/${id}`);
    setDraft(editableDraft(result));
    clearDirty();
  }

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const versions = await api(base);
        const latest = versions.length ? await api(`${base}/${versions[0].id}`) : null;
        if (active) {
          setDrafts(versions);
          setDraft(latest ? editableDraft(latest) : null);
        }
      } catch (err) {
        if (active) setError(err.message);
      } finally {
        if (active) setLoading(false);
      }
    }
    load();
    return () => { active = false; };
  }, [projectId]);

  useEffect(() => {
    const ids = new Set(readyDocuments.map((document) => document.id));
    setScopeId((current) => ids.has(current) ? current : readyDocuments.length === 1 ? readyDocuments[0].id : "");
    setSupportIds((current) => current.filter((id) => ids.has(id)));
  }, [documentKey]);

  useEffect(() => {
    if (!dirty) return undefined;
    function warn(event) {
      event.preventDefault();
      event.returnValue = "";
    }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  function chooseScope(id) {
    setScopeId(id);
    setSupportIds(readyDocuments.filter((document) => document.id !== id).map((document) => document.id));
  }

  function discardChanges() {
    return !dirty || window.confirm("Discard unsaved WBS changes?");
  }

  async function selectVersion(id) {
    if (id === draft?.id || !discardChanges()) return;
    setLoading(true);
    setError("");
    try {
      await loadDraft(id);
      setNotice("");
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  async function generate(event) {
    event.preventDefault();
    if (!discardChanges()) return;
    const online = model.startsWith("online/");
    const destination = model.startsWith("online/openrouter/") ? "OpenRouter and its upstream model provider" : "the selected online provider";
    if (online && !window.confirm(`Send the selected scope and relevant supporting document content to ${destination}? Provider charges and data policies apply.`)) return;
    setError("");
    setNotice("");
    setGenerating(true);
    try {
      const result = await aiOperation.run(base, {
        scope_document_id: scopeId, supporting_document_ids: supportIds, model, allow_external: online,
      });
      setDraft(editableDraft(result));
      setDrafts((current) => [result, ...current]);
      clearDirty();
      setNotice("A new draft version was created. Review its scope, sources, dependencies and estimates.");
    } catch (err) {
      if (err.message.startsWith("Stopped")) setNotice(err.message);
      else setError(err.message);
    } finally {
      setGenerating(false);
    }
  }

  async function save() {
    setError("");
    setNotice("");
    setSaving(true);
    try {
      const items = draft.items.map(({ dependenciesText, ...item }) => ({
        ...item, dependencies: dependenciesText.split("\n").map((value) => value.trim()).filter(Boolean),
      }));
      const result = await api(`${base}/${draft.id}`, {
        method: "PUT", body: JSON.stringify({ revision: draft.revision, items }),
      });
      setDraft(editableDraft(result));
      setDrafts((current) => current.map((version) => version.id === result.id ? result : version));
      clearDirty();
      setNotice("Draft changes saved.");
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  async function importDraft(event) {
    event.preventDefault();
    if (!importFile || !discardChanges()) return;
    const form = event.currentTarget;
    setImportError("");
    setNotice("");
    setImporting(true);
    const body = new FormData();
    body.append("file", importFile);
    try {
      const result = await api(`${base}/import`, { method: "POST", body });
      setDraft(editableDraft(result));
      setDrafts((current) => [result, ...current]);
      setImportFile(null);
      form.reset();
      clearDirty();
      setNotice("Imported as a new draft. Review the WBS and its dependencies.");
    } catch (err) {
      setImportError(err.message);
    } finally {
      setImporting(false);
    }
  }

  function changeItem(id, field, value) {
    setDraft((current) => ({
      ...current, items: current.items.map((item) => item.id === id ? { ...item, [field]: value, user_edited: true } : item),
    }));
    markDirty();
  }

  function addItem(parentId, type) {
    setDraft((current) => ({ ...current, items: [...current.items, newItem(parentId, type)] }));
    markDirty();
  }

  function removeItem(item) {
    const removed = descendants(item.id);
    const count = removed.size - 1;
    const warning = count ? `Remove this item and its ${count} descendant items?` : "Remove this item?";
    if (!window.confirm(warning)) return;
    setDraft((current) => ({
      ...current, items: current.items.filter((entry) => !removed.has(entry.id)),
    }));
    markDirty();
  }

  const childrenByParent = new Map();
  for (const item of draft?.items || []) {
    const siblings = childrenByParent.get(item.parent_id) || [];
    siblings.push(item);
    childrenByParent.set(item.parent_id, siblings);
  }
  const groups = childrenByParent.get(null) || [];
  const numbers = new Map();
  const rows = [];
  const stack = groups.map((item, index) => [item, `${index + 1}`, 0]).reverse();
  while (stack.length) {
    const [item, number, depth] = stack.pop();
    numbers.set(item.id, number);
    rows.push({ item, number, depth });
    const children = childrenByParent.get(item.id) || [];
    for (let index = children.length - 1; index >= 0; index -= 1) {
      stack.push([children[index], `${number}.${index + 1}`, depth + 1]);
    }
  }
  // Same rule as Jira ticket creation: a single root above three more levels is the project.
  const projectRoot = groups.length === 1 && rows.some((row) => row.depth >= 3) ? 1 : 0;
  const typeOf = (depth) => depth < projectRoot ? "Project" : ["Epic", "Story", "Task"][Math.min(depth - projectRoot, 2)];

  function descendants(id) {
    const found = new Set();
    const pending = [id];
    while (pending.length) {
      const current = pending.pop();
      found.add(current);
      for (const child of childrenByParent.get(current) || []) pending.push(child.id);
    }
    return found;
  }

  function parentOptions(item) {
    const excluded = descendants(item.id);
    return draft.items.filter((candidate) => !excluded.has(candidate.id)).map((candidate) => ({
      id: candidate.id, label: `${numbers.get(candidate.id)} · ${candidate.title}`,
    }));
  }

  const currentDocuments = new Map(documents.map((document) => [document.id, document]));
  const sources = draft?.sources.map((source) => ({
    ...source,
    available: source.available && currentDocuments.get(source.document_id)?.checksum === draft.documents.find((document) => document.id === source.document_id)?.checksum,
  })) || [];
  return (
    <div className="wbs-layout">
      <div className="wbs-sidebar">
        {renderModelPanel(generating)}
        <section className="panel wbs-import">
          <div className="panel-heading"><h2>Import WBS</h2></div>
          <p className="hint">Import Excel (.xlsx), Microsoft Project (.mpp), or Project XML as a new draft.</p>
          <p className="hint">Task hierarchy, notes, owners, effort and dependencies are imported where available. Dates, calendars and other schedule data are not imported. The original file is not stored.</p>
          <details className="wbs-import-help">
            <summary>Excel column guidance</summary>
            <p className="hint">Use the first visible worksheet with a header row. Include Name, Title or Task Name; use text WBS codes (1, 1.1, 1.1.1) or an Outline Level column for hierarchy. Optional: ID, Description, Owner, Effort (person-days), and Dependencies. Replace formulas in these columns with values.</p>
          </details>
          <form onSubmit={importDraft}>
            <label>WBS file<input type="file" accept=".xlsx,.mpp,.xml" disabled={busy || !canEdit}
              onChange={(event) => setImportFile(event.target.files[0] || null)} required /></label>
            <button className="secondary" type="submit" disabled={busy || !canEdit || !importFile}>{importing ? "Importing..." : "Import as new draft"}</button>
          </form>
          {importError && <p className="alert" role="alert">{importError}</p>}
        </section>
      </div>
      <div className="wbs-content">
      <section className="panel wbs-generator">
        <div className="panel-heading">
          <div><p className="eyebrow">PROJECT PLANNING</p><h2>Generate a draft WBS</h2></div>
          <span className="status">HUMAN REVIEW REQUIRED</span>
        </div>
        <p className="hint">Choose a scope document and supporting references. All extracted scope text is processed in batches; supporting documents are searched for relevant passages.</p>
        <form onSubmit={generate}>
          <label>Primary scope document
            <select value={scopeId} onChange={(event) => chooseScope(event.target.value)} disabled={busy || !canEdit} required>
              <option value="">Select a scope document</option>
              {readyDocuments.map((document) => <option key={document.id} value={document.id}>{document.original_name} · {document.approval_status}</option>)}
            </select>
          </label>
          {scopeId && readyDocuments.some((document) => document.id !== scopeId) && (
            <fieldset className="wbs-support">
              <legend>Supporting documents</legend>
              {readyDocuments.filter((document) => document.id !== scopeId).map((document) => (
                <label key={document.id} className="wbs-check">
                  <input type="checkbox" checked={supportIds.includes(document.id)} disabled={busy || !canEdit}
                    onChange={(event) => setSupportIds((current) => event.target.checked ? [...current, document.id] : current.filter((id) => id !== document.id))} />
                  <span>{document.original_name} · {document.approval_status}</span>
                </label>
              ))}
            </fieldset>
          )}
          {!canEdit && <p className="hint">Your project role allows viewing drafts but not generating or editing them.</p>}
          <div className="wbs-generate-actions">
            <button className="primary wbs-generate-button" type="submit"
              disabled={!canEdit || busy || modelsLoading || !model || !scopeId}>
              {generating ? "Generating draft..." : "Generate new draft"}
            </button>
            {generating && <button className="secondary" type="button" disabled={!aiOperation.canStop}
              onClick={async () => { const message = await aiOperation.stop(); if (message) setError(message); }}>
              {aiOperation.stopping ? "Stopping..." : "Stop"}
            </button>}
          </div>
        </form>
        {generating && <p className="hint" role="status">{aiOperation.stopping
          ? "Stopping the request..."
          : "Processing the scope in batches. This can take several minutes; you can switch project tabs while it runs."}</p>}
        <p className="hint">Each generation creates a separate version. Larger documents take longer to process.</p>
      </section>

      <section className="panel wbs-drafts">
        <div className="panel-heading">
          <div><p className="eyebrow">VERSIONED WORKSPACE</p><h2>WBS drafts</h2></div>
          {draft && <span className="status">DRAFT</span>}
        </div>
        {error && <p className="alert" role="alert">{error}</p>}
        {notice && <p className="hint" role="status">{notice}</p>}
        {loading && <p className="hint">Loading drafts...</p>}
        {!loading && drafts.length === 0 && <p className="empty">No draft versions yet. Generate or import a WBS to get started.</p>}
        {draft && (
          <>
            <div className="wbs-version-row">
              <label>Draft version
                <select value={draft.id} disabled={busy} onChange={(event) => selectVersion(event.target.value)}>
                  {drafts.map((version, index) => (
                    <option key={version.id} value={version.id}>Draft {drafts.length - index} · {new Date(version.created_at).toLocaleString()} · {version.model || "Imported"} · {version.scope_name}</option>
                  ))}
                </select>
              </label>
              {canEdit && <button className="primary" type="button" disabled={!dirty || busy || draft.items.length === 0} onClick={save}>{saving ? "Saving..." : "Save changes"}</button>}
              <label>Schedule start<input type="date" value={startDate} onChange={(event) => setStartDate(event.target.value)} /></label>
              {canEdit && <button className="primary" type="button" disabled={dirty || busy || !startDate || draft.items.length === 0} onClick={sendToSchedule}>{sending ? "Sending..." : "Send to Schedule"}</button>}
              <button className="secondary" type="button" disabled={dirty || busy || !startDate || draft.items.length === 0} onClick={saveProjectFile}>Save MS Project file</button>
            </div>
            {dirty && <p className="hint" role="status">Unsaved changes</p>}
            {draft.import_filename ? (
              <p className="hint">Imported from {draft.import_filename}. Displayed WBS numbers are regenerated; original task IDs and WBS codes appear beside each item. Dependencies are descriptive text, not schedule links. Dates, calendars and other schedule data are not imported; review the draft against the original file.</p>
            ) : (
              <p className="hint">Generated with {draft.model}. The AI may omit work. *Estimates and dependencies are unverified, not an approved schedule. Citations are model-selected and may be incorrect. Dependencies only suggest earlier items within each batch and may omit relationships; review every source and work package.</p>
            )}
            <div className="wbs-source-list">
              {draft.documents.map((document) => (
                <span key={document.id}>{document.role === "scope" ? "Scope" : "Supporting"}: {document.name} · {document.approval_status}
                  {(!document.available || currentDocuments.get(document.id)?.checksum !== document.checksum) && " · unavailable or changed"}
                  {document.role === "supporting" && !draft.sources.some((source) => source.document_id === document.id) && " · no cited passages"}
                </span>
              ))}
            </div>
            <p className="hint">Scroll sideways to see all columns. Edit cells directly; enter dependencies one per line. Use Details to change a parent or review sources.</p>
            <div className="wbs-table-wrap" role="region" aria-label="WBS spreadsheet" tabIndex={0}>
              <table className="wbs-table">
                <thead><tr>
                  <th scope="col">WBS</th><th scope="col">Work item</th><th scope="col">Description</th>
                  <th scope="col">Owner</th><th scope="col">Effort<br />(person-days)*</th>
                  <th scope="col">Dependencies</th><th scope="col">Actions</th>
                </tr></thead>
                <tbody>
                  {rows.map(({ item, number, depth }) => (
                    <WbsItemEditor key={item.id} item={item} number={number} depth={depth} type={typeOf(depth)} sources={sources}
                      parentOptions={parentOptions} imported={Boolean(draft.import_filename)} canEdit={canEdit} busy={busy}
                      onChange={(field, value) => changeItem(item.id, field, value)}
                      onAddChild={(type) => addItem(item.id, type)} onRemove={() => removeItem(item)} />
                  ))}
                </tbody>
              </table>
            </div>
            {canEdit && <button className="secondary wbs-add" type="button" disabled={busy} onClick={() => addItem(null, "Epic")}>Add Epic</button>}
          </>
        )}
      </section>
      </div>
    </div>
  );
}
