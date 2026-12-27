import React, { useState } from "react";

export default function ModelPanel({ apiUrl, projectId, canImport, models, model, setModel, modelsLoading, modelError, setModelError, loadModels, disabled }) {
  const [modelFile, setModelFile] = useState(null);
  const [templateModel, setTemplateModel] = useState("");
  const [importing, setImporting] = useState(false);
  const [importMessage, setImportMessage] = useState("");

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
        headers: { "X-Dev-User": "demo-project-manager" },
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

  return (
    <section className="panel model-panel">
      <div className="panel-heading">
        <h2>AI model</h2>
        <span className="status">{models.length ? `${models.length} MODELS` : "LOCAL AI"}</span>
      </div>
      <div className="model-settings">
        <label>
          AI model
          <select value={model} onChange={(event) => setModel(event.target.value)} disabled={modelsLoading || !models.length || disabled || importing}>
            {!models.length && <option value="">{modelsLoading ? "Loading models..." : "No local models available"}</option>}
            {models.map((item) => <option value={item.name} key={item.name}>{item.name} · {(item.size / 1000000000).toFixed(1)} GB</option>)}
          </select>
        </label>
        <button className="secondary" type="button" onClick={() => loadModels()} disabled={modelsLoading || disabled || importing}>Refresh models</button>
      </div>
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
                  {models.map((item) => <option value={item.name} key={item.name}>{item.name}</option>)}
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
