import { useRef, useState } from "react";

export default function useAiOperation(api, projectId) {
  const [operationId, setOperationId] = useState(null);
  const [stopping, setStopping] = useState(false);
  const active = useRef(null);
  const base = `/api/v1/projects/${projectId}/ai/operations`;

  async function run(path, body) {
    const operation = await api(base, { method: "POST", body: JSON.stringify({ model: body.model }) });
    active.current = operation.id;
    setOperationId(operation.id);
    try {
      return await api(path, {
        method: "POST",
        body: JSON.stringify({ ...body, operation_id: operation.id }),
      });
    } finally {
      if (active.current === operation.id) {
        active.current = null;
        setOperationId(null);
        setStopping(false);
      }
    }
  }

  async function stop() {
    const id = active.current;
    if (!id) return null;
    setStopping(true);
    try {
      await api(`${base}/${id}/stop`, { method: "POST" });
      return null;
    } catch (error) {
      if (active.current === id) {
        setStopping(false);
        return error.message;
      }
      return null;
    }
  }

  return { run, stop, stopping, canStop: Boolean(operationId) && !stopping };
}
