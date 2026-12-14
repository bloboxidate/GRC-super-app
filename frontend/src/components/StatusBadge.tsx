import { STATUS_LABELS } from "../lib/format";
import type { StatusKey } from "../types";

// One place for status display. Each of the seven workflow statuses has its own
// colour class (see `.status-*` in styles.css).
export default function StatusBadge({ status, label }: { status: string; label?: string }) {
  const text = label ?? STATUS_LABELS[status as StatusKey] ?? status;
  return <span className={`badge status-${status}`}>{text}</span>;
}
