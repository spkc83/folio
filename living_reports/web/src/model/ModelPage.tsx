import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import {
  DEMO_ROLES, currentUser, getJSON, postJSON,
  type ConfirmResult, type DiscoveryRun, type Dropped, type ImportResult, type ProposalView, type SourceChange, type SyncRun,
} from "../lib/api";
import { ParentQuestionsPart } from "./ParentQuestions";
import { ProposalRow } from "./ProposalRow";
import { SourceChangeCard } from "./SourceChangeCard";
import { UnknownWords, YourAnswers } from "./UnknownWords";

const GROUPS: [string, string][] = [
  ["Source", "Sources"], ["Dataset", "Datasets"], ["Field", "Fields"],
  ["Relationship", "Relationships"], ["MetricBinding", "Metrics"],
];
type SourcesState = { sources: { id: string; dialect: string }[]; demo_moment: number | null };

const count = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** What a check found, in one line. */
export function syncMessage(run: SyncRun): string {
  if (run.baseline && run.found.length === 0) return "Folio saved how this source looks now. The next check reports what changed after this.";
  const parts = [run.found.length ? `${count(run.found.length, "change")} found.` : "No new changes."];
  if (run.still_open) parts.push(`${run.still_open} still open.`);
  if (run.withdrawn) parts.push(`${run.withdrawn} withdrawn, because the source changed again.`);
  if (run.rejected_before) parts.push(`${run.rejected_before} not shown, because an owner rejected the same change before.`);
  return parts.join(" ");
}

/** What "Confirm all" did, and why some joins are still there. */
export function confirmMessage(r: ConfirmResult): string {
  const parts = [`${r.confirmed.length} confirmed.`];
  if (r.failed.length) parts.push(`Not confirmed: ${r.failed.map(([, why]) => why).join("; ")}`.replace(/\.?$/, "."));
  const left = r.left_out?.length ?? 0;
  if (left) parts.push(`${count(left, "suggested join")} left out, because a person must check ${left === 1 ? "it" : "each one"}. Confirm or reject ${left === 1 ? "it" : "each one"} in its own row.`);
  const wait = r.answered?.length ?? 0;
  if (wait) parts.push(`${count(wait, "item")} left out, because an owner chose another table for ${wait === 1 ? "its column" : "their columns"}. Run discovery again to get the new ${wait === 1 ? "one" : "ones"}.`);
  return parts.join(" ");
}

