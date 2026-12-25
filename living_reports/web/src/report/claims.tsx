import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { Claim, Section, Spec } from "../lib/api";
import { FactsContext, QueriesContext } from "./context";
import { verdictOf, VERDICT_TEXT, type Verdict } from "./verdict";
import "./evidence.css";

/**
 * `{claim:id}` (the claim's whole sentence) or `{word:id}` (the claim's finding word in the
 * writer's sentence) or `{cite:id}` (a finding that supports the sentence) in report text. A claim id can hold any character but braces and spaces.
 */
export const CLAIM_TOKEN = /\{(?:claim|word|cite):([^{}\s]+)\}/g;

const tokens = (text: string) => [...text.matchAll(CLAIM_TOKEN)].map((m) => m[1]);

/**
 * The claims the report cites, in reading order: the title, then each section's blocks in
 * order (paragraph tokens, then an action's basis). The index plus one is the citation number.
 */
export function citationOrder(spec: Spec): string[] {
  const ids = [...tokens(spec.title), ...spec.sections.flatMap(sectionTokens)];
  const known = spec.claims ?? {};
  return [...new Set(ids)].filter((id) => id in known);
}

function sectionTokens(section: Section): string[] {
  return section.blocks.flatMap((block) =>
    block.type === "prose" ? tokens(block.text)
      : block.type === "action" ? [...tokens(block.text), ...(block.basis ?? [])] : []);
}

/** The known claims that one section cites, in reading order. */
export function sectionClaims(section: Section, spec: Spec): string[] {
  const known = spec.claims ?? {};
  return [...new Set(sectionTokens(section))].filter((id) => id in known);
}

type ClaimsState = {
  claims: Record<string, Claim>;
  /** Citation number by claim id. */
  numbers: Record<string, number>;
  stale: Set<string>;
  /** The fact ids that the report's charts draw (main charts and supporting charts). */
  shown: Set<string>;
  /** The selected citation: its rows show in the section's charts. */
  activeId: string | null;
  /** Selects a citation; the same one again clears it. `from` is the control, for scrolling. */
  toggle: (id: string, from?: HTMLElement) => void;
  /** Selects a citation, and keeps it selected when it is already. */
  select: (id: string, from?: HTMLElement) => void;
};

const ClaimsContext = createContext<ClaimsState>({
  claims: {}, numbers: {}, stale: new Set(), shown: new Set(), activeId: null, toggle: () => undefined, select: () => undefined,
});

export const useClaims = () => useContext(ClaimsContext);

/** The fact ids that a claim reads: its own facts and its highlighted comparison rows. */
export function citedFacts(claim: Claim): Set<string> {
  return new Set([...(claim.facts ?? []), ...(claim.evidence.rows ?? []).filter((r) => r.highlight).map((r) => r.fact)]);
}

/** The fact ids that a supporting chart draws: the first claim's series or rows. */
export function supportingFacts(block: { claims: string[]; form?: "line" | "bars" }, claims: Record<string, Claim>): string[] {
  return supportingMarks(block, claims).map((m) => m.fact);
}

/** The marks of a supporting chart: the first claim's series (a line), or the rows of all its
 * claims in order of first use (bars of one breakdown). */
export function supportingMarks(block: { claims: string[]; form?: "line" | "bars" }, claims: Record<string, Claim>): { label: string; fact: string }[] {
  if (block.form !== "bars") return claims[block.claims[0]]?.evidence.series ?? [];
  const rows = block.claims.flatMap((id) => claims[id]?.evidence.rows ?? []);
  return rows.filter((r, i) => rows.findIndex((x) => x.fact === r.fact) === i);
}

/**
 * The selected citation, for a chart: `on` while a selected citation has a value that a chart
 * draws, and `hit` for each fact that it reads. A chart fades the other marks and rings the
 * hits (owner, 2026-12-03). A claim that no chart draws, such as a section total, fades
 * nothing: its value shows in the working line.
 */
