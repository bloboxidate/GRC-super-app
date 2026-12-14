import type { StatusKey } from "../types";

export const STATUS_ORDER: StatusKey[] = [
  "initiation",
  "evaluation",
  "pending_input",
  "re_evaluation",
  "on_hold",
  "completed",
  "closed",
];

export const STATUS_LABELS: Record<StatusKey, string> = {
  initiation: "Initiation",
  evaluation: "Evaluation",
  pending_input: "Pending input",
  re_evaluation: "Re-evaluation",
  on_hold: "On hold",
  completed: "Completed",
  closed: "Closed",
};

export const dateTime = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
export const dateOnly = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

/** "2d 4h", "5h 10m", "12m". Calendar time, not working time. */
export function humanDuration(seconds: number): string {
  const s = Math.abs(Math.round(seconds));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  return `${Math.max(m, 1)}m`;
}

export function timeAgo(iso: string): string {
  const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
  if (seconds < 60) return "just now";
  return `${humanDuration(seconds)} ago`;
}

export const ruleText = (r: { source_ip: string; destination_ip: string; protocol: string; port: string }) =>
  `${r.source_ip} to ${r.destination_ip}, ${r.protocol} ${r.port}`;
