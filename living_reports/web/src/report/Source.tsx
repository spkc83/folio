import { useContext } from "react";
import type { Block, FactT, QueryView } from "../lib/api";
import { Bars } from "./charts/Bars";
import { LineChart } from "./charts/LineChart";
import { supportingMarks, useClaims } from "./claims";
import { useMetricLabel } from "./compare";
import { FactsContext } from "./context";

/** "30 Nov 2025" for an ISO date or time. */
export const dayText = (iso: string) =>
  new Date(`${iso.slice(0, 10)}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

const traced = (f: FactT) => f.state === "ok" && Boolean(f.query_hash);

/**
 * Where a chart's data comes from, in one line under it: the data time, what was counted, the
 * definition and its version, and the trace state. "Refreshed" is when the source was read;
 * what was counted names the period of the data. No internal names: the Evidence view keeps
 * the lineage for auditors.
 * Example: "Refreshed 1 Dec 2025 · Discount rate · Store format is Flagship · by Region · 2025 ·
 * 15,226 sales · Definition: Discount rate, version 1 · ✓ Traced".
 */
export function SourceLine({ facts: ids, counted }: { facts: string[]; counted?: string | null }) {
  const facts = useContext(FactsContext);
  const metricLabel = useMetricLabel();
  const list = ids.map((id) => facts[id]).filter((f): f is FactT => Boolean(f));
  const first = list.find((f) => f.metric) ?? list[0];
  if (!first) return null;
  const all = list.every(traced);
  return (
    <p className="source">
      {first.data_time && <span className="source-key">Refreshed {dayText(first.data_time)}</span>}
      {counted && <span>{counted}</span>}
      {first.metric && (
        <span title={first.definition ?? undefined}>Definition: {metricLabel(first.metric)}, version {first.metric_version ?? "?"}</span>
      )}
      <span className="source-state" data-ok={all}>{all ? "✓ Traced" : "Not traced"}</span>
    </p>
  );
}

/** The source line of a query's chart: its facts, and what its claims say was counted. */
export function QuerySource({ queryRef }: { queryRef: string }) {
  const facts = useContext(FactsContext);
  const { claims } = useClaims();
  const ids = Object.values(facts).filter((f) => f.binding?.ref === queryRef).map((f) => f.id);
  const counted = Object.values(claims).find((c) => c.query_ref === queryRef && c.evidence.counted)?.evidence.counted;
  return <SourceLine facts={ids} counted={counted} />;
}

type SeriesBlock = Extract<Block, { type: "series" }>;

/** What the section counted, without its breakdown: a supporting chart has its own one. */
const overTime = (counted?: string | null) =>
  counted ? counted.split(" · ").filter((part) => !part.startsWith("by ")).join(" · ") : counted;

/**
 * The values that cited claims read and that no chart of the section draws: a small line of a
 * series, or small bars of comparison rows (such as each store format in a section by region
 * and store format).
 */
export function SeriesChart({ block }: { block: SeriesBlock }) {
  const { claims } = useClaims();
  const facts = useContext(FactsContext);
  const metricLabel = useMetricLabel();
  const first = claims[block.claims[0]];
  const marks = supportingMarks(block, claims);
  if (!first || marks.length === 0) return null;
  const points = marks.map((p) => {
    const f = facts[p.fact];
    return { label: p.label, value: f?.value ?? null, formatted: f?.formatted ?? "No data", fact_id: p.fact };
  });
  const metric = facts[marks[0].fact]?.metric ?? "value";
  const by = block.form === "bars" ? "member" : "period";
  const query: QueryView = {
    columns: [by, metric], rows: points.map((p) => [p.label, p.value]), query_hash: "", points,
    labels: { [by]: block.form === "bars" ? first.evidence.by ?? "Member" : "Period", [metric]: metricLabel(metric) },
  };
  const source = <SourceLine facts={points.map((p) => p.fact_id)} counted={overTime(first.evidence.counted)} />;
  return block.form === "bars"
    ? <Bars query={query} title={block.title} source={source} />
    : <LineChart query={query} title={block.title} source={source} />;
}
