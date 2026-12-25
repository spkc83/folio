import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { citationOrder, ClaimsProvider } from "./claims";
import { CLAIMS_SPEC, claimsPayload } from "./claimsFixture";
import { renderWith } from "./claimsHarness";
import { RichText } from "./RichText";
import { Evidence } from "./views/Evidence";
import { Narrative } from "./views/Narrative";
import { vi } from "vitest";

const paragraph = (text: string) => renderWith((d) => (
  <ClaimsProvider spec={d.spec}><p className="prose"><RichText text={text} /></p><button type="button">Elsewhere</button></ClaimsProvider>
));

test("citation numbers follow reading order: sections, then their paragraphs and actions", () => {
  expect(citationOrder(CLAIMS_SPEC)).toEqual(["q1.rank.West", "q1.extreme.South", "q2.change.West", "q2.trend.West.half"]);
});

test("a claim token renders the claim's text with fact values and a citation chip", () => {
  const { container } = paragraph("{claim:q1.rank.West}.");
  expect(container.querySelector("p")!.textContent).toBe(
    "West had the lowest fraud loss of the 4 regions ($9.29M, 19.03% of the total)1✓.",
  );
  expect(screen.getByRole("button", { name: /^Finding 1, checked against the data/ })).toBeTruthy();
});

test("the second claim in reading order gets number 2 wherever it shows", () => {
  paragraph("{claim:q1.extreme.South}");
  expect(screen.getByRole("button", { name: /^Finding 2,/ })).toBeTruthy();
});

test("a word token renders the claim's word that code wrote, with the claim's citation", () => {
  const { container } = paragraph("South had the {word:q1.extreme.South} fraud loss at {fact:q1.fraud_loss.South}.");
  expect(container.querySelector("p")!.textContent).toBe("South had the highest2✓ fraud loss at $15.84M.");
  expect(screen.getByRole("button", { name: /^Finding 2,/ })).toBeTruthy();
});

test("a word token counts in the citation order", () => {
  const spec = { ...CLAIMS_SPEC, sections: [{ ...CLAIMS_SPEC.sections[0], blocks: [{ type: "prose" as const, text: "{word:q1.extreme.South}" }] }] };
  expect(citationOrder(spec)).toEqual(["q1.extreme.South"]);
});

test("an unknown claim shows No data, never invented words", () => {
  const { container } = paragraph("{claim:q9.nothing}");
  expect(container.querySelector("p")!.textContent).toBe("No data");
});

test("fact tokens and plain text keep working next to claims", () => {
  const { container } = paragraph("Total {fact:q1_total.fraud_loss}; {claim:q2.change.West}");
  expect(container.querySelector("p")!.textContent).toBe(
    "Total $48.83M; fraud loss for West rose from $2.11M in 2024 H1 to $2.63M in 2025 Jul–Nov3✓",
  );
});

// Selected citation: the section's charts show the claim (owner, 2026-12-03: fade and ring)

const narrative = (data = claimsPayload()) => renderWith((d) => <Narrative spec={d.spec} panelFor={() => null} />, data);

/** The payload with section 2 drawn as bars plus the series that its claims read. */
function withSeries() {
  const data = claimsPayload();
  data.facts["q2.derived.change.West"] = {
    ...data.facts["q2.derived.half.West.2024-H1"], id: "q2.derived.change.West", label: "Change in fraud loss for West, 2024 H1 to 2025 Jul–Nov",
    value: 0.2464, formatted: "+24.6%", binding: null, basis: "(2025 Jul–Nov - 2024 H1) / 2024 H1",
  };
  data.spec.claims!["q2.change.West"].facts.push("q2.derived.change.West");
  data.spec.sections[1].blocks = [
    { type: "prose", text: "{claim:q2.change.West}." },
    { type: "prose", text: "{claim:q2.trend.West.half}." },
    { type: "series", claims: ["q2.change.West", "q2.trend.West.half"], title: "Fraud loss for West by half-year" },
  ];
  return data;
}

test("a citation selects its rows: the cited bar gets a ring, the others fade", async () => {
  const user = userEvent.setup();
  const { container } = narrative();
  const chip = screen.getByRole("button", { name: /^Finding 1,/ });
  await user.click(chip);
  expect(chip.getAttribute("aria-pressed")).toBe("true");
  const card = container.querySelector('[data-focus="hit"]')!;
  expect(card.querySelector(".card-title")!.textContent).toBe("Fraud loss by region");
  const rows = [...card.querySelectorAll(".bar-row")];
  expect(rows.map((r) => r.getAttribute("data-hit"))).toEqual(["false", "false", "false", "true"]);
});

test("a citation whose rows are in another chart fades this chart as a whole", async () => {
  const user = userEvent.setup();
  const { container } = narrative(withSeries());
  await user.click(screen.getByRole("button", { name: /^Finding 3,/ }));
  const titles = (focus: string) => [...container.querySelectorAll(`[data-focus="${focus}"] .card-title`)].map((t) => t.textContent);
  expect(titles("hit")).toEqual(["Fraud loss for West by half-year"]);
  expect(titles("miss")).toEqual(["Fraud loss by region"]);
});

