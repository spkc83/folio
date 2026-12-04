import { useContext, useMemo } from "react";
import type { Claim, EvidenceRow, FactT } from "../lib/api";
import { FactsContext } from "./context";
import { idWords } from "./scope";
import { labelOf, useVocabulary } from "./VocabularyContext";

/* The comparison table of a claim (the Decision brief) and metric labels. */

/** "Fraud loss" for a metric id: the vocabulary label, else the id in words. */
export function useMetricLabel(): (metric: string | null | undefined) => string {
  const vocabulary = useVocabulary();
  return (metric) => {
    if (!metric) return "Value";
    const label = labelOf(vocabulary, metric);
    return label !== metric ? label : idWords(metric);
  };
}


/** The label of a breakdown. The payload sends a label; a member id is a safety net. */
function useByLabel(): (by: string | null | undefined) => string {
  const vocabulary = useVocabulary();
  return (by) => {
    if (!by) return "Item";
    const label = labelOf(vocabulary, by);
    return label !== by || !by.includes(".") ? label : idWords(by);
  };
}

const bindingKey = (f: FactT) =>
  f.binding ? JSON.stringify([f.binding.ref, f.binding.metric, Object.entries(f.binding.keys).sort()]) : null;

/** The share fact of a value fact: same query, metric, and members, with `share` set. */
function useShares(): (factId: string) => FactT | undefined {
  const facts = useContext(FactsContext);
  const index = useMemo(() => {
    const out = new Map<string, FactT>();
    for (const f of Object.values(facts)) {
      const key = f.binding?.share ? bindingKey(f) : null;
      if (key) out.set(key, f);
    }
    return out;
  }, [facts]);
  return (factId) => {
    const f = facts[factId];
    const key = f && !f.binding?.share ? bindingKey(f) : null;
    return key ? index.get(key) : undefined;
  };
}

/** The rows of a mini table: the first `limit` rows, plus the highlighted row when it is further down. */
export function topRows(rows: EvidenceRow[] = [], limit?: number): EvidenceRow[] {
  if (limit === undefined || rows.length <= limit) return rows;
  const top = rows.slice(0, limit);
  const extra = rows.slice(limit).filter((r) => r.highlight);
  return [...top, ...extra];
}

/** The claim's comparison table: each row's value and share. The claimed row is highlighted. */
export function CompareTable({ claim, limit, label }: { claim: Claim; limit?: number; label?: string }) {
  const facts = useContext(FactsContext);
  const shareOf = useShares();
  const metricLabel = useMetricLabel();
  const byLabel = useByLabel();
  const rows = topRows(claim.evidence.rows, limit);
  if (rows.length === 0) return null;
  const shares = rows.map((r) => shareOf(r.fact));
  const withShare = shares.some(Boolean);
  const metric = facts[rows[0].fact]?.metric;
  return (
    <table className="data compare" aria-label={label}>
      <thead>
        <tr>
          <th>{byLabel(claim.evidence.by)}</th>
          <th className="num">{metricLabel(metric)}</th>
          {withShare && <th className="num">Share</th>}
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={`${r.label}-${i}`} aria-current={r.highlight || undefined} data-highlight={r.highlight || undefined}>
            <td>{r.label}</td>
            <td className="num">{facts[r.fact]?.formatted ?? "No data"}</td>
            {withShare && <td className="num">{shares[i]?.formatted ?? ""}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
