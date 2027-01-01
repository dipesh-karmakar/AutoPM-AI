import React, { useEffect, useMemo, useState } from "react";
import ScheduleInsights, { taskStatus } from "./ScheduleInsights";

const DAY = 86400000;
const ROW_HEIGHT = 38;

function dayNumber(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value || "");
  if (!match) return null;
  const [, year, month, day] = match.map(Number);
  const date = new Date(0);
  date.setUTCFullYear(year, month - 1, day);
  date.setUTCHours(0, 0, 0, 0);
  if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return null;
  return date.getTime() / DAY;
}

function dateLabel(value) {
  return value ? value.replace("T", " ") : "—";
}

function monthLabel(day) {
  return new Date(day * DAY).toLocaleDateString(undefined, { month: "short", year: "numeric", timeZone: "UTC" });
}

function dayLabel(day) {
  return new Date(day * DAY).toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });
}

function scheduleLayout(tasks, scale, filter, query) {
  const byId = new Map(tasks.map((task) => [task.uid, task]));
  const search = query.trim().toLocaleLowerCase();
  const visible = tasks.filter((task) => {
    if (filter !== "all" && (task.summary || taskStatus(task) !== filter)) return false;
    return !search || [task.name, task.task_id, task.assignees].some((value) => String(value ?? "").toLocaleLowerCase().includes(search));
  });
  const rows = visible.map((task, index) => {
    let depth = 0;
    let parent = task.parent_uid;
    const visited = new Set([task.uid]);
    while (parent != null && byId.has(parent) && !visited.has(parent)) {
      visited.add(parent);
      depth += 1;
      parent = byId.get(parent).parent_uid;
    }
    const start = dayNumber(task.start);
    const finish = dayNumber(task.finish);
    const end = task.milestone && finish == null ? start : finish;
    return { task, index, depth, start, end, scheduled: start != null && end != null && end >= start };
  });
  const scheduled = rows.filter((row) => row.scheduled);
  if (!scheduled.length) return { rows, scheduled, months: [], weeks: [], links: [] };
  const first = scheduled.reduce((earliest, row) => Math.min(earliest, row.start), Infinity) - 2;
  const last = scheduled.reduce((latest, row) => Math.max(latest, row.end + 4), first + 30);
  const width = (last - first + 1) * scale;
  const positions = new Map(scheduled.map((row) => {
    const start = (row.start - first) * scale;
    const finish = (row.end - first + 1) * scale;
    const marker = start + scale / 2;
    return [row.task.uid, { start: row.task.milestone ? marker : start, finish: row.task.milestone ? marker : finish, y: row.index * ROW_HEIGHT + ROW_HEIGHT / 2 }];
  }));
  const links = [];
  for (const row of scheduled) {
    const target = positions.get(row.task.uid);
    for (const predecessor of row.task.predecessors) {
      const source = positions.get(predecessor.uid);
      if (!source || predecessor.external || !["FS", "SS", "FF", "SF"].includes(predecessor.type)) continue;
      const from = predecessor.type[0] === "S" ? source.start : source.finish;
      const to = predecessor.type[1] === "F" ? target.finish : target.start;
      const middle = Math.max(from + 10, to - 10);
      links.push({ key: `${row.task.uid}-${predecessor.uid}-${links.length}`, path: `M ${from} ${source.y} H ${middle} V ${target.y} H ${to}` });
    }
  }
  const months = [];
  let date = new Date(first * DAY);
  let cursor = first;
  while (cursor <= last) {
    const next = new Date(0);
    next.setUTCFullYear(date.getUTCFullYear(), date.getUTCMonth() + 1, 1);
    next.setUTCHours(0, 0, 0, 0);
    const end = Math.min(last + 1, next.getTime() / DAY);
    months.push({ start: cursor, end, label: monthLabel(cursor) });
    cursor = end;
    date = next;
  }
  const weeks = [];
  for (let day = first; day <= last; day += 7) weeks.push(day);
  return { rows, scheduled, first, last, width, months, weeks, links };
}

