import { dateTime, humanDuration } from "../lib/format";
import type { Sla } from "../types";

// Shows where the 3 working day SLA stands. Time left is calendar time; the due
// date (which skips Friday, Saturday and holidays) is in the tooltip.
export default function SlaChip({ sla }: { sla: Sla }) {
  const due = sla.due_at ? `Due ${dateTime.format(new Date(sla.due_at))}` : undefined;
  switch (sla.state) {
    case "running": {
      const soon = sla.at_risk || (sla.seconds_left ?? 0) < 86400;
      return (
        <span className={`sla ${soon ? "warn" : "ok"}`} title={sla.at_risk ? `At risk. ${due ?? ""}`.trim() : due}>
          {sla.at_risk ? "At risk · " : ""}
          {humanDuration(sla.seconds_left ?? 0)} left
        </span>
      );
    }
    case "overdue":
      return (
        <span className="sla bad" title={due}>
          Overdue {humanDuration(sla.seconds_left ?? 0)}
        </span>
      );
    case "paused":
      return (
        <span className="sla muted" title="The clock restarts when the requester replies">
          SLA paused
        </span>
      );
    case "not_started":
      return (
        <span className="sla muted" title="The clock starts when a SPOC is assigned">
          SLA not started
        </span>
      );
    default:
      return null;
  }
}