/** The model page: proposals from discovery or import, each with its probe, for a person to confirm. */
export function ModelPage() {
  const client = useQueryClient();
  const owner = DEMO_ROLES[currentUser()] === "owner";
  const proposals = useQuery({ queryKey: ["model-proposals"], queryFn: () => getJSON<ProposalView[]>("/api/model/proposals") });
  const sources = useQuery({ queryKey: ["sources"], queryFn: () => getJSON<SourcesState>("/api/sources") });
  const changes = useQuery({ queryKey: ["source-changes"], queryFn: () => getJSON<SourceChange[]>("/api/model/source-changes") });
  const [chosen, setChosen] = useState("");
  const source = chosen || sources.data?.sources?.[0]?.id || "";
  const [document, setDocument] = useState("");
  const [dropped, setDropped] = useState<Dropped[] | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rejected, setRejected] = useState(false);
  // A part of the keys below: what they say about "the next discovery run" ends with that run.
  const [runs, setRuns] = useState(0);

  const refresh = () => { for (const key of ["model-proposals", "source-changes", "parents"]) client.invalidateQueries({ queryKey: [key] }); };
  const fail = (e: unknown) => { setMessage(null); setError(e instanceof Error ? e.message : "The request failed."); };
  const afterRun = (run: DiscoveryRun) => {
    setError(null);
    setDropped(run.dropped);
    const kept = run.kept?.length ? ` The confirmed formula stays for: ${run.kept.join(", ")}.` : "";
    const before = run.rejected_before?.length ? ` ${run.rejected_before.length} not proposed, because an owner rejected the same item before.` : "";
    setMessage(`${run.proposal_ids.length} proposed, ${run.skipped.length} already in the model, ${run.dropped.length} dropped.${kept}${before}${run.note ? ` ${run.note.replace(/\.?$/, ".")}` : ""}`);
    refresh();
    client.invalidateQueries({ queryKey: ["unknown-words"] });
  };
  const discover = useMutation({ mutationFn: () => postJSON<DiscoveryRun>("/api/model/discover", { source_id: source }), onSuccess: (run) => { afterRun(run); setRuns((n) => n + 1); }, onError: fail });
  const check = useMutation({
    mutationFn: (again: boolean) => postJSON<SyncRun>("/api/model/sync", { source_id: source, include_rejected: again }),
    onSuccess: (run) => {
      setError(null);
      setMessage(syncMessage(run));
      setRejected(run.rejected_before > 0);
      client.invalidateQueries({ queryKey: ["source-changes"] });
      client.invalidateQueries({ queryKey: ["changes"] });
    },
    onError: fail,
  });
  const importDoc = useMutation({
    mutationFn: () => postJSON<ImportResult>("/api/model/import", { source_id: source, document }),
    onSuccess: (r) => afterRun(r.run), onError: fail,
  });
  const confirmAll = useMutation({
    mutationFn: () => postJSON<ConfirmResult>("/api/model/proposals/confirm", { ids: null }),
    onSuccess: (r) => {
      setError(null);
      setMessage(confirmMessage(r));
      refresh();
    },
    onError: fail,
  });
  const busy = discover.isPending || importDoc.isPending || confirmAll.isPending || check.isPending;
  const views = proposals.data ?? [];
  const found = changes.data ?? [];

  return (
    <main className="page model-page">
      <p className="meta"><Link to="/">Home</Link></p>
      <h1 className="title">Model</h1>
      <div className="model-controls">
        <label className="tier-field">
          <span className="meta">Source</span>
          <select aria-label="Source" value={source} onChange={(e) => setChosen(e.target.value)}>
            {sources.data?.sources?.map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}
          </select>
        </label>
        <button type="button" className="chip" disabled={!owner || busy || !source} onClick={() => discover.mutate()}>
          {discover.isPending ? "Running discovery…" : "Run discovery"}
        </button>
        <button type="button" className="chip" disabled={!owner || busy || !source} onClick={() => check.mutate(false)}>
          {check.isPending ? "Checking…" : "Check for changes"}
        </button>
        {rejected && (
          <button type="button" className="chip" disabled={!owner || busy || !source} onClick={() => check.mutate(true)}>Show rejected changes</button>
        )}
        <button type="button" className="chip" disabled={!owner || busy || views.length === 0} onClick={() => confirmAll.mutate()}>Confirm all</button>
        <a className="chip" href={`/api/model/export${source ? `?source_id=${encodeURIComponent(source)}` : ""}`}>Export</a>
      </div>
      {!owner && <p className="meta">Only an owner can change the model. Ask an owner to review these proposals.</p>}
      <details className="model-import">
        <summary>Import</summary>
        <form onSubmit={(e) => { e.preventDefault(); if (document.trim()) importDoc.mutate(); }}>
          <textarea aria-label="Ossie document" rows={8} value={document} onChange={(e) => setDocument(e.target.value)} />
          <button type="submit" className="chip" disabled={!owner || busy || !document.trim() || !source}>Import document</button>
        </form>
      </details>
      {message && <p className="meta" role="status">{message}</p>}
      {error && <p className="row-error" role="alert">{error}</p>}
      {proposals.isError && <p className="row-error" role="alert">The proposals cannot be read now. Reload the page to try again.</p>}
      {changes.isError && <p className="row-error" role="alert">The changes in the source cannot be read now. Reload the page to try again.</p>}
      {found.length > 0 && (
        <section>
          <h2 className="heading">Changes in the source</h2>
          {found.map((c) => <SourceChangeCard key={c.proposal_id} change={c} owner={owner} />)}
        </section>
      )}
      {source && <UnknownWords key={source} source={source} owner={owner} />}
      {source && <ParentQuestionsPart key={`parents-${source}-${runs}`} source={source} owner={owner} />}
      <YourAnswers source={source} owner={owner} runs={runs} />
      {proposals.isSuccess && views.length === 0 && found.length === 0 && (
        <p className="meta">No proposals. Run discovery on a source, or import an Ossie document.</p>
      )}
      {GROUPS.map(([kind, heading]) => {
        const rows = views.filter((v) => v.kind === kind);
        if (rows.length === 0) return null;
        return (
          <section key={kind}>
            <h2 className="heading">{heading}</h2>
            <div className="table-scroll">
              <table className="data">
                <thead><tr><th scope="col">Name</th><th scope="col">Summary</th><th scope="col">Probe</th><th scope="col">Actions</th></tr></thead>
                <tbody>{rows.map((v) => <ProposalRow key={v.proposal.id} view={v} owner={owner} />)}</tbody>
              </table>
            </div>
          </section>
        );
      })}
      {dropped && dropped.length > 0 && (
        <section>
          <h2 className="heading">Dropped in the last run</h2>
          <div className="table-scroll">
            <table className="data">
              <thead><tr><th scope="col">Name</th><th scope="col">Kind</th><th scope="col">Reason</th></tr></thead>
              <tbody>
                {dropped.map((d) => (
                  <tr key={`${d.kind}:${d.name}`}>
                    <td><code>{d.name}</code></td><td>{d.kind}</td>
                    <td><span role="img" aria-label="Fail">✗</span> {d.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </main>
  );
}
