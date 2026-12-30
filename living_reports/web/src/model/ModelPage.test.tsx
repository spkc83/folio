import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, vi } from "vitest";
import { setCurrentUser, type ProposalView, type AnsweredWord, type ParentQuestion, type ParentQuestions, type SourceChange, type UnknownWord } from "../lib/api";
import { ModelPage, confirmMessage, syncMessage } from "./ModelPage";

const view = (id: string, kind: string, nodeId: string, summary: string, probe: ProposalView["probe"] = null): ProposalView => ({
  proposal: { id, status: "pending", proposed_by: "discovery", reason: "discovery:run1", change: { id: nodeId, kind, payload: {} } },
  probe, run_id: "run1", kind, node_id: nodeId, summary,
});
const PASS = { target: "fraud_loss", kind: "metric" as const, status: "pass" as const, detail: "Fraud loss: $7.5K", value: "$7.5K", sql: "SELECT 1" };
const VIEWS = [
  view("p3", "MetricBinding", "fraud_loss", "sum(orders.loss_amount)", PASS),
  view("p1", "Dataset", "orders", "main.orders, key order_id"),
  view("p2", "Field", "orders.sales_channel", "string, dimension"),
];

const RENAME: SourceChange = {
  proposal_id: "s1", title: "Column renamed? orders: loss_amount → net_loss", detail: "loss_amount is gone.",
  effects: ["orders.loss_amount reads net_loss in place of loss_amount"], affected_reports: ["r1"],
};
let changes: SourceChange[] = [];
let proposals: ProposalView[] = VIEWS;
let words: UnknownWord[] = [];
let answered: AnsweredWord[] = [];
let parents: ParentQuestions = { open: [], answered: [] };
let answer: { status: number; body: unknown } = { status: 200, body: { confirmed: [], failed: [] } };
const posts: { url: string; body: unknown }[] = [];

beforeEach(() => {
  posts.length = 0;
  changes = [];
  proposals = VIEWS;
  words = [];
  answered = [];
  parents = { open: [], answered: [] };
  answer = { status: 200, body: { confirmed: [], failed: [] } };
  setCurrentUser("omar");
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const reply = (status: number, d: unknown) => new Response(JSON.stringify(d), { status });
    if (init?.method === "POST") {
      const body = JSON.parse(init.body as string);
      posts.push({ url, body });
      if (answer.status === 200 && url.startsWith("/api/model/words")) {
        answered = answered.filter((a) => a.word !== body.word);
        if (body.role) answered = [{ ...body, by: "omar", at: "2026-01-02T10:00:00+00:00" }, ...answered];
      }
      if (answer.status === 200 && url === "/api/model/parents") {
        const [first, ...open] = [...parents.open, ...parents.answered];
        parents = { open, answered: [{ ...first, answer: body.parent, by: "omar", at: "2026-01-02T10:00:00+00:00" }] };
      }
      if (url === "/api/model/parents/forget") parents = { open: [], answered: [] };
      return reply(answer.status, answer.body);
    }
    if (url === "/api/model/proposals") return reply(200, proposals);
    if (url === "/api/model/source-changes") return reply(200, changes);
    if (url === "/api/model/words?source_id=test") return reply(200, words);
    if (url === "/api/model/words/answers") return reply(200, answered);
    if (url === "/api/model/parents?source_id=test") return reply(200, parents);
    if (url === "/api/sources") return reply(200, { sources: [{ id: "test", dialect: "duckdb" }], demo_moment: null });
    return reply(404, {});
  }));
});
afterEach(() => { vi.unstubAllGlobals(); setCurrentUser("ana"); });

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter><ModelPage /></MemoryRouter></QueryClientProvider>);
}

test("renders groups in kind order with summaries and probe text", async () => {
  show();
  await screen.findByText("Fraud loss: $7.5K");
  const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
  expect(headings).toEqual(["Datasets", "Fields", "Metrics"]);
  const row = screen.getByText("fraud_loss").closest("tr")!;
  expect(within(row).getByText("sum(orders.loss_amount)")).toBeTruthy();
  expect(within(row).getByText("Pass")).toBeTruthy();
  expect(within(row).getByRole("img", { name: "Pass" })).toBeTruthy();
});

