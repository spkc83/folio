import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Section } from "../lib/api";
import { claimsPayload } from "./claimsFixture";
import { renderWith } from "./claimsHarness";
import { omissionText, wordingText } from "./review";
import { Evidence } from "./views/Evidence";
import { Narrative } from "./views/Narrative";

const section = (over: Partial<Section>): Section =>
  ({ id: "s1", heading: "h", intent: "q", blocks: [], decisions: [], narration: "model", ...over });

test.each([
  [{ wording: "model", omissions: "model" }, "Checked by a model against the findings, in a call of its own. Probable, not proven."],
  [{ wording: "connectors", omissions: "none" }, "Only connecting words, such as “also”. Checked by code."],
  [{ wording: "code", omissions: "none" }, "Fixed sentences that code wrote."],
  [{ wording: "none", omissions: "none" }, "Not reviewed."],
  [{ wording: "model", omissions: "model", outdated: true }, "Checked by a model before the data changed. Not checked since."],
] as const)("the words between the claims: %o", (review, text) => {
  expect(wordingText(section({ review }))).toBe(text);
});

test("an old section with no record is not reviewed, unless code wrote it", () => {
  expect(wordingText(section({}))).toBe("Not reviewed.");
  expect(wordingText(section({ narration: "code" }))).toBe("Fixed sentences that code wrote.");
});

test("what the text leaves out is never more than probable", () => {
  expect(omissionText(section({ review: { wording: "connectors", omissions: "model" } }))).toBe(
    "Checked by a model against the findings, in a call of its own. Probable, not proven.");
  expect(omissionText(section({ review: { wording: "code", omissions: "none" } }))).toBe("Not reviewed.");
  expect(omissionText(section({}))).toBe("Not reviewed.");
});

test("Claims and proof shows the three levels of each section apart", () => {
  const data = claimsPayload();
  data.spec.sections[0].review = { wording: "model", omissions: "model", model: "decider" };
  renderWith((d) => <Evidence spec={d.spec} />, data);
  const checks = screen.getByRole("region", { name: "How each section was checked" });
  const first = within(checks).getByRole("group", { name: "Regions" });
  const rows = within(first).getAllByRole("listitem").map((r) => r.textContent);
  expect(rows).toEqual([
    "The numbers: Checked against the data (2 of 2 claims).",
    "The words between them: Checked by a model against the findings, in a call of its own. Probable, not proven.",
    "What the text leaves out: Checked by a model against the findings, in a call of its own. Probable, not proven.",
  ]);
  const second = within(checks).getByRole("group", { name: "West over time" });
  expect(second.textContent).toContain("The words between them: Fixed sentences that code wrote.");
  expect(checks.textContent).not.toContain("decider"); // the model name is for auditors only
});

test("a stale claim lowers the count of checked numbers", () => {
  const data = claimsPayload();
  data.spec.sections[1].stale_claims = ["q2.trend.West.half"];
  renderWith((d) => <Evidence spec={d.spec} />, data);
  const second = screen.getByRole("group", { name: "West over time" });
  expect(second.textContent).toContain("The numbers: Checked against the data (1 of 2 claims).");
});

test("the auditors see which model reviewed the words", async () => {
  const user = userEvent.setup();
  const data = claimsPayload();
  data.spec.sections[0].review = { wording: "model", omissions: "model", model: "decider" };
  renderWith((d) => <Evidence spec={d.spec} />, data);
  await user.click(screen.getByText("For auditors"));
  expect(screen.getByText("Regions: words reviewed by decider")).toBeTruthy();
});

test("each section's legend says what code checked and how the other words were checked", () => {
  const data = claimsPayload();
  data.spec.sections[0].review = { wording: "none", omissions: "none" };
  const { container } = renderWith((d) => <Narrative spec={d.spec} panelFor={() => null} />, data);
  const [first, second] = [...container.querySelectorAll(".legend-line")].map((l) => l.textContent);
  expect(first).toBe("Underlined numbers and marked findings are checked against the data. No one checked the other words.");
  // Section 2 was written by code: its note says so, so the legend does not repeat it.
  expect(second).toBe("Underlined numbers and marked findings are checked against the data.");
});

test("the legend of an older report names no numbered findings", () => {
  const data = claimsPayload();
  data.spec.sections[0].review = { wording: "model", omissions: "model" };
  const { container } = renderWith((d) => <Narrative spec={d.spec} panelFor={() => null} />, data);
  expect(container.querySelector(".legend-line")!.textContent).toBe(
    "Underlined numbers and marked findings are checked against the data. A model read the other words: probable, not proven.");
});

test("the legend says which words a second model read, without a warning", () => {
  const data = claimsPayload();
  const prose = data.spec.sections[0].blocks.find((b) => b.type === "prose");
  if (prose?.type === "prose") prose.text = prose.text.replaceAll("{claim:", "{cite:");
  data.spec.sections[0].review = { wording: "model", omissions: "model" };
  const { container } = renderWith((d) => <Narrative spec={d.spec} panelFor={() => null} />, data);
  expect(container.querySelector(".legend-line")!.textContent).toBe(
    "Underlined numbers are checked against the data. A model checked each sentence against its numbered findings: probable, not proven.");
});
