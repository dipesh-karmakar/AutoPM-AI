import React from "react";

export const STATUSES = [
  { key: "complete", label: "Complete", color: "#18a887" },
  { key: "progress", label: "In progress", color: "#477be5" },
  { key: "not-started", label: "Not started", color: "#e5a645" },
  { key: "unknown", label: "Not reported", color: "#a7b5c7" },
];

export function taskStatus(task) {
  const value = task.percent_complete;
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0 || value > 100) return "unknown";
  if (value === 100) return "complete";
  return value === 0 ? "not-started" : "progress";
}

export function scheduleCounts(tasks) {
  const counts = Object.fromEntries(STATUSES.map(({ key }) => [key, 0]));
  const leaves = tasks.filter((task) => !task.summary);
  for (const task of leaves) counts[taskStatus(task)] += 1;
  return { counts, total: leaves.length };
}

export default function ScheduleInsights({ tasks, selected, onSelect }) {
  const { counts, total } = scheduleCounts(tasks);
  let offset = 0;
  const stops = STATUSES.map(({ key, color }) => {
    const start = offset;
    offset += total ? counts[key] / total * 100 : 0;
    return `${color} ${start}% ${offset}%`;
  });
  return (
    <div className="insights-content">
      <div className="insights-ring" aria-hidden="true" style={{ background: total ? `conic-gradient(${stops.join(", ")})` : "#e8eef5" }}>
        <div><strong>{total}</strong><span>tasks</span></div>
      </div>
      <div className="insights-legend" aria-label="Filter by completion status">
        <button type="button" className={`insights-filter all${selected === "all" ? " selected" : ""}`}
          aria-pressed={selected === "all"} onClick={() => onSelect("all")}>
          <span>All tasks</span><strong>{total}</strong>
        </button>
        {STATUSES.map(({ key, label, color }) => (
          <button type="button" key={key} className={`insights-filter${selected === key ? " selected" : ""}`}
            aria-pressed={selected === key} onClick={() => onSelect(key)}>
            <span><i style={{ background: color }} />{label}</span>
            <span className="insights-track" aria-hidden="true"><i style={{ width: `${total ? counts[key] / total * 100 : 0}%`, background: color }} /></span>
            <strong>{counts[key]}</strong>
          </button>
        ))}
      </div>
    </div>
  );
}