test("confirm posts the proposal id and shows a conflict sentence", async () => {
  answer = { status: 409, body: { detail: "Confirm orders.loss_amount first" } };
  const user = userEvent.setup();
  show();
  const row = (await screen.findByText("fraud_loss")).closest("tr")!;
  await user.click(within(row).getByRole("button", { name: "Confirm" }));
  expect(posts[0]).toEqual({ url: "/api/model/proposals/confirm", body: { ids: ["p3"] } });
  expect((await within(row).findByRole("alert")).textContent).toBe("Confirm orders.loss_amount first");
});

test("rename opens an input and posts the label", async () => {
  const user = userEvent.setup();
  show();
  const row = (await screen.findByText("orders.sales_channel")).closest("tr")!;
  await user.click(within(row).getByRole("button", { name: "Rename" }));
  await user.type(within(row).getByLabelText("New label"), "Channel");
  await user.click(within(row).getByRole("button", { name: "Save" }));
  expect(posts[0]).toEqual({ url: "/api/model/proposals/p2/rename", body: { label: "Channel" } });
});

test("a dataset row has no rename", async () => {
  show();
  const row = (await screen.findByText("orders")).closest("tr")!;
  expect(within(row).queryByRole("button", { name: "Rename" })).toBeNull();
});

test("reject asks for a reason and posts it", async () => {
  const user = userEvent.setup();
  show();
  const row = (await screen.findByText("orders")).closest("tr")!;
  await user.click(within(row).getByRole("button", { name: "Reject" }));
  await user.type(within(row).getByLabelText("Reason"), "Not needed");
  await user.click(within(row).getByRole("button", { name: "Send rejection" }));
  expect(posts[0]).toEqual({ url: "/api/model/proposals/p1/reject", body: { reason: "Not needed" } });
});

test("confirm all posts ids null", async () => {
  const user = userEvent.setup();
  show();
  await screen.findByText("orders");
  await user.click(screen.getByRole("button", { name: "Confirm all" }));
  expect(posts[0]).toEqual({ url: "/api/model/proposals/confirm", body: { ids: null } });
});

test("run discovery posts the chosen source and lists what it dropped", async () => {
  answer = { status: 200, body: { id: "run2", source_id: "test", proposal_ids: [], skipped: [], dropped: [{ name: "orders_dealer", kind: "Relationship", reason: "dealers.dealer_id has 1 duplicate keys" }] } };
  const user = userEvent.setup();
  show();
  await screen.findByRole("option", { name: "test" });
  await user.click(screen.getByRole("button", { name: "Run discovery" }));
  expect(posts[0]).toEqual({ url: "/api/model/discover", body: { source_id: "test" } });
  expect(await screen.findByRole("heading", { name: "Dropped in the last run" })).toBeTruthy();
  expect(screen.getByText("dealers.dealer_id has 1 duplicate keys")).toBeTruthy();
});

test("actions are disabled for a non-owner", async () => {
  setCurrentUser("ana");
  show();
  const row = (await screen.findByText("orders.sales_channel")).closest("tr")!;
  for (const name of ["Confirm", "Rename", "Reject"]) {
    expect((within(row).getByRole("button", { name }) as HTMLButtonElement).disabled).toBe(true);
  }
  expect((screen.getByRole("button", { name: "Confirm all" }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole("button", { name: "Run discovery" }) as HTMLButtonElement).disabled).toBe(true);
});

test("import posts the document", async () => {
  answer = { status: 200, body: { run: { id: "r", source_id: "test", proposal_ids: [], skipped: [], dropped: [] }, dropped: [] } };
  const user = userEvent.setup();
  show();
  await screen.findByRole("option", { name: "test" });
  await user.click(screen.getByText("Import"));
  await user.type(screen.getByLabelText("Ossie document"), "version: 0.2.0.dev0");
  await user.click(screen.getByRole("button", { name: "Import document" }));
  expect(posts[0]).toEqual({ url: "/api/model/import", body: { source_id: "test", document: "version: 0.2.0.dev0" } });
});

test("empty state", async () => {
  proposals = [];
  show();
  expect(await screen.findByText("No proposals. Run discovery on a source, or import an Ossie document.")).toBeTruthy();
});

test("export links to the export endpoint", async () => {
  show();
  await screen.findByRole("option", { name: "test" });
  expect(screen.getByRole("link", { name: "Export" }).getAttribute("href")).toBe("/api/model/export?source_id=test");
});

test("a failed action shows its sentence as an alert", async () => {
  answer = { status: 503, body: { detail: "The language model is not available." } };
  const user = userEvent.setup();
  show();
  await screen.findByRole("option", { name: "test" });
  await user.click(screen.getByRole("button", { name: "Run discovery" }));
  expect((await screen.findByRole("alert")).textContent).toBe("The language model is not available.");
});

test("a failed proposal list shows a sentence", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response("[]", { status: url === "/api/model/proposals" ? 500 : 200 })));
  show();
  expect((await screen.findByRole("alert")).textContent).toBe("The proposals cannot be read now. Reload the page to try again.");
});

