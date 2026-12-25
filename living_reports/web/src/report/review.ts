import type { Section } from "../lib/api";

/**
 * How a section's own words were checked, in plain words. Code proves each claim against the
 * data. The words between the claims, and what the text leaves out, get a weaker check: a
 * model reads them in a call of its own, and its answer is a probability. The text says "not proven".
 */
const REVIEWED = "Checked by a model against the findings, in a call of its own. Probable, not proven.";
const OUTDATED = "Checked by a model before the data changed. Not checked since.";
const NOT_REVIEWED = "Not reviewed.";

const WORDING = {
  connectors: "Only connecting words, such as “also”. Checked by code.",
  model: REVIEWED,
  code: "Fixed sentences that code wrote.",
  none: NOT_REVIEWED,
} as const;

/** The check of the words between the claims. */
export function wordingText(section: Section): string {
  const review = section.review;
  if (!review) return section.narration === "code" ? WORDING.code : NOT_REVIEWED;
  return review.wording === "model" && review.outdated ? OUTDATED : WORDING[review.wording];
}

/** The check that the text leaves out no important claim. Never more than probable. */
export function omissionText(section: Section): string {
  const review = section.review;
  if (review?.omissions !== "model") return NOT_REVIEWED;
  return review.outdated ? OUTDATED : REVIEWED;
}

const NUMBERS = "Underlined numbers are checked against the data.";
const CHECKED_MARKS = "Underlined numbers and marked findings are checked against the data.";

/**
 * The legend of a section: what code checked, and how the other words were checked.
 * Example: "Underlined numbers are checked against the data. A model checked each sentence
 * against its numbered findings: probable, not proven."
 */
export function legendText(section: Section): string {
  const review = section.review;
  const wording = review?.wording ?? (section.narration === "code" ? "code" : "none");
  if (wording === "connectors") return `${CHECKED_MARKS} The other words only connect them, and code checked them too.`;
  if (wording === "code") return CHECKED_MARKS; // the section note already says that code wrote the words
  if (wording === "model") {
    // An older report has no citation marks: a model read the words between its findings as one text.
    const cited = section.blocks.some((b) => b.type === "prose" && b.text.includes("{cite:"));
    if (!cited && !review?.outdated) return `${CHECKED_MARKS} A model read the other words: probable, not proven.`;
    return review?.outdated
      ? `${NUMBERS} A model checked the sentences before the data changed. Not checked since.`
      : `${NUMBERS} A model checked each sentence against its numbered findings: probable, not proven.`;
  }
  return `${CHECKED_MARKS} No one checked the other words.`;
}