export function useCited(): { on: boolean; hit: (factId: string) => boolean } {
  const { claims, activeId, shown } = useClaims();
  return useMemo(() => {
    const claim = activeId ? claims[activeId] : undefined;
    const ids = claim ? citedFacts(claim) : null;
    const on = ids !== null && [...ids].some((f) => shown.has(f));
    return { on, hit: (f: string) => Boolean(on && ids?.has(f)) };
  }, [claims, activeId, shown]);
}

/** "hit" when the chart holds a cited fact, "miss" when a citation is on and it holds none. */
export function useFocus(factIds: string[]): "hit" | "miss" | undefined {
  const { on, hit } = useCited();
  if (!on) return undefined;
  return factIds.some(hit) ? "hit" : "miss";
}

/** The claims of one report, their citation numbers, and the selected citation. */
export function ClaimsProvider({ spec, initial = null, onPick, children }: {
  spec: Spec; initial?: string | null;
  /** A view with no charts (the Decision brief, the Evidence view) sends a selected citation to the Narrative. */
  onPick?: (id: string) => void;
  children: ReactNode;
}) {
  const queries = useContext(QueriesContext);
  const [activeId, setActiveId] = useState<string | null>(initial);
  const from = useRef<HTMLElement | null>(null);
  const local = useCallback((id: string, el?: HTMLElement) => {
    from.current = el ?? null;
    setActiveId((now) => (now === id ? null : id));
  }, []);
  const choose = useCallback((id: string, el?: HTMLElement) => { from.current = el ?? null; setActiveId(id); }, []);
  const pick = useCallback((id: string) => onPick?.(id), [onPick]);
  const toggle = onPick ? pick : local;
  const select = onPick ? pick : choose;
  useEffect(() => {
    if (!activeId) return;
    const onKey = (e: KeyboardEvent) => {
      // A number card that is open closes first; the selection stays.
      if (e.key === "Escape" && !document.querySelector(".pop")) setActiveId(null);
    };
    document.addEventListener("keydown", onKey);
    // Bring the chart with the claim's rows into view: in the control's own section first.
    const scope = from.current?.closest("section:not(.card)") ?? document;
    const target = scope.querySelector('[data-focus="hit"]') ?? document.querySelector('[data-focus="hit"]');
    target?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
    return () => document.removeEventListener("keydown", onKey);
  }, [activeId]);
  const value = useMemo(() => {
    const claims = spec.claims ?? {};
    const numbers = Object.fromEntries(citationOrder(spec).map((id, i) => [id, i + 1]));
    const stale = new Set(spec.sections.flatMap((s) => s.stale_claims ?? []));
    const shown = new Set(spec.sections.flatMap((s) => s.blocks.flatMap((b) =>
      b.type === "series" ? supportingFacts(b, claims)
        : "query_ref" in b ? (queries[b.query_ref]?.points ?? []).map((p) => p.fact_id) : [])));
    return { claims, numbers, stale, shown, activeId, toggle, select };
  }, [spec, queries, activeId, toggle, select]);
  return <ClaimsContext.Provider value={value}>{children}</ClaimsContext.Provider>;
}

/** Claim ids in reading order, then any other claim of the report. */
export function claimsInOrder(spec: Spec): string[] {
  const order = citationOrder(spec);
  return [...order, ...Object.keys(spec.claims ?? {}).filter((id) => !order.includes(id))];
}

/** The verdict of a claim in this report: stale, checked, or not checked. */
export function useVerdict(): (id: string) => Verdict {
  const { claims, stale } = useClaims();
  const facts = useContext(FactsContext);
  return (id) => (claims[id] ? verdictOf(claims[id], facts, stale.has(id)) : "unchecked");
}

/** The verdict line of one claim. */
export function VerdictLine({ id }: { id: string }) {
  const verdict = useVerdict()(id);
  return <p className="verdict" data-verdict={verdict}>{VERDICT_TEXT[verdict]}</p>;
}

export const hasClaims = (spec: Spec) => Object.keys(spec.claims ?? {}).length > 0;