test("the owner hint names no demo user", async () => {
  setCurrentUser("ana");
  show();
  await screen.findByText("orders");
  expect(screen.getByText("Only an owner can change the model. Ask an owner to review these proposals.")).toBeTruthy();
  expect(screen.queryByText(/omar/)).toBeNull();
});

test("any owner can act on the model, not only omar", async () => {
  setCurrentUser("priya");
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><ModelPage /></MemoryRouter></QueryClientProvider>);
  await screen.findByText("main.orders, key order_id");
  expect(screen.getByRole("button", { name: "Confirm all" })).toHaveProperty("disabled", false);
  expect(screen.queryByText(/Only an owner can change the model/)).toBeNull();
});

const RUN = { source_id: "test", baseline: false, found: [], still_open: 0, withdrawn: 0, rejected_before: 0 };

test("a check of the source posts the source and says what it found", async () => {
  answer = { status: 200, body: { ...RUN, found: [{ kind: "renamed_column", title: "t", detail: "d" }], still_open: 2 } };
  const user = userEvent.setup();
  show();
  await screen.findByText("fraud_loss");
  await user.click(await screen.findByRole("button", { name: "Check for changes" }));
  expect(posts[0]).toEqual({ url: "/api/model/sync", body: { source_id: "test", include_rejected: false } });
  expect((await screen.findByText("1 change found. 2 still open.")).getAttribute("role")).toBe("status");
  expect(screen.queryByRole("button", { name: "Show rejected changes" })).toBeNull();
});

test("a rejected change can be asked for again", async () => {
  answer = { status: 200, body: { ...RUN, rejected_before: 1 } };
  const user = userEvent.setup();
  show();
  await user.click(await screen.findByRole("button", { name: "Check for changes" }));
  await user.click(await screen.findByRole("button", { name: "Show rejected changes" }));
  expect(posts[1]).toEqual({ url: "/api/model/sync", body: { source_id: "test", include_rejected: true } });
});

test("the first check explains that it saved a baseline", () => {
  expect(syncMessage({ ...RUN, baseline: true })).toMatch(/saved how this source looks now/);
  expect(syncMessage(RUN)).toBe("No new changes.");
});

test("a change in the source shows its effects, and one approval posts once", async () => {
  changes = [RENAME];
  const user = userEvent.setup();
  show();
  const card = await screen.findByRole("article", { name: RENAME.title });
  expect(within(card).getByText(RENAME.effects[0])).toBeTruthy();
  expect(within(card).getByText("1 report uses this.")).toBeTruthy();
  await user.click(within(card).getByRole("button", { name: "Approve" }));
  expect(posts).toEqual([{ url: "/api/graph/proposals/s1/confirm", body: {} }]);
});

test("a rejected change needs a reason", async () => {
  changes = [RENAME];
  const user = userEvent.setup();
  show();
  const card = await screen.findByRole("article", { name: RENAME.title });
  await user.click(within(card).getByRole("button", { name: "Reject" }));
  expect((within(card).getByRole("button", { name: "Send rejection" }) as HTMLButtonElement).disabled).toBe(true);
  await user.type(within(card).getByLabelText("Reason"), "It is a new measure");
  await user.click(within(card).getByRole("button", { name: "Send rejection" }));
  expect(posts[0]).toEqual({ url: "/api/graph/proposals/s1/reject", body: { reason: "It is a new measure" } });
});

test("a person who is not an owner cannot approve a change in the source", async () => {
  setCurrentUser("ana");
  changes = [RENAME];
  show();
  const card = await screen.findByRole("article", { name: RENAME.title });
  expect((within(card).getByRole("button", { name: "Approve" }) as HTMLButtonElement).disabled).toBe(true);
});

const TEU: UnknownWord = { word: "teu", columns: ["shipments.teu", "legs.teu"] };

