import { Fragment } from "react";
import type { Claim } from "../lib/api";
import { useClaims, useVerdict } from "./claims";
import { useFact } from "./context";
import { Fact } from "./Fact";
import { STALE } from "./verdict";

/** A fact, claim, or word token, or a run of citation marks. Split keeps the groups:
 * [text, fact, claim, word, marks, text, …]. */
const TOKEN = /\{(?:fact:([\w.\-+]+)|claim:([^{}\s]+)|word:([^{}\s]+))\}|((?:\{cite:[^{}\s]+\})+)/g;
/** Citations stand after the final mark, as footnote numbers do: "…at 22.04%.¹". */
const afterMark = (text: string) => text.replace(/((?:\{cite:[^{}\s]+\})+)([.!?])/g, "$2$1");
const FACT = /\{fact:([\w.\-+]+)\}/g;

/** These kinds start with the metric ("Revenue for North rose…"); the others with a member. */
const SUBJECT_FIRST = new Set(["value", "change", "trend", "target", "peak"]);

/** A claim's text for the middle of a sentence: "Over time, revenue for North rose…".
 * A member name ("North had…") and an acronym ("AOV was…") keep their capitals. */
export function inlineText(claim: Claim): string {
  const t = claim.text;
  if (!SUBJECT_FIRST.has(claim.kind) || t.length < 2 || t[1] === t[1].toUpperCase()) return t;
  return t[0].toLowerCase() + t.slice(1);
}

/** Plain text with fact and claim tokens. React escapes the text, so it cannot become markup. */
export function RichText({ text }: { text: string }) {
  const parts = afterMark(text).split(TOKEN);
  const out = [];
  for (let i = 0; i < parts.length; i += 5) {
    if (parts[i]) out.push(<Fragment key={i}>{parts[i]}</Fragment>);
    // A token after words of the same sentence ("Over time, {claim:…}") is mid-sentence.
    const before = (i === 0 ? parts[0] : `x${parts[i]}`).trimEnd();
    const mid = before !== "" && !/[.!?]$/.test(before);
    if (parts[i + 1] !== undefined) out.push(<Fact key={`f${i}`} id={parts[i + 1]} />);
    else if (parts[i + 2] !== undefined) out.push(<ClaimRef key={`c${i}`} id={parts[i + 2]} mid={mid} />);
    else if (parts[i + 3] !== undefined) out.push(<WordRef key={`w${i}`} id={parts[i + 3]} />);
    else if (parts[i + 4] !== undefined) out.push(<Marks key={`m${i}`} text={parts[i + 4]} />);
  }
  return <>{out}</>;
}

/** A value inside a claim: the same number card as any number, which names the finding. */
function ClaimFact({ id, claim, plain }: { id: string; claim: string; plain?: boolean }) {
  const fact = useFact(id);
  if (!fact) return <span className="fact" data-verified="false">No data</span>;
  if (plain) return <span className="fact" data-verified={fact.state === "ok" && Boolean(fact.query_hash)}>{fact.formatted}</span>;
  return <Fact id={id} claim={claim} />;
}

/** The words of a claim, which code wrote. Its values open their number cards unless `plain`. */
export function ClaimText({ claim, text = claim.text, plain }: { claim: Claim; text?: string; plain?: boolean }) {
  const parts = text.split(FACT);
  return (
    <>
      {parts.map((part, i) =>
        i % 2 === 1 ? <ClaimFact key={i} id={part} claim={claim.id} plain={plain} /> : <Fragment key={i}>{part}</Fragment>,
      )}
    </>
  );
}

const MARK = { checked: "✓", stale: "!", unchecked: "" } as const;
const STATE = { checked: "checked against the data", stale: "not supported by the new data", unchecked: "not checked" } as const;

/** The citation of a claim: its number and its check state. A press shows its rows in the charts. */
export function Cite({ id }: { id: string }) {
  const { numbers, activeId, toggle } = useClaims();
  const verdict = useVerdict()(id);
  const n = numbers[id];
  if (!n) return null;
  return (
    <button type="button" className="cite" data-verdict={verdict} aria-pressed={activeId === id}
      aria-label={`Finding ${n}, ${STATE[verdict]}. Show its data in the charts.`} onClick={(e) => toggle(id, e.currentTarget)}>
      {n}<span className="cite-mark" aria-hidden="true">{MARK[verdict]}</span>
    </button>
  );
}

/** A word token: the claim's finding word that code wrote ("highest"), and the claim's citation. */
function WordRef({ id }: { id: string }) {
  const { claims, stale } = useClaims();
  const claim = claims[id];
  if (!claim?.word) return <span className="fact" data-verified="false">No data</span>;
  const isStale = stale.has(id);
  return (
    <span className="claim" data-stale={isStale || undefined}>
      <span className="nowrap">{claim.word}<Cite id={id} /></span>
      {isStale && <span className="stale-note">{STALE}</span>}
    </span>
  );
}

/** The findings behind a sentence that a model wrote, as small numbers at its end. */
function Marks({ text }: { text: string }) {
  const { claims, stale } = useClaims();
  const ids = [...text.matchAll(/\{cite:([^{}\s]+)\}/g)].map((m) => m[1]).filter((id) => id in claims);
  const isStale = ids.some((id) => stale.has(id));
  return (
    <span className="claim marks" data-stale={isStale || undefined}>
      {ids.map((id) => <Cite key={id} id={id} />)}
      {isStale && <span className="stale-note">{STALE}</span>}
    </span>
  );
}

/** A claim token: the claim's words, its citation, and a mark when the data no longer supports it. */
function ClaimRef({ id, mid }: { id: string; mid: boolean }) {
  const { claims, stale } = useClaims();
  const claim = claims[id];
  if (!claim) return <span className="fact" data-verified="false">No data</span>;
  const isStale = stale.has(id);
  const text = mid ? inlineText(claim) : claim.text;
  // Tokens hold no spaces, so the text after the last space is whole words and tokens.
  const cut = text.search(/\s\S*$/) + 1;
  const [head, tail] = [text.slice(0, cut), text.slice(cut)];
  return (
    <span className="claim" data-stale={isStale || undefined}>
      <ClaimText claim={claim} text={head} />
      {/* The last word and the citation stay on one line. */}
      <span className="nowrap"><ClaimText claim={claim} text={tail} /><Cite id={id} /></span>
      {isStale && <span className="stale-note">{STALE}</span>}
    </span>
  );
}
