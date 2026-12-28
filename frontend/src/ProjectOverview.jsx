import React, { useEffect, useState } from "react";
import ScheduleInsights, { STATUSES, scheduleCounts, taskStatus } from "./ScheduleInsights";

export default function ProjectOverview({ api, project, documents, openSchedule }) {
  const [schedule, setSchedule] = useState(null);
  const [filter, setFilter] = useState("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const versions = await api(`/api/v1/projects/${project.id}/schedules`);
        const latest = versions.length ? await api(`/api/v1/projects/${project.id}/schedules/${versions[0].id}`) : null;
        if (active) setSchedule(latest);
      } catch (err) {
        if (active) setError(err.message);
      } finally {
        if (active) setLoading(false);
      }
    }
    load();
    return () => { active = false; };
  }, [project.id]);

  const tasks = schedule?.tasks.filter((task) => !task.summary) || [];
  const { counts, total } = scheduleCounts(tasks);
  const milestones = tasks.filter((task) => task.milestone).length;
  const visible = filter === "all" ? tasks : tasks.filter((task) => taskStatus(task) === filter);
  const filterLabel = STATUSES.find((status) => status.key === filter)?.label || "All tasks";

  return (
    <div className="overview">
      <section className="overview-hero">
        <div>
          <p className="overview-kicker">PROJECT PULSE</p>
          <h2>See the whole picture.</h2>
          <p>Your project documents and latest imported schedule, together in one place.</p>
        </div>
        <button type="button" className="overview-hero-action" onClick={openSchedule}>Explore schedule <span aria-hidden="true">→</span></button>
      </section>
      {error && <p className="alert" role="alert">Could not load schedule: {error}</p>}
      <section className="overview-metrics" aria-label="Project snapshot">
        <article><span>Schedule tasks</span><strong>{loading || error ? "—" : schedule ? total : "—"}</strong><small>Excludes summary rows</small></article>
        <article><span>Completed</span><strong>{loading || error ? "—" : schedule ? counts.complete : "—"}</strong><small>Reported 100% complete</small></article>
        <article><span>Milestones</span><strong>{loading || error ? "—" : schedule ? milestones : "—"}</strong><small>From the latest import</small></article>
        <article><span>Documents</span><strong>{documents.length}</strong><small>Available in this project</small></article>
      </section>
      <div className="overview-grid">
        <section className="panel overview-panel">
          <div className="overview-card-heading"><div><p className="eyebrow">SCHEDULE HEALTH</p><h2>Task progress</h2></div><span className="overview-chip">LATEST IMPORT</span></div>
          {loading ? <p className="hint">Loading schedule...</p> : error ? <p className="hint">Schedule data is unavailable.</p> : !schedule ? (
            <div className="overview-empty"><strong>No schedule yet</strong><p>Import an MPP file to explore task progress and milestones.</p><button type="button" className="secondary" onClick={openSchedule}>Go to Schedule</button></div>
          ) : <>
            <p className="hint">Select a status to explore tasks. Summary rows are excluded.</p>
            <ScheduleInsights tasks={tasks} selected={filter} onSelect={setFilter} />
            <p className="overview-source">Source: {schedule.import_filename} · imported {new Date(schedule.created_at).toLocaleString()}</p>
          </>}
        </section>
        <section className="panel overview-panel">
          <div className="overview-card-heading"><div><p className="eyebrow">TASK EXPLORER</p><h2>{filterLabel}</h2></div><span className="overview-chip">{schedule ? visible.length : "—"} TASKS</span></div>
          {loading ? <p className="hint">Loading tasks...</p> : error ? <p className="hint">Task data is unavailable.</p> : !schedule ? <p className="hint">Tasks will appear after a schedule is imported.</p> : visible.length === 0 ? <p className="hint">No tasks in this category.</p> : (
            <div className="overview-task-list">
              {visible.slice(0, 6).map((task) => {
                const status = STATUSES.find((item) => item.key === taskStatus(task));
                return <div className="overview-task" key={task.uid}>
                  <span className="overview-task-icon" style={{ color: status.color }}>{task.milestone ? "◆" : "●"}</span>
                  <div><strong>{task.name || "(Unnamed task)"}</strong><small>{task.milestone ? "Milestone · " : ""}{task.finish ? `Finish ${task.finish.replace("T", " ")}` : "No finish date"}</small></div>
                  <span className="overview-task-status">{status.label}</span>
                </div>;
              })}
              {visible.length > 6 && <p className="hint">Showing 6 of {visible.length} tasks. Open Schedule to explore all tasks.</p>}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