test("an owner says what a word means, and the page says when it counts", async () => {
  words = [TEU];
  answer = { status: 200, body: { word: "teu", role: "quantity" } };
  const user = userEvent.setup();
  show();
  expect(await screen.findByRole("heading", { name: "Words Folio does not know" })).toBeTruthy();
  expect(screen.getByText("shipments.teu, legs.teu")).toBeTruthy();
  const select = screen.getByLabelText("Meaning of teu");
  expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(
    ["Choose a meaning", "Money", "Quantity", "Duration", "Rate or score", "Identifier", "Not a measure"]);
  const save = screen.getByRole("button", { name: "Save the meaning of teu" });
  expect(save).toHaveProperty("disabled", true);
  await user.selectOptions(select, "Quantity");
  await user.click(save);
  expect(posts).toEqual([{ url: "/api/model/words", body: { word: "teu", role: "quantity" } }]);
  expect(await screen.findByText("Saved as Quantity. The next discovery run uses it.")).toBeTruthy();
});

const answersPart = async () => within((await screen.findByText("Your answers")).closest("details")!);

test("an owner corrects an earlier answer, with no unknown words on the page", async () => {
  answered = [{ word: "teu", role: "money", by: "priya", at: "2026-01-01T10:00:00+00:00" }];
  const user = userEvent.setup();
  show();
  const part = await answersPart();
  expect(part.getByText(/^priya, /)).toBeTruthy();
  const select = part.getByLabelText("Meaning of teu") as HTMLSelectElement;
  expect(select.value).toBe("money");
  expect(part.queryByText(/^Saved as/)).toBeNull();
  await user.selectOptions(select, "Quantity");
  await user.click(part.getByRole("button", { name: "Save the meaning of teu", hidden: true }));
  expect(posts).toEqual([{ url: "/api/model/words", body: { word: "teu", role: "quantity" } }]);
  expect(await part.findByText(/^Saved as Quantity/)).toBeTruthy();
});

test("a removed answer also leaves the row of its unknown word", async () => {
  words = [TEU];
  answered = [{ word: "teu", role: "money", by: "omar", at: "2026-01-01T10:00:00+00:00" }];
  const user = userEvent.setup();
  show();
  const part = await answersPart();
  expect(await screen.findByText(/^Saved as Money/)).toBeTruthy();
  await user.click(part.getByRole("button", { name: "Remove the answer for teu", hidden: true }));
  expect(posts).toEqual([{ url: "/api/model/words/forget", body: { word: "teu" } }]);
  expect(await part.findByText("No answers about words yet.")).toBeTruthy();
  expect(part.getByText("The answer for teu is removed. Folio asks about it again after the next discovery run.")).toBeTruthy();
  expect(document.activeElement?.textContent).toBe("Your answers");
  expect((screen.getByLabelText("Meaning of teu") as HTMLSelectElement).value).toBe("");
});

test("a person who is not an owner cannot change or remove an answer", async () => {
  setCurrentUser("ana");
  answered = [{ word: "teu", role: "money", by: "omar", at: "2026-01-01T10:00:00+00:00" }];
  show();
  const part = await answersPart();
  expect(part.getByLabelText("Meaning of teu")).toHaveProperty("disabled", true);
  for (const name of ["Save the meaning of teu", "Remove the answer for teu"]) {
    expect(part.getByRole("button", { name, hidden: true })).toHaveProperty("disabled", true);
  }
});

