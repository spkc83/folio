import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { postJSON, type SourceChange } from "../lib/api";

/** One change in a source. Approving it applies every effect in the list, or none of them. */
export function SourceChangeCard({ change, owner }: { change: SourceChange; owner: boolean }) {
  const client = useQueryClient();
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const url = `/api/graph/proposals/${change.proposal_id}`;
  const onSuccess = () => {
    for (const key of ["source-changes", "changes", "reports", "model-proposals"]) client.invalidateQueries({ queryKey: [key] });
  };
  const approve = useMutation({ mutationFn: () => postJSON(`${url}/confirm`, {}), onSuccess });
  const reject = useMutation({ mutationFn: () => postJSON(`${url}/reject`, { reason }), onSuccess });
  const off = !owner || approve.isPending || reject.isPending;
  const error = approve.error ?? reject.error;
  const reports = change.affected_reports.length;

  return (
    <article className="card change" aria-label={change.title}>
      <h3 className="change-title">{change.title}</h3>
      <p className="meta">{change.detail}</p>
      <ul className="effects">{change.effects.map((e) => <li key={e}>{e}</li>)}</ul>
      {reports > 0 && <p className="meta">{reports === 1 ? "1 report uses this." : `${reports} reports use this.`}</p>}
      {!rejecting && (
        <div className="actions">
          <button type="button" className="chip" disabled={off} onClick={() => approve.mutate()}>Approve</button>{" "}
          <button type="button" className="chip" disabled={off} onClick={() => setRejecting(true)}>Reject</button>
        </div>
      )}
      {rejecting && (
        <form onSubmit={(e) => { e.preventDefault(); if (reason.trim()) reject.mutate(); }}>
          <input aria-label="Reason" value={reason} autoFocus onChange={(e) => setReason(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Escape") setRejecting(false); }} />{" "}
          <button type="submit" className="chip" disabled={off || !reason.trim()}>Send rejection</button>{" "}
          <button type="button" className="chip" onClick={() => setRejecting(false)}>Cancel</button>
        </form>
      )}
      {error && <p role="alert" className="row-error">{error instanceof Error ? error.message : "The request failed."}</p>}
    </article>
  );
}