function GanttChart({ schedule, scale, filter, query }) {
  const layout = useMemo(() => scheduleLayout(schedule.tasks, scale, filter, query), [schedule.tasks, scale, filter, query]);
  const taskIds = new Set(schedule.tasks.map((task) => task.uid));
  const missingDates = layout.rows.length - layout.scheduled.length;
  function dependencyText(task) {
    return task.predecessors.map((item) => {
      const reference = item.task_id != null ? item.task_id : `UID ${item.uid}`;
      const outside = item.external || !taskIds.has(item.uid) ? " (external/unavailable)" : "";
      return `${reference} ${item.type}${item.lag ? ` ${item.lag}` : ""}${outside}`;
    }).join(", ");
  }

  return (
    <>
      <p className="hint" aria-live="polite">Showing {layout.rows.length} of {schedule.tasks.length} schedule rows.{(filter !== "all" || query.trim()) && " Dependency arrows only connect visible tasks."}</p>
      {layout.rows.length === 0 ? <p className="empty">No schedule rows match these filters.</p> : <>
      {missingDates > 0 && <p className="hint">{missingDates} task(s) have missing or invalid dates and are shown without a timeline bar.</p>}
      {!layout.scheduled.length && <p className="hint">No tasks have valid dates for the timeline. Imported values are still shown in the table.</p>}
      <div className="gantt-scroll" role="region" aria-label="Gantt chart" tabIndex={0}>
        <div className="gantt-panes">
          <div className="gantt-grid-clip" role="region" aria-label="Task table, scroll horizontally" tabIndex={0}>
            <table className="gantt-grid">
              <thead><tr>
                <th scope="col">ID</th><th scope="col">Task name</th><th scope="col">Start</th><th scope="col">Finish</th>
                <th scope="col">Duration</th><th scope="col">Dependencies</th><th scope="col">Assignee / owner</th>
                <th scope="col">% complete</th><th scope="col">Milestone</th><th scope="col">Total slack</th>
                <th scope="col">Cost {schedule.currency ? `(${schedule.currency})` : ""}</th><th scope="col">Priority</th>
              </tr></thead>
              <tbody>
                {layout.rows.map(({ task, depth }) => {
                  const dependencies = dependencyText(task);
                  return <tr key={task.uid} className={task.summary ? "gantt-summary-row" : ""}>
                    <th scope="row">{task.task_id ?? `UID ${task.uid}`}</th>
                    <td title={task.name || "Unnamed task"}><span style={{ paddingLeft: `${Math.min(depth, 8) * 14}px` }}>{task.name || "(Unnamed task)"}</span></td>
                    <td title={dateLabel(task.start)}>{dateLabel(task.start)}</td>
                    <td title={dateLabel(task.finish)}>{dateLabel(task.finish)}</td>
                    <td title={task.duration || ""}>{task.duration ?? "—"}</td>
                    <td title={dependencies}>{dependencies || "—"}</td>
                    <td title={task.assignees || ""}>{task.assignees || "—"}</td>
                    <td>{task.percent_complete == null ? "—" : `${task.percent_complete}%`}</td>
                    <td>{task.milestone ? "Yes" : "No"}</td>
                    <td title={task.total_slack || ""}>{task.total_slack ?? "—"}</td>
                    <td>{task.cost == null ? "—" : String(task.cost)}</td>
                    <td>{task.priority ?? "—"}</td>
                  </tr>;
                })}
              </tbody>
            </table>
          </div>
          <div className="gantt-timeline-clip" role="region" aria-label="Timeline, scroll horizontally" tabIndex={0}>
            {layout.scheduled.length > 0 ? <div className="gantt-timeline" style={{ width: `${layout.width}px` }}>
              <div className="gantt-timeline-header">
                <div className="gantt-months">
                  {layout.months.map((month) => <div key={month.start} style={{ width: `${(month.end - month.start) * scale}px` }}>{month.label}</div>)}
                </div>
                <div className="gantt-weeks">
                  {layout.weeks.map((day) => <div key={day} style={{ width: `${Math.min(7, layout.last - day + 1) * scale}px` }}>{dayLabel(day)}</div>)}
                </div>
              </div>
              <div className="gantt-timeline-body" style={{ height: `${layout.rows.length * ROW_HEIGHT}px`, backgroundSize: `${7 * scale}px 100%` }}>
                {layout.rows.map((row) => <div className={`gantt-timeline-row${row.task.summary ? " gantt-summary-row" : ""}`} key={row.task.uid}
                  style={{ top: `${row.index * ROW_HEIGHT}px` }} />)}
                <svg className="gantt-links" width={layout.width} height={layout.rows.length * ROW_HEIGHT} aria-hidden="true">
                  <defs><marker id="gantt-arrowhead" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" /></marker></defs>
                  {layout.links.map((link) => <path key={link.key} d={link.path} markerEnd="url(#gantt-arrowhead)" />)}
                </svg>
                {layout.scheduled.map(({ task, index, start, end }) => {
                  const left = (start - layout.first) * scale;
                  const width = (end - start + 1) * scale;
                  const progress = Math.max(0, Math.min(100, task.percent_complete ?? 0));
                  return task.milestone ? (
                    <div className="gantt-milestone" key={task.uid} title={`${task.name || "Unnamed task"} · milestone · ${dateLabel(task.start)}`}
                      style={{ left: `${left + scale / 2}px`, top: `${index * ROW_HEIGHT + ROW_HEIGHT / 2}px` }} />
                  ) : (
                    <div className={`gantt-bar${task.summary ? " gantt-summary-bar" : ""}`} key={task.uid}
                      title={`${task.name || "Unnamed task"} · ${dateLabel(task.start)} – ${dateLabel(task.finish)}`}
                      style={{ left: `${left}px`, top: `${index * ROW_HEIGHT + 10}px`, width: `${Math.max(width, 2)}px` }}>
                      <span style={{ width: `${progress}%` }} />
                    </div>
                  );
                })}
              </div>
            </div> : <div className="gantt-no-timeline">No scheduled tasks</div>}
          </div>
        </div>
      </div>
      <p className="hint">Bars show calendar days, not working calendars. Progress fill is approximate; dependency arrows show relationship type, not calculated scheduling or lag.</p>
      </>}
    </>
  );
}

