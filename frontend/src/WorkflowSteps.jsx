import React, { useEffect, useState } from "react";

export default function WorkflowSteps({ api, projectId, documents, openTab }) {
  const [state, setState] = useState(null);

  useEffect(() => {
    let active = true;
    const base = `/api/v1/projects/${projectId}`;
    // A step whose status cannot be read (for example Jira without sign-in) counts as not done.
    const read = (path) => api(`${base}${path}`).catch(() => null);
    Promise.all([read("/wbs/drafts"), read("/schedules"), read("/jira"), read("/risks"), read("/risks/analysis")])
      .then(([drafts, schedules, jira, risks, analysis]) => {
        if (active) setState({
          wbs: Boolean(drafts?.length), schedule: Boolean(schedules?.length), jira: Boolean(jira?.issues?.length),
          risks: Boolean(risks?.register.length) || analysis?.analysis?.status === "done",
        });
      });
    return () => { active = false; };
  }, [projectId]);

  const steps = [
    { tab: "Documents", title: "Upload documents", hint: "Add the scope and supporting files.", done: documents.some((item) => item.status === "READY") },
    { tab: "WBS", title: "Create WBS", hint: "Generate or import, then review and save.", done: state?.wbs },
    { tab: state?.wbs ? "WBS" : "Schedule", title: "Build schedule", hint: state?.wbs ? "Use Send to Schedule on the WBS tab." : "Send a WBS, or import a Project file.", done: state?.schedule },
    { tab: "Jira", title: "Create Jira tickets", hint: "Preview and approve.", done: state?.jira },
    { tab: "Risks", title: "Track risks", hint: "Review signals or analyse with AI.", done: state?.risks },
  ];
  // Projects may start midway (for example from an imported schedule), so look past the last completed step first.
  const lastDone = steps.reduce((last, step, index) => (step.done ? index : last), -1);
  const after = steps.findIndex((step, index) => index > lastDone && !step.done);
  const next = state ? (after >= 0 ? after : steps.findIndex((step) => !step.done)) : -1;

  return (
    <section className="panel" aria-labelledby="workflow-heading">
      <div className="panel-heading">
        <h2 id="workflow-heading">Project workflow</h2>
        {next >= 0 && <button className="primary" type="button" onClick={() => openTab(steps[next].tab)}>Next: {steps[next].title}</button>}
      </div>
      <ol className="workflow-steps">
        {steps.map((step, index) => (
          <li key={step.title}>
            <button type="button" className={step.done ? "done" : index === next ? "next" : ""}
              aria-current={index === next ? "step" : undefined} onClick={() => openTab(step.tab)}>
              <span aria-hidden="true">{step.done ? "✓" : index + 1}</span>
              <strong>{step.title}</strong>
              <small>{!state ? "Checking..." : step.done ? "Done" : step.hint}</small>
            </button>
          </li>
        ))}
      </ol>
    </section>
  );
}
