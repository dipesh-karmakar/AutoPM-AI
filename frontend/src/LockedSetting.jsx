import React from "react";

// A saved setting stays locked until the user chooses Edit.
export default function LockedSetting({ title, badge = "Saved", details, children }) {
  return (
    <div className="locked-setting">
      <div className="locked-heading">
        <strong>{title}</strong>
        <span className="locked-badge">{badge}</span>
      </div>
      <dl>
        {details.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl>
      {children && <div className="agent-buttons">{children}</div>}
    </div>
  );
}