export default function GanttTab({ api, projectId, canEdit }) {
  const [versions, setVersions] = useState([]);
  const [schedule, setSchedule] = useState(null);
  const [file, setFile] = useState(null);
  const [scale, setScale] = useState(12);
  const [filter, setFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState("");
  const base = `/api/v1/projects/${projectId}/schedules`;

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const result = await api(base);
        const latest = result.length ? await api(`${base}/${result[0].id}`) : null;
        if (active) { setVersions(result); setSchedule(latest); }
      } catch (err) {
        if (active) setError(err.message);
      } finally {
        if (active) setLoading(false);
      }
    }
    load();
    return () => { active = false; };
  }, [projectId]);

  async function selectVersion(id) {
    if (id === schedule?.id) return;
    setLoading(true);
    setError("");
    try { setSchedule(await api(`${base}/${id}`)); }
    catch (err) { setError(err.message); }
    finally { setLoading(false); }
  }

  async function importFile(event) {
    event.preventDefault();
    if (!file) return;
    const form = event.currentTarget;
    const body = new FormData();
    body.append("file", file);
    setImporting(true);
    setError("");
    try {
      const result = await api(`${base}/import`, { method: "POST", body });
      setVersions((current) => [result, ...current]);
      setSchedule(result);
      setFile(null);
      form.reset();
    } catch (err) { setError(err.message); }
    finally { setImporting(false); }
  }

  return (
    <section className="panel gantt-panel">
      <div className="panel-heading">
        <div><p className="eyebrow">PROJECT SCHEDULE</p><h2>Gantt chart</h2></div>
        <span className="status">READ ONLY</span>
      </div>
      <p className="hint">Import a Microsoft Project .mpp or Project XML file as a separate schedule version. The original file is not stored; imported dates, durations, dependencies, progress and costs are not recalculated.</p>
      {canEdit && <form className="gantt-import" onSubmit={importFile}>
        <label>Microsoft Project file<input type="file" accept=".mpp,.xml" disabled={loading || importing}
          onChange={(event) => setFile(event.target.files[0] || null)} required /></label>
        <button className="secondary" type="submit" disabled={!file || loading || importing}>{importing ? "Importing..." : "Import schedule"}</button>
      </form>}
      {!canEdit && <p className="hint">Your project role allows viewing schedules but not importing them.</p>}
      {error && <p className="alert" role="alert">{error}</p>}
      {loading && <p className="hint">Loading schedules...</p>}
      {!loading && !schedule && <p className="empty">No schedule imported yet.</p>}
      {schedule && <>
        <div className="gantt-controls">
          <label>Schedule version<select value={schedule.id} disabled={loading || importing} onChange={(event) => selectVersion(event.target.value)}>
            {versions.map((version, index) => <option key={version.id} value={version.id}>Version {versions.length - index} · {version.import_filename} · {new Date(version.created_at).toLocaleString()}</option>)}
          </select></label>
          <label>Timeline scale<select value={scale} onChange={(event) => setScale(Number(event.target.value))}>
            <option value={6}>Compact</option><option value={12}>Standard</option><option value={24}>Detailed</option>
          </select></label>
        </div>
        <p className="hint">{schedule.task_count} tasks · Scroll the table and timeline horizontally to explore. Source values may be missing, and external dependencies may not have arrows.</p>
          <div className="schedule-insights">
            <div>
              <p className="eyebrow">EXPLORE THE SCHEDULE</p>
              <h3>Progress breakdown</h3>
              <p className="hint">Select a status to filter the chart. Summary rows are excluded from the breakdown.</p>
              <label>Search tasks<input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Task, ID or assignee" /></label>
            </div>
            <ScheduleInsights tasks={schedule.tasks} selected={filter} onSelect={setFilter} />
          </div>
          <GanttChart schedule={schedule} scale={scale} filter={filter} query={query} />
      </>}
    </section>
  );
}
