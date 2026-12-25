import { useContext, type ReactNode } from "react";
import type { Section, Spec } from "../../lib/api";
import { Chart, isChart } from "../Chart";
import { ClaimsProvider, sectionClaims, useClaims } from "../claims";
import { FactsContext } from "../context";
import { legendText } from "../review";
import { Cite, RichText } from "../RichText";
import { SeriesChart } from "../Source";

/** Places where the hosted draft adds its asking and editing controls. The export passes none. */
export type SectionSlots = {
  /** The section heading row. Without it, sections after the first show a plain heading. */
  head?: (section: Section, n: number) => ReactNode;
  /** The routed question as chips: under the title for the first section, under the heading after. */
  chips?: (section: Section) => ReactNode;
  /** Replaces the section's paragraphs when it returns a node (the wording editor). */
  prose?: (section: Section) => ReactNode | null;
  /** After the charts: follow-ups and feedback. */
  after?: (section: Section) => ReactNode;
  /** Under each chart: its block commands. `index` is the block's place in `section.blocks`. */
  block?: (section: Section, index: number, title: string) => ReactNode;
};

export const CODE_NOTE = "Written by code: the model's draft did not pass the checks.";

/** Why code wrote the words, in plain words: the check that the model's last draft failed. */
const CODE_REASON = {
  claims: "Written by code: the model's draft stated a value or a finding that the checks could not prove.",
  style: "Written by code: the model's draft broke a writing rule, for example a sentence that was too long.",
  judge: "Written by code: a check by a model found that the data did not support the draft, or that it did not answer the question.",
  format: "Written by code: the model's answer was not in the required form.",
} as const;

export function codeNote(section: Section): string {
  const reason = section.review?.reason;
  return reason ? CODE_REASON[reason] : CODE_NOTE;
}

/** Who wrote the words, and whether the new data still supports them. */
function SectionNotes({ section, onRewrite }: { section: Section; onRewrite?: (sectionId: string) => void }) {
  return (
    <>
      {section.narration === "code" && <p className="meta narration-note">{codeNote(section)}</p>}
      {(section.stale_claims?.length ?? 0) > 0 && (
        <div className="warn stale-banner" role="status">
          <p>Some sentences in this section are no longer true with the new data.</p>
          {onRewrite && <button type="button" className="chip" onClick={() => onRewrite(section.id)}>Rewrite this section</button>}
        </div>
      )}
    </>
  );
}

/** A basis that is a calculation reads as an equation; another basis reads as a note. */
const derivation = (basis: string) => (/[/+×]| - | divided by /.test(basis) ? ` = ${basis}` : ` (${basis})`);

/**
 * The values of the selected finding that no chart draws, with how code got them: a change,
 * a share, a target, a section total. Example: "Change in discount rate for Flagship, Q1 2025
 * to Q3 2025: +44.7% = (Q3 2025 - Q1 2025) / Q1 2025".
 */
function Working({ section, spec }: { section: Section; spec: Spec }) {
  const { claims, numbers, activeId, shown } = useClaims();
  const facts = useContext(FactsContext);
  if (!activeId || !sectionClaims(section, spec).includes(activeId)) return null;
  const values = (claims[activeId]?.facts ?? []).filter((id) => !shown.has(id)).map((id) => facts[id]).filter(Boolean);
  if (values.length === 0) return null;
  return (
    <div className="working" role="status">
      {values.map((f) => (
        <p key={f.id}><span className="working-n">[{numbers[activeId]}]</span> {f.label}: <strong>{f.formatted}</strong>{f.basis ? derivation(f.basis) : ""}</p>
      ))}
    </div>
  );
}

/** An action that cites the claims it follows from. An action with no basis is not shown, as before. */
function Recommendations({ section }: { section: Section }) {
  return (
    <>
      {section.blocks.map((b, i) => b.type === "action" && (b.basis?.length ?? 0) > 0 && (
        <div className="recommendation" role="note" aria-labelledby={`rec-${section.id}-${i}`} key={i}>
          <span className="kicker" id={`rec-${section.id}-${i}`}>Recommendation</span>
          <p className="prose"><RichText text={b.text} />{[...new Set(b.basis)].map((id) => <Cite key={id} id={id} />)}</p>
        </div>
      ))}
    </>
  );
}

type Props = {
  spec: Spec;
  panelFor: (sectionId: string) => ReactNode;
  slots?: SectionSlots;
  /** Writes a section's words again. Offered when the new data no longer supports a claim. */
  onRewrite?: (sectionId: string) => void;
  /** A finding to select when the view opens ("Show in the report" in the Evidence view). */
  initialClaim?: string | null;
};

export function Narrative({ spec, panelFor, slots = {}, onRewrite, initialClaim = null }: Props) {
  return (
    <ClaimsProvider spec={spec} initial={initialClaim}>
    <div className="narrow">
      <div className="kicker">{spec.kicker}</div>
      <h1 className="title"><RichText text={spec.title} /></h1>
      {spec.sections.map((section, n) => (
        <section key={section.id}>
          {n === 0 && slots.chips?.(section)}
          {slots.head ? slots.head(section, n) : n > 0 && <h2 className="heading">{section.heading}</h2>}
          {n > 0 && slots.chips?.(section)}
          <SectionNotes section={section} onRewrite={onRewrite} />
          {sectionClaims(section, spec).length > 0 && <p className="legend-line">{legendText(section)}</p>}
          {slots.prose?.(section) ?? section.blocks.filter((b) => b.type === "prose").map((b, i) => (
            <p className="prose" key={i}><RichText text={b.type === "prose" ? b.text : ""} /></p>
          ))}
          <Working section={section} spec={spec} />
          {panelFor(section.id)}
          {section.blocks.map((b, i) => (isChart(b) ? (
            <div className="block" key={`${b.type}:${b.query_ref}`}>
              <Chart block={b} />
              {slots.block?.(section, i, b.title)}
            </div>
          ) : b.type === "series" ? (
            // A supporting chart follows the words: it has no move or remove commands.
            <div className="block" key={`series:${b.claims.join(",")}`}>
              <SeriesChart block={b} />
            </div>
          ) : null))}
          <Recommendations section={section} />
          {section.decisions.map((d) => <p className="decision" key={d}>{d}</p>)}
          {slots.after?.(section)}
        </section>
      ))}
    </div>
    </ClaimsProvider>
  );
}
