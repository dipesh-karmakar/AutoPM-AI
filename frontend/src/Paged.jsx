import React, { useState } from "react";

const SIZE = 6;

export default function Paged({ rows, label, children }) {
  const [chosen, setPage] = useState(1);
  const last = Math.max(1, Math.ceil(rows.length / SIZE));
  const page = Math.min(chosen, last);
  const numbers = [...Array(last)].map((_, index) => index + 1)
    .filter((number) => number === 1 || number === last || Math.abs(number - page) <= 2);

  return <>
    {children(rows.slice((page - 1) * SIZE, page * SIZE), (page - 1) * SIZE)}
    {last > 1 && <nav className="pager" aria-label={`${label} pages`}>
      <button type="button" disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</button>
      {numbers.map((number, index) => <React.Fragment key={number}>
        {number - numbers[index - 1] > 1 && <span aria-hidden="true">…</span>}
        <button type="button" className={number === page ? "current" : ""} aria-current={number === page ? "page" : undefined}
          onClick={() => setPage(number)}>{number}</button>
      </React.Fragment>)}
      <button type="button" disabled={page === last} onClick={() => setPage(page + 1)}>Next</button>
    </nav>}
  </>;
}
