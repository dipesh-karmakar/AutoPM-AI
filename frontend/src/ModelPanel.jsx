import React, { useState } from "react";
import LockedSetting from "./LockedSetting";
import { authHeaders } from "./auth";

export default function ModelPanel({ apiUrl, projectId, canImport, models, providers, model, setModel, modelsLoading, modelError, setModelError, loadModels, disabled, compact }) {
  const [modelFile, setModelFile] = useState(null);
  const [templateModel, setTemplateModel] = useState("");
  const [importing, setImporting] = useState(false);
  const [importMessage, setImportMessage] = useState("");
  const [providerId, setProviderId] = useState("");
  const [providerModel, setProviderModel] = useState("");
  const [providerKey, setProviderKey] = useState("");
  const [savingProvider, setSavingProvider] = useState(false);
  const [providerMessage, setProviderMessage] = useState("");
  const localModels = models.filter((item) => !item.online);
  const onlineModels = models.filter((item) => item.online);
  const selectedProvider = providers.find((item) => item.id === providerId);

  function chooseProvider(id) {
    setProviderId(id);
    setProviderModel(providers.find((item) => item.id === id)?.model || "");
    setProviderKey("");
    setProviderMessage("");
  }

  async function saveProvider(event) {
    event.preventDefault();
    setModelError("");
    setProviderMessage("");
    setSavingProvider(true);
    try {
      const response = await fetch(`${apiUrl}/api/v1/projects/${projectId}/models/providers/${providerId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ model: providerModel.trim(), api_key: providerKey || null }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Invalid provider settings.");
      setProviderKey("");
      await loadModels(`online/${providerId}/${providerModel.trim()}`);
      setProviderId("");
      setProviderMessage("Provider settings saved and locked.");
    } catch (err) {
      setModelError(err.message);
    } finally {
      setSavingProvider(false);
    }
  }

  async function removeProvider(providerId) {
    if (!window.confirm("Remove this project's API key and model settings? A server-wide provider may still be available.")) return;
    setModelError("");
    setProviderMessage("");
    setSavingProvider(true);
    try {
      const response = await fetch(`${apiUrl}/api/v1/projects/${projectId}/models/providers/${providerId}`, {
        method: "DELETE", headers: authHeaders(),
      });
      if (!response.ok) {
        const data = await response.json();
        throw new Error(typeof data.detail === "string" ? data.detail : "Could not remove provider settings.");
      }
      setProviderKey("");
      setProviderId("");
      await loadModels();
      setProviderMessage("Project provider settings removed.");
    } catch (err) {
      setModelError(err.message);
    } finally {
      setSavingProvider(false);
    }
  }

  async function importModel(event) {
    event.preventDefault();
    setModelError("");
    setImportMessage("");
    if (!modelFile || !modelFile.name.toLowerCase().endsWith(".gguf")) {
      setModelError("Choose a GGUF model file to import.");
      return;
    }
    if (modelFile.size > 12 * 1024 * 1024 * 1024) {
      setModelError("Model files must be 12 GiB or smaller.");
      return;
    }
    if (!templateModel) {
      setModelError("Choose a chat template from the same model family.");
      return;
    }
    setImporting(true);
    const formData = new FormData();
    formData.append("file", modelFile);
    formData.append("template_model", templateModel);
    try {
      const response = await fetch(`${apiUrl}/api/v1/projects/${projectId}/models/import`, {
        method: "POST",
        headers: authHeaders(),
        body: formData,
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Model import failed");
      setModelFile(null);
      setTemplateModel("");
      event.target.reset();
      await loadModels(data.name);
      setImportMessage(`Imported ${data.name}.`);
    } catch (err) {
      setModelError(err.message);
    } finally {
      setImporting(false);
    }
  }

  const modelSelect = (
    <select value={model} aria-label="AI model" onChange={(event) => setModel(event.target.value)} disabled={modelsLoading || !models.length || disabled || importing}>
      {!model && <option value="">{modelsLoading ? "Loading models..." : "Select a model"}</option>}
      {localModels.length > 0 && <optgroup label="Local models">
        {localModels.map((item) => <option value={item.name} key={item.name}>{item.name} · {(item.size / 1000000000).toFixed(1)} GB</option>)}
      </optgroup>}
      {onlineModels.length > 0 && <optgroup label="Online providers">
        {onlineModels.map((item) => <option value={item.name} key={item.name}>{item.label}</option>)}
      </optgroup>}
    </select>
  );

  if (compact) {
    return <>
      {modelSelect}
      {modelError && <span className="alert" role="alert">{modelError}</span>}
    </>;
  }

  return (
    <section className="panel model-panel">
      <div className="panel-heading">
        <h2>AI model</h2>
        <span className="status">{models.length ? `${models.length} MODELS` : "LOCAL AI"}</span>
      </div>
      <div className="model-settings">
        <label>
          AI model
          {modelSelect}
        </label>
        <button className="secondary" type="button" onClick={() => loadModels()} disabled={modelsLoading || disabled || importing}>Refresh models</button>
      </div>
      {model.startsWith("online/") && <p className="hint">Online requests send project content to the selected provider and may incur charges.</p>}
      <details className="model-import">
        <summary>Online provider setup</summary>
        <p className="hint">Project keys are stored unencrypted in the database, shared with project members, and intended for development only. Use a trusted local connection. Provider charges and data policies apply; document search still uses local Ollama embeddings.</p>
        {providers.map((provider) => provider.configured ? (
          <LockedSetting key={provider.id} title={provider.label} badge={provider.source === "project" ? "Project key" : "Server-wide"}
            details={[["Model", provider.model || "-"], ["API key", "••••••••"]]}>
            {canImport && provider.editable && providerId !== provider.id && <>
              <button className="secondary" type="button" disabled={disabled || savingProvider} onClick={() => chooseProvider(provider.id)}>Edit</button>
              {provider.source === "project" && <button className="delete-document" type="button" disabled={disabled || savingProvider}
                onClick={() => removeProvider(provider.id)}>Remove key</button>}
            </>}
          </LockedSetting>
        ) : (
          <div className="locked-setting empty" key={provider.id}>
            <div className="locked-heading">
              <strong>{provider.label}</strong>
              {canImport && provider.editable
                ? <button className="secondary" type="button" disabled={disabled || savingProvider} onClick={() => chooseProvider(provider.id)}>Set up</button>
                : <span className="hint">Not configured</span>}
            </div>
          </div>
        ))}
        {selectedProvider?.id === "openrouter" && <p className="hint">OpenRouter sends content to an upstream model provider. Choose a model that supports JSON output in the <a href="https://openrouter.ai/models" target="_blank" rel="noreferrer">model catalog</a> and enter its full ID, for example <code>google/gemini-3.5-flash-lite</code>.</p>}
        {selectedProvider?.id === "mistral" && <p className="hint">Create an API key in <a href="https://console.mistral.ai/api-keys" target="_blank" rel="noreferrer">Mistral AI</a> and choose a chat model that supports JSON output. Model access and pricing depend on your account.</p>}
        {canImport && providers.some((provider) => provider.editable) ? (selectedProvider &&
          <form onSubmit={saveProvider}>
            <div className="import-fields">
              <label>Model ID for {selectedProvider.label}
                <input value={providerModel} onChange={(event) => setProviderModel(event.target.value)} disabled={disabled || savingProvider} maxLength={180} required />
              </label>
              <label>API key
                <input type="password" autoComplete="off" value={providerKey} onChange={(event) => setProviderKey(event.target.value)} disabled={disabled || savingProvider} required={selectedProvider.source !== "project"} />
              </label>
            </div>
            {selectedProvider.source === "project" && <p className="hint">Leave the API key blank to keep the existing key.</p>}
            <button type="submit" className="secondary" disabled={disabled || savingProvider}>{savingProvider ? "Saving..." : "Save provider"}</button>
            <button type="button" className="secondary" onClick={() => chooseProvider("")} disabled={savingProvider}>Cancel</button>
          </form>
        ) : <p className="hint">{canImport ? "In-app key storage is available only in development mode." : "Only project admins can change provider settings."}</p>}
        {providerMessage && <p className="hint" role="status">{providerMessage}</p>}
      </details>
      {modelError && <p className="alert" role="alert">{modelError}</p>}
      {importMessage && <p className="hint" role="status">{importMessage}</p>}
      {canImport && (
        <details className="model-import">
          <summary>Import a local GGUF model</summary>
          <p className="hint">Choose a compatible single-file GGUF model, up to 12 GiB, and an installed chat template from the same model family. The file is copied into local Ollama storage; large imports can take several minutes.</p>
          <form onSubmit={importModel}>
            <div className="import-fields">
              <label>Model file<input type="file" accept=".gguf" disabled={disabled || importing} onChange={(event) => setModelFile(event.target.files[0] || null)} /></label>
              <label>Chat template (same model family)
                <select value={templateModel} onChange={(event) => setTemplateModel(event.target.value)} disabled={disabled || importing} required>
                  <option value="">Select a template model</option>
                  {localModels.map((item) => <option value={item.name} key={item.name}>{item.name}</option>)}
                </select>
              </label>
            </div>
            <button className="secondary" type="submit" disabled={disabled || importing}>{importing ? "Importing..." : "Import model"}</button>
          </form>
        </details>
      )}
    </section>
  );
}