test("an answer that fails shows its sentence in the row", async () => {
  words = [TEU];
  answer = { status: 422, body: { detail: "Give one word of 1 to 80 characters" } };
  const user = userEvent.setup();
  show();
  await user.selectOptions(await screen.findByLabelText("Meaning of teu"), "Money");
  await user.click(screen.getByRole("button", { name: "Save the meaning of teu" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Give one word of 1 to 80 characters");
  expect(screen.queryByText(/^Saved as/)).toBeNull();
});

test("a long list of words is cut, and a saved answer survives the change of its length", async () => {
  words = Array.from({ length: 12 }, (_, i) => ({ word: `w${i}`, columns: Array.from({ length: i === 11 ? 6 : 1 }, (_, c) => `t${c}.w${i}`) }));
  const user = userEvent.setup();
  show();
  await user.click(await screen.findByRole("button", { name: "Show all 12 words" }));
  const list = within(screen.getByRole("heading", { name: "Words Folio does not know" }).closest("section")!);
  expect(screen.getByText("2 more")).toBeTruthy();
  await user.selectOptions(list.getByLabelText("Meaning of w11"), "Not a measure");
  await user.click(list.getByRole("button", { name: "Save the meaning of w11" }));
  expect(posts[0].body).toEqual({ word: "w11", role: "technical" });
  await list.findByText(/^Saved as Not a measure/);
  const toggle = screen.getByRole("button", { name: "Show fewer words" });
  await user.click(toggle);
  expect(list.queryByLabelText("Meaning of w11")).toBeNull();
  await user.click(toggle);
  expect(list.getByText(/^Saved as Not a measure/)).toBeTruthy();
  expect((list.getByLabelText("Meaning of w11") as HTMLSelectElement).value).toBe("technical");
});

test("a person who is not an owner reads the words but cannot answer", async () => {
  setCurrentUser("ana");
  words = [TEU];
  show();
  expect(await screen.findByLabelText("Meaning of teu")).toHaveProperty("disabled", true);
  expect(screen.getByRole("button", { name: "Save the meaning of teu" })).toHaveProperty("disabled", true);
});

test("a source with no unknown words has no such section", async () => {
  show();
  await screen.findByText("fraud_loss");
  await screen.findByRole("option", { name: "test" });
  expect(screen.queryByRole("heading", { name: "Words Folio does not know" })).toBeNull();
});

test("a suggested join says so in words, and confirm all explains why it stays", async () => {
  proposals = [
    view("p8", "Relationship", "shipments_customers", "shipments.consignee → customers.id", { ...PASS, kind: "uniqueness", detail: "ok", suggested: true }),
    view("p9", "Relationship", "sales_stores", "sales.store_id → stores.store_id", { ...PASS, kind: "uniqueness", detail: "ok" }),
  ];
  answer = { status: 200, body: { confirmed: ["p9"], failed: [], left_out: ["p8"] } };
  const user = userEvent.setup();
  show();
  const row = (await screen.findByText("shipments_customers")).closest("tr")!;
  expect(within(row).getByText("Suggested by the model")).toBeTruthy();
  expect(screen.getAllByText("Suggested by the model")).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "Confirm all" }));
  expect((await screen.findByText(/^1 confirmed\./)).textContent).toBe(
    "1 confirmed. 1 suggested join left out, because a person must check it. Confirm or reject it in its own row.");
});

test("confirm all names what failed and counts what it left out", () => {
  expect(confirmMessage({ confirmed: [], failed: [["a", "Confirm x first"]], left_out: ["b", "c"] })).toBe(
    "0 confirmed. Not confirmed: Confirm x first. 2 suggested joins left out, because a person must check each one. Confirm or reject each one in its own row.");
});

test("confirm all says how many items wait for the next run", () => {
  const r = { confirmed: ["a"], failed: [], left_out: [] };
  expect(confirmMessage({ ...r, answered: ["b"] })).toBe(
    "1 confirmed. 1 item left out, because an owner chose another table for its column. Run discovery again to get the new one.");
  expect(confirmMessage({ ...r, answered: ["b", "c"] })).toBe(
    "1 confirmed. 2 items left out, because an owner chose another table for their columns. Run discovery again to get the new ones.");
});

test("a run shows its note", async () => {
  answer = { status: 200, body: { id: "run2", source_id: "test", proposal_ids: ["a"], skipped: [], dropped: [], note: "Names were not improved: the model did not answer" } };
  const user = userEvent.setup();
  show();
  await screen.findByRole("option", { name: "test" });
  await user.click(screen.getByRole("button", { name: "Run discovery" }));
  expect(await screen.findByText("1 proposed, 0 already in the model, 0 dropped. Names were not improved: the model did not answer.")).toBeTruthy();
});

const WELLS: ParentQuestion = {
  columns: [{ table: "core", column: "wellbore_id" }, { table: "mud", column: "well_name" }],
  options: [{ table: "wlbpoint", keys: 6276 }, { table: "overview", keys: 6303 }],
  choice: "wlbpoint", answer: null, by: null, at: null,
};
const SAVE_WELLS = "Save the table for 2 columns, such as wellbore_id and well_name";

test("an owner says which table some columns point to", async () => {
  parents = { open: [WELLS], answered: [] };
  const user = userEvent.setup();
  show();
  expect(await screen.findByRole("heading", { name: "Which table do these columns point to?" })).toBeTruthy();
  const group = within(screen.getByRole("group", { name: "2 columns, such as wellbore_id and well_name" }));
  expect(group.getByRole("radio", { name: "wlbpoint 6,276 keys, Folio's choice" })).toHaveProperty("checked", true);
  await user.click(group.getByRole("radio", { name: "overview 6,303 keys" }));
  await user.click(group.getByRole("button", { name: SAVE_WELLS }));
  expect(posts).toEqual([{ url: "/api/model/parents", body: { source_id: "test", columns: WELLS.columns, parent: "overview" } }]);
  const status = await screen.findByText("Saved: 2 columns, such as wellbore_id and well_name → overview. The next discovery run uses it.");
  expect(document.activeElement).toBe(status);
  expect((await screen.findByLabelText("Table for 2 columns, such as wellbore_id and well_name") as HTMLSelectElement).value).toBe("overview");
  expect(screen.queryByRole("radio")).toBeNull();
});

