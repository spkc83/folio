import type { Section } from "../lib/api";

/**
 * How a section's own words were checked, in plain words. Code proves each claim against the
 * data. The words between the claims, and what the text leaves out, get a weaker check: a
 * second model reviews them, and its answer is a probability. The text says "not proven".
 */
const REVIEWED = "Reviewed by a second model. Probable, not proven.";
const OUTDATED = "Reviewed by a second model before the data changed. Not reviewed since.";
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

const CHECKED_MARKS = "Underlined numbers and marked findings are checked against the data.";

/**
 * The legend of a section: what code checked, and how the other words were checked.
 * Example: "Underlined numbers and marked findings are checked against the data. A second
 * model reviewed the other words: probable, not proven."
 */
export function legendText(section: Section): string {
  const review = section.review;
  const wording = review?.wording ?? (section.narration === "code" ? "code" : "none");
  if (wording === "connectors") return `${CHECKED_MARKS} The other words only connect them, and code checked them too.`;
  if (wording === "code") return CHECKED_MARKS; // the section note already says that code wrote the words
  if (wording === "model") {
    return review?.outdated
      ? `${CHECKED_MARKS} A second model reviewed the other words before the data changed. Not reviewed since.`
      : `${CHECKED_MARKS} A second model reviewed the other words: probable, not proven.`;
  }
  return `${CHECKED_MARKS} No one checked the other words.`;
}
