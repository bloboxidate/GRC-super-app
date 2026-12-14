import type { LabelBrief } from "../types";

/** The labels of a request as small read-only chips. Labels are team-only, so for a requester the list is empty
 *  and nothing renders. Model text is shown as plain text, like everything else the team types. */
export default function LabelChips({ labels }: { labels: LabelBrief[] }) {
  if (!labels.length) return null;
  return (
    <ul className="label-chips" aria-label="Labels">
      {labels.map((l) => (
        <li key={l.id} className={l.active ? "label-chip" : "label-chip inactive"} title={l.active ? undefined : "No longer in use"}>
          {l.name}
        </li>
      ))}
    </ul>
  );
}