test("the lines about the next run go away after that run", async () => {
  parents = { open: [WELLS], answered: [] };
  const user = userEvent.setup();
  show();
  await user.click(await screen.findByRole("button", { name: SAVE_WELLS }));
  expect(await screen.findByText(/^Saved: 2 columns/)).toBeTruthy();
  const part = await answersPart();
  await user.click(await part.findByRole("button", { name: SAVE_WELLS, hidden: true }));
  expect(await part.findByText(/^Saved as wlbpoint/)).toBeTruthy();
  const run = { id: "run2", source_id: "test", proposal_ids: [], skipped: [], dropped: [], note: "" };
  answer = { status: 200, body: run };
  await user.click(screen.getByRole("button", { name: "Run discovery" }));
  await waitFor(() => expect(screen.queryByText(/^Saved/)).toBeNull());
  // An answer after the run shows its line again.
  answer = { status: 200, body: {} };
  await user.click(part.getByRole("button", { name: SAVE_WELLS, hidden: true }));
  expect(await part.findByText(/^Saved as wlbpoint/)).toBeTruthy();
  await user.click(part.getByRole("button", { name: /^Remove the answer for 2 columns/, hidden: true }));
  expect(await part.findByText(/is removed\./)).toBeTruthy();
  answer = { status: 200, body: run };
  await user.click(screen.getByRole("button", { name: "Run discovery" }));
  await waitFor(() => expect(part.queryByText(/is removed\./)).toBeNull());
});

test("to save the choice of Folio is an answer, and one column shows its full name", async () => {
  parents = { open: [{ ...WELLS, columns: [WELLS.columns[0]] }], answered: [] };
  const user = userEvent.setup();
  show();
  await user.click(await screen.findByRole("button", { name: "Save the table for core.wellbore_id" }));
  expect(posts[0].body).toEqual({ source_id: "test", columns: [WELLS.columns[0]], parent: "wlbpoint" });
});

test("an owner changes and removes an answer about a table", async () => {
  parents = { open: [], answered: [{ ...WELLS, answer: "gone", by: "priya", at: "2026-01-01T10:00:00+00:00" }] };
  const user = userEvent.setup();
  show();
  const select = await screen.findByLabelText("Table for 2 columns, such as wellbore_id and well_name");
  const part = await answersPart();
  // The answered table does not hold the values now, so only another table can be saved.
  expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["gone (not possible now)", "wlbpoint", "overview"]);
  const save = part.getByRole("button", { name: SAVE_WELLS, hidden: true });
  expect(save).toHaveProperty("disabled", true);
  await user.selectOptions(select, "overview");
  await user.click(save);
  expect(await part.findByText("Saved as overview. The next discovery run uses it.")).toBeTruthy();
  expect(within(select).getAllByRole("option")).toHaveLength(2);
  await user.click(part.getByRole("button", { name: /^Remove the answer for 2 columns/, hidden: true }));
  expect(posts[0].body).toEqual({ source_id: "test", columns: WELLS.columns, parent: "overview" });
  expect(posts.slice(1)).toEqual([{ url: "/api/model/parents/forget", body: { source_id: "test", columns: WELLS.columns } }]);
  expect(await part.findByText(/is removed. The next discovery run uses Folio's choice\.$/)).toBeTruthy();
  expect(document.activeElement?.textContent).toBe("Your answers");
});

test("a person who is not an owner reads the question but cannot answer it", async () => {
  setCurrentUser("ana");
  parents = { open: [WELLS], answered: [] };
  show();
  expect(await screen.findByRole("group", { name: /^2 columns/ })).toHaveProperty("disabled", true);
});

test("an answer about a table that fails shows its sentence", async () => {
  parents = { open: [WELLS], answered: [] };
  answer = { status: 422, body: { detail: "Run discovery again" } };
  const user = userEvent.setup();
  show();
  await user.click(await screen.findByRole("button", { name: SAVE_WELLS }));
  expect((await screen.findByRole("alert")).textContent).toBe("Run discovery again");
  expect(screen.queryByText(/^Saved:/)).toBeNull();
});
