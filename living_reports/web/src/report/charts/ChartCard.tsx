import { useState, type ReactNode } from "react";

type Props = {
  title: string; tools?: ReactNode; table: ReactNode; children: ReactNode; footer?: ReactNode;
  /** While a citation is selected: "hit" when the chart holds its rows, else "miss" (faded). */
  focus?: "hit" | "miss";
  /** Where the data comes from: one line under the chart. */
  source?: ReactNode;
};

/** A chart with its title, its tools, a switch to the same data as a table, and its source. */
export function ChartCard({ title, tools, table, children, footer, focus, source }: Props) {
  const [asTable, setAsTable] = useState(false);
  return (
    <section className="card" data-focus={focus}>
      <div className="card-head">
        <h3 className="card-title">{title}</h3>
        <div className="tools">
          {tools}
          <button type="button" aria-pressed={asTable} onClick={() => setAsTable(!asTable)}>Table</button>
        </div>
      </div>
      {asTable ? table : children}
      {footer}
      {source}
    </section>
  );
}
