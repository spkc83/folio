import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { getJSON, postJSON, type ParentQuestion, type ParentQuestions, type TableColumn } from "../lib/api";
import { dayText } from "../report/Source";

const nameOf = (c: TableColumn) => `${c.table}.${c.column}`;
const idOf = (q: ParentQuestion) => q.columns.map(nameOf).join();
const sentence = (e: unknown) => (e instanceof Error ? e.message : "The request failed.");
const useParents = (source: string) => useQuery({
  queryKey: ["parents", source],
  queryFn: () => getJSON<ParentQuestions>(`/api/model/parents?source_id=${encodeURIComponent(source)}`),
});

/** "pay.entity_id", or "18 columns, such as a and b". */
function columnsText({ columns }: ParentQuestion): string {
  if (columns.length === 1) return nameOf(columns[0]);
  const names = [...new Set(columns.map((c) => c.column))].slice(0, 2);
  return `${columns.length} columns, such as ${names.join(" and ")}`;
}

function AllColumns({ question: { columns } }: { question: ParentQuestion }) {
  if (columns.length === 1) return null;
  return (
    <details>
      <summary>Show the {columns.length} columns</summary>
      <p className="meta">{columns.map(nameOf).join(", ")}</p>
    </details>
  );
}

/** One question. The choice of Folio is already selected, and to save it is an answer too. */
function Question({ question, source, owner, onSaved }: { question: ParentQuestion; source: string; owner: boolean; onSaved: (text: string) => void }) {
  const client = useQueryClient();
  const [parent, setParent] = useState(question.choice ?? "");
  const text = columnsText(question);
  const save = useMutation({
    mutationFn: () => postJSON("/api/model/parents", { source_id: source, columns: question.columns, parent }),
    onSuccess: async () => {
      onSaved(`Saved: ${text} → ${parent}. The next discovery run uses it.`);
      await client.invalidateQueries({ queryKey: ["parents"] });
    },
  });
  return (
    <form onSubmit={(e) => { e.preventDefault(); if (parent && !save.isPending) save.mutate(); }}>
      <fieldset className="parent-question" disabled={!owner}>
        <legend>{text}</legend>
        {question.options.map((o) => (
          <label key={o.table}>
            <input type="radio" name={idOf(question)} value={o.table} checked={parent === o.table} onChange={() => setParent(o.table)} />
            <code>{o.table}</code>
            <span className="meta">{o.keys.toLocaleString("en-US")} keys{o.table === question.choice && ", Folio's choice"}</span>
          </label>
        ))}
        <button type="submit" className="chip" aria-label={`Save the table for ${text}`}>Save</button>
        {save.error && <p role="alert" className="row-error">{sentence(save.error)}</p>}
        <AllColumns question={question} />
      </fieldset>
    </form>
  );
}

/** The columns that match more than one table, for an owner to say which table is the right one. */
export function ParentQuestionsPart({ source, owner }: { source: string; owner: boolean }) {
  const parents = useParents(source);
  const [saved, setSaved] = useState<string | null>(null);
  // The saved question goes away, so the focus moves to the line that says what was saved.
  const status = useRef<HTMLParagraphElement>(null);
  if (parents.isError) return <p className="row-error" role="alert">The questions about tables cannot be read now. Reload the page to try again.</p>;
  const open = parents.data?.open ?? [];
  if (open.length === 0 && !saved) return null;
  return (
    <section>
      <h2 className="heading">Which table do these columns point to?</h2>
      {open.length > 0 && (
        <p className="meta">
          The values of these columns are in more than one table. Answer, and run discovery again, before you confirm the joins. An answer does not
          change a confirmed join.
        </p>
      )}
      <p className="meta" role="status" tabIndex={-1} ref={status}>{saved}</p>
      {open.map((q) => (
        // The choice is a part of the key: a new run can ask about the same columns with another one.
        <Question key={`${q.choice}:${idOf(q)}`} question={q} source={source} owner={owner}
          onSaved={(text) => { setSaved(text); status.current?.focus(); }} />
      ))}
    </section>
  );
}

function AnswerRow({ question, source, owner, onRemoved }: { question: ParentQuestion; source: string; owner: boolean; onRemoved: (text: string) => void }) {
  const client = useQueryClient();
  const [picked, setPicked] = useState<string | null>(null);
  const text = columnsText(question);
  const answer = question.answer ?? "";
  const parent = picked ?? answer;
  const tables = question.options.map((o) => o.table);
  const refresh = () => client.invalidateQueries({ queryKey: ["parents"] });
  const body = { source_id: source, columns: question.columns };
  const save = useMutation({
    mutationFn: () => postJSON("/api/model/parents", { ...body, parent }),
    onSuccess: async () => { await refresh(); setPicked(null); },
  });
  const remove = useMutation({
    mutationFn: () => postJSON("/api/model/parents/forget", body),
    onSuccess: async () => { onRemoved(text); await refresh(); },
  });
  const busy = save.isPending || remove.isPending;
  const error = save.error ?? remove.error;
  return (
    <tr>
      <td>{text}<AllColumns question={question} /></td>
      <td>{question.by}, {question.at && dayText(question.at)}</td>
      <td className="actions">
        <form onSubmit={(e) => { e.preventDefault(); if (!busy) save.mutate(); }}>
          <select aria-label={`Table for ${text}`} value={parent} disabled={!owner} onChange={(e) => setPicked(e.target.value)}>
            {!tables.includes(answer) && <option value={answer} disabled>{answer} (not possible now)</option>}
            {tables.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
          <button type="submit" className="chip" aria-label={`Save the table for ${text}`} disabled={!owner || busy || !tables.includes(parent)}>Save</button>
          <button type="button" className="chip" aria-label={`Remove the answer for ${text}`} disabled={!owner || busy} onClick={() => remove.mutate()}>Remove</button>
        </form>
        <p className="meta" role="status">{save.isSuccess && `Saved as ${answer}. The next discovery run uses it.`}</p>
        {error && <p role="alert" className="row-error">{sentence(error)}</p>}
      </td>
    </tr>
  );
}

/** The earlier answers about tables of one source, for an owner to change or remove. */
export function ParentAnswers({ source, owner, onRemoved }: { source: string; owner: boolean; onRemoved: () => void }) {
  const parents = useParents(source);
  const [removed, setRemoved] = useState<string | null>(null);
  const answered = parents.data?.answered ?? [];
  if (answered.length === 0 && !removed) return null;
  return (
    <>
      <p className="meta">Which table a column of {source} points to. The next discovery run uses a changed answer. It does not change a confirmed join.</p>
      <p className="meta" role="status">{removed && `The answer for ${removed} is removed. The next discovery run uses Folio's choice.`}</p>
      {answered.length > 0 && (
        <div className="table-scroll">
          <table className="data">
            <thead><tr><th scope="col">Columns</th><th scope="col">Answered</th><th scope="col">Table</th></tr></thead>
            <tbody>
              {answered.map((q) => (
                <AnswerRow key={idOf(q)} question={q} source={source} owner={owner}
                  onRemoved={(text) => { setRemoved(text); onRemoved(); }} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
