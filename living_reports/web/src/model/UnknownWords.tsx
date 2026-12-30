import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type ReactNode } from "react";
import { getJSON, postJSON, type AnsweredWord, type UnknownWord, type WordRole } from "../lib/api";
import { dayText } from "../report/Source";
import { ParentAnswers } from "./ParentQuestions";

const CHOICES: [WordRole, string][] = [
  ["money", "Money"], ["quantity", "Quantity"], ["duration", "Duration"],
  ["rate", "Rate or score"], ["identifier", "Identifier"], ["technical", "Not a measure"],
];
const ANSWERS = ["word-answers"];
const FIRST_WORDS = 10;
const FIRST_COLUMNS = 4;

const useAnswers = () => useQuery({ queryKey: ANSWERS, queryFn: () => getJSON<AnsweredWord[]>("/api/model/words/answers") });

/** The columns of one word: the first few, and the others on request. */
function Columns({ names }: { names: string[] }) {
  const rest = names.slice(FIRST_COLUMNS);
  return (
    <>
      {names.slice(0, FIRST_COLUMNS).join(", ")}
      {rest.length > 0 && (
        <details>
          <summary>{rest.length} more</summary>
          {rest.join(", ")}
        </details>
      )}
    </>
  );
}

/** One word and its meaning. With `onRemoved` it is an earlier answer, which the owner can also remove. */
function WordRow({ word, detail, owner, saved, onRemoved }: { word: string; detail: ReactNode; owner: boolean; saved?: WordRole; onRemoved?: () => void }) {
  const client = useQueryClient();
  // null: the owner picked nothing since the last save, so the row shows the stored answer.
  const [picked, setPicked] = useState<WordRole | null>(null);
  const role = picked ?? saved ?? "";
  const refresh = () => client.invalidateQueries({ queryKey: ANSWERS });
  const save = useMutation({
    mutationFn: (meaning: WordRole) => postJSON("/api/model/words", { word, role: meaning }),
    onSuccess: async () => { await refresh(); setPicked(null); },
  });
  const remove = useMutation({
    mutationFn: () => postJSON("/api/model/words/forget", { word }),
    onSuccess: async () => { onRemoved?.(); await refresh(); },
  });
  const busy = save.isPending || remove.isPending;
  const error = save.error ?? remove.error;
  return (
    <tr>
      <td><code>{word}</code></td>
      <td>{detail}</td>
      <td className="actions">
        <form onSubmit={(e) => { e.preventDefault(); if (role && !busy) save.mutate(role); }}>
          <select aria-label={`Meaning of ${word}`} value={role} disabled={!owner}
            onChange={(e) => setPicked(e.target.value as WordRole)}>
            <option value="" disabled>Choose a meaning</option>
            {CHOICES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          <button type="submit" className="chip" aria-label={`Save the meaning of ${word}`} disabled={!owner || !role}>Save</button>
          {onRemoved && (
            <button type="button" className="chip" aria-label={`Remove the answer for ${word}`} disabled={!owner || busy} onClick={() => remove.mutate()}>Remove</button>
          )}
        </form>
        <p className="meta" role="status">
          {saved && (!onRemoved || save.isSuccess) && `Saved as ${CHOICES.find(([value]) => value === saved)?.[1]}. The next discovery run uses it.`}
        </p>
        {error && <p role="alert" className="row-error">{error instanceof Error ? error.message : "The request failed."}</p>}
      </td>
    </tr>
  );
}

/** The words of number columns that Folio does not know, for an owner to explain.
 *  An answered word stays in the list until the next run, so that the owner can correct it. */
export function UnknownWords({ source, owner }: { source: string; owner: boolean }) {
  const words = useQuery({
    queryKey: ["unknown-words", source],
    queryFn: () => getJSON<UnknownWord[]>(`/api/model/words?source_id=${encodeURIComponent(source)}`),
    // The server leaves out answered words, so a refetch would take a row away under the owner.
    staleTime: Infinity, gcTime: 0,
  });
  const [all, setAll] = useState(false);
  const answers = useAnswers().data ?? [];
  if (words.isError) return <p className="row-error" role="alert">The words that Folio does not know cannot be read now. Reload the page to try again.</p>;
  const items = words.data ?? [];
  if (!items.length) return null;
  return (
    <section>
      <h2 className="heading">Words Folio does not know</h2>
      <p className="meta">
        These words are in the names of number columns. Folio does not know what they measure, so it proposed no metric for them.
        Say what a word means, and the next discovery run uses your answer. The words in the most columns come first.
      </p>
      <div className="table-scroll">
        <table className="data">
          <thead><tr><th scope="col">Word</th><th scope="col">Columns</th><th scope="col">Meaning</th></tr></thead>
          <tbody>
            {(all ? items : items.slice(0, FIRST_WORDS)).map((item) => (
              <WordRow key={item.word} word={item.word} detail={<Columns names={item.columns} />} owner={owner}
                saved={answers.find((a) => a.word === item.word)?.role} />
            ))}
          </tbody>
        </table>
      </div>
      {items.length > FIRST_WORDS && (
        <button type="button" className="chip" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? "Show fewer words" : `Show all ${items.length} words`}
        </button>
      )}
    </section>
  );
}

/** Every earlier answer, for an owner to correct or remove. An answer about a word holds for every source. */
export function YourAnswers({ source, owner, runs }: { source: string; owner: boolean; runs: number }) {
  const answers = useAnswers();
  const [removed, setRemoved] = useState<string | null>(null);
  const summary = useRef<HTMLElement>(null);
  if (answers.isError) return <p className="row-error" role="alert">Your answers cannot be read now. Reload the page to try again.</p>;
  if (!answers.isSuccess) return null;
  return (
    <details className="model-import">
      <summary ref={summary}>Your answers</summary>
      <p className="meta">What owners said words in column names mean. An answer counts for every source, from the next discovery run on.</p>
      <p className="meta" role="status">{removed && `The answer for ${removed} is removed. Folio asks about it again after the next discovery run.`}</p>
      {answers.data.length === 0 ? <p className="meta">No answers about words yet.</p> : (
        <div className="table-scroll">
          <table className="data">
            <thead><tr><th scope="col">Word</th><th scope="col">Answered</th><th scope="col">Meaning</th></tr></thead>
            <tbody>
              {answers.data.map((a) => (
                <WordRow key={a.word} word={a.word} detail={`${a.by}, ${dayText(a.at)}`} owner={owner} saved={a.role}
                  // The row goes away, so the focus moves to the part that held it.
                  onRemoved={() => { setRemoved(a.word); summary.current?.focus(); }} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {source && <ParentAnswers key={`${source}-${runs}`} source={source} owner={owner} onRemoved={() => summary.current?.focus()} />}
    </details>
  );
}