test("the series line marks the periods a change names, with their values", async () => {
  const user = userEvent.setup();
  const { container } = narrative(withSeries());
  expect(container.querySelectorAll(".mark")).toHaveLength(0);
  await user.click(screen.getByRole("button", { name: /^Finding 3,/ }));
  const hits = [...container.querySelectorAll('.mark[data-hit="true"]')];
  expect(hits.map((m) => m.querySelector(".hit-label")!.textContent)).toEqual(["$2.11M", "$2.63M"]);
  expect(container.querySelectorAll('.mark[data-hit="false"]')).toHaveLength(2);
  expect(container.querySelectorAll(".mark .ring")).toHaveLength(2);
});

test("claims that read the same series share one line", () => {
  const { container } = narrative(withSeries());
  expect([...container.querySelectorAll(".card-title")].filter((t) => t.textContent === "Fraud loss for West by half-year")).toHaveLength(1);
});

test("a selected change shows how code computed the value that no chart draws", async () => {
  const user = userEvent.setup();
  narrative(withSeries());
  expect(screen.queryByRole("status")).toBeNull();
  await user.click(screen.getByRole("button", { name: /^Finding 3,/ }));
  expect(screen.getByRole("status").textContent).toBe(
    "[3] Change in fraud loss for West, 2024 H1 to 2025 Jul–Nov: +24.6% = (2025 Jul–Nov - 2024 H1) / 2024 H1");
});

test("the same citation again, or Escape, clears the selection", async () => {
  const user = userEvent.setup();
  const { container } = narrative();
  const chip = screen.getByRole("button", { name: /^Finding 1,/ });
  await user.click(chip);
  await user.click(chip);
  expect(chip.getAttribute("aria-pressed")).toBe("false");
  expect(container.querySelector("[data-focus]")).toBeNull();
  await user.click(chip);
  await user.keyboard("{Escape}");
  expect(container.querySelector("[data-focus]")).toBeNull();
});

test("a number inside a claim opens its number card, which can show the finding", async () => {
  const user = userEvent.setup();
  const { container } = narrative();
  await user.click(screen.getAllByRole("button", { name: "$9.29M" })[0]);
  const card = screen.getByRole("dialog", { name: "Where this number comes from" });
  await user.click(within(card).getByRole("button", { name: "Show finding 1 in the charts" }));
  expect(screen.getByRole("button", { name: /^Finding 1,/ }).getAttribute("aria-pressed")).toBe("true");
  expect(container.querySelector('[data-focus="hit"]')).toBeTruthy();
});

test("each chart has a source line: refresh date, what was counted, definition, trace", () => {
  const { container } = narrative();
  const line = container.querySelector(".source")!;
  expect(line.textContent).toBe(
    "Refreshed 30 Nov 2025Fraud loss · by Region · Jan 2024 – Nov 2025 · 1,130,716 ordersDefinition: Fraud loss, version 1✓ Traced");
  expect(line.textContent).not.toMatch(/duckdb|502a7904|dealers\./);
});

test("a claim that no chart draws fades nothing and shows its value", async () => {
  const user = userEvent.setup();
  const data = claimsPayload();
  data.spec.claims!["q1.value.total"] = {
    id: "q1.value.total", kind: "value", text: "Fraud loss was {fact:q1_total.fraud_loss}", facts: ["q1_total.fraud_loss"],
    query_ref: "q1", segment: {}, period: null, evidence: { counted: "", rows: [], series: null },
  };
  data.spec.sections[0].blocks[0] = { type: "prose", text: "{claim:q1.value.total}." };
  const { container } = narrative(data);
  await user.click(screen.getByRole("button", { name: /^Finding 1,/ }));
  expect(container.querySelector("[data-focus]")).toBeNull();
  expect(screen.getByRole("status").textContent).toBe("[1] Fraud loss: $48.83M");
});

test("a comparison that the section's chart does not draw gets small bars of its rows", async () => {
  const user = userEvent.setup();
  const data = claimsPayload();
  // The section draws only the West line, so the region rows of the rank are not on any chart.
  data.spec.sections[0].blocks = [
    { type: "prose", text: "{claim:q1.rank.West}." },
    { type: "series", claims: ["q1.rank.West"], title: "Fraud loss by region", form: "bars" },
  ];
  const { container } = narrative(data);
  await user.click(screen.getByRole("button", { name: /^Finding 1,/ }));
  const card = container.querySelector('[data-focus="hit"]')!;
  expect(card.querySelector(".card-title")!.textContent).toBe("Fraud loss by region");
  expect([...card.querySelectorAll(".bar-row")].map((r) => r.getAttribute("data-hit"))).toEqual(["false", "false", "false", "true"]);
});

test("a supporting chart has no block commands; the main chart keeps them", () => {
  const { container } = renderWith((d) => (
    <Narrative spec={d.spec} panelFor={() => null} slots={{ block: (_s, _i, title) => <span className="cmd">{title}</span> }} />
  ), withSeries());
  expect([...container.querySelectorAll(".cmd")].map((c) => c.textContent)).toEqual(["Fraud loss by region"]);
});

test("Escape closes an open number card first; the finding stays selected", async () => {
  const user = userEvent.setup();
  narrative();
  const chip = screen.getByRole("button", { name: /^Finding 1,/ });
  await user.click(chip);
  await user.click(screen.getAllByRole("button", { name: "$9.29M" })[0]);
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(chip.getAttribute("aria-pressed")).toBe("true");
  // "Show finding 1" on the selected finding keeps it selected.
  await user.click(screen.getAllByRole("button", { name: "$9.29M" })[0]);
  await user.click(screen.getByRole("button", { name: "Show finding 1 in the charts" }));
  expect(chip.getAttribute("aria-pressed")).toBe("true");
});

test("in the Evidence view, a citation shows its finding in the report", async () => {
  const user = userEvent.setup();
  const onShow = vi.fn();
  renderWith((d) => <Evidence spec={d.spec} onShow={onShow} />);
  await user.click(screen.getAllByRole("button", { name: /^Finding 2,/ })[0]);
  expect(onShow).toHaveBeenCalledWith("q1.extreme.South");
});

test("a stale claim is marked in the text and on its chip", () => {
  const data = claimsPayload();
  data.spec.sections[0].stale_claims = ["q1.rank.West"];
  const { container } = renderWith((d) => <ClaimsProvider spec={d.spec}><RichText text="{claim:q1.rank.West}" /></ClaimsProvider>, data);
  expect(container.querySelector(".claim")!.getAttribute("data-stale")).toBe("true");
  const chip = screen.getByRole("button", { name: /^Finding 1, not supported by the new data/ });
  expect(chip.getAttribute("data-verdict")).toBe("stale");
  expect(chip.textContent).toBe("1!");
});

test("without a claims provider, a fact-only text renders as before", () => {
  const { container } = renderWith(() => <RichText text="Loss {fact:q1_total.fraud_loss}." />);
  expect(container.textContent).toBe("Loss $48.83M.");
});

test("a chip says Not checked when a cited value is missing or has no data", () => {
  const data = claimsPayload();
  delete data.facts["q1.fraud_loss.share.West"];
  data.facts["q1.fraud_loss.South"].state = "empty";
  renderWith((d) => <ClaimsProvider spec={d.spec}><RichText text="{claim:q1.rank.West} {claim:q1.extreme.South}" /></ClaimsProvider>, data);
  expect(screen.getByRole("button", { name: /^Finding 1, not checked/ }).getAttribute("data-verdict")).toBe("unchecked");
  expect(screen.getByRole("button", { name: /^Finding 2, not checked/ })).toBeTruthy();
});

test("a claim that cites no values is not checked", () => {
  const data = claimsPayload();
  data.spec.claims!["q1.rank.West"].facts = [];
  renderWith((d) => <ClaimsProvider spec={d.spec}><RichText text="{claim:q1.rank.West}" /></ClaimsProvider>, data);
  expect(screen.getByRole("button", { name: /^Finding 1, not checked/ })).toBeTruthy();
});

test("a claim after a lead-in starts in lower case; a member name keeps its capital", () => {
  const { container } = paragraph("Over time, {claim:q2.trend.West.half}. Across regions, {claim:q1.extreme.South}.");
  const text = container.querySelector("p")!.textContent!;
  expect(text).toMatch(/^Over time, fraud loss for West /);
  expect(text).toContain("Across regions, South had the largest");
});

test("a claim that starts a sentence keeps its capital", () => {
  const { container } = paragraph("In short. {claim:q2.trend.West.half}.");
  expect(container.querySelector("p")!.textContent).toMatch(/^In short\. Fraud loss for West /);
});

test("a sentence that a model wrote shows its findings as quiet numbers, and marks a stale one", () => {
  const [a, b] = Object.keys(CLAIMS_SPEC.claims ?? {});
  const spec = { ...CLAIMS_SPEC, sections: [{ ...CLAIMS_SPEC.sections[0], stale_claims: [b],
    blocks: [{ type: "prose" as const, text: `West is small{cite:${a}}. South leads{cite:${b}}.` }] }] };
  expect(citationOrder(spec)).toEqual([a, b]);
  const { container } = renderWith(() => <ClaimsProvider spec={spec}><RichText text={spec.sections[0].blocks[0].text} /></ClaimsProvider>);
  expect(container.querySelectorAll(".marks .cite")).toHaveLength(2);
  expect(container.textContent).not.toContain("{cite");
  expect(container.querySelector(".marks")?.previousSibling?.textContent).toMatch(/small\.$/);
  expect(container.querySelectorAll('.marks[data-stale="true"]')).toHaveLength(1);
});
