import {
  DndContext,
  DragOverlay,
  KeyboardSensor,
  PointerSensor,
  TouchSensor,
  pointerWithin,
  rectIntersection,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
  type CollisionDetection,
  type DragEndEvent,
  type DragStartEvent,
} from "@dnd-kit/core";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import LabelChips from "../components/LabelChips";
import SlaChip from "../components/SlaChip";
import StatusBadge from "../components/StatusBadge";
import { dateTime, ruleText, STATUS_LABELS, STATUS_ORDER, timeAgo } from "../lib/format";
import { useStatusMover } from "../lib/useStatusMover";
import type { Board, RequestSummary, StatusKey } from "../types";

const VIEW_KEY = "spoc:board-view";

const FAR = Number.MAX_SAFE_INTEGER;
const dueKey = (c: RequestSummary) => (c.sla.due_at ? new Date(c.sla.due_at).getTime() : FAR);
// Soonest SLA due date first, cards without a running clock after, then oldest first.
const sortCards = (cards: RequestSummary[]) =>
  [...cards].sort((a, b) => dueKey(a) - dueKey(b) || +new Date(a.created_at) - +new Date(b.created_at));

function replaceCard(board: Board, updated: RequestSummary): Board {
  const columns = {} as Board["columns"];
  for (const s of STATUS_ORDER) columns[s] = board.columns[s].filter((c) => c.id !== updated.id);
  columns[updated.status] = sortCards([...columns[updated.status], updated]);
  return { ...board, columns };
}

function moveLocal(board: Board, id: number, to: StatusKey): Board {
  const card = STATUS_ORDER.flatMap((s) => board.columns[s]).find((c) => c.id === id);
  return card ? replaceCard(board, { ...card, status: to, status_label: STATUS_LABELS[to] }) : board;
}

const collision: CollisionDetection = (args) => {
  const within = pointerWithin(args);
  return within.length ? within : rectIntersection(args);
};

// ---------- card ----------

function CardBody({ card }: { card: RequestSummary }) {
  return (
    <>
      <div className="card-top">
        <Link to={`/requests/${card.id}`} className="card-ref">
          {card.request_ref}
        </Link>
        <SlaChip sla={card.sla} />
      </div>
      <p className="card-title">{card.request_name}</p>
      <LabelChips labels={card.labels} />
      <p className="card-name">
        {card.requester_name}
        {card.project_no != null && (
          <span className="muted">
            {" "}
            · #{card.project_no}
            {card.demand ? ` ${card.demand.name}` : ""}
          </span>
        )}
      </p>
      {card.first_rule && (
        <p className="card-rule">
          {card.first_rule.source_ip} to {card.first_rule.destination_ip}
          <span className="muted">
            {" "}
            · {card.first_rule.protocol} {card.first_rule.port}
            {card.rule_count > 1 ? ` +${card.rule_count - 1} more` : ""}
          </span>
        </p>
      )}
      <div className="card-foot">
        {card.read_only && <span className="chip">Unassigned from you</span>}
        {card.status === "initiation" && !card.has_description && !card.read_only && (
          <span className="chip warn" title="Add a short description before moving this out of Initiation">
            Needs description
          </span>
        )}
        {card.last_message_role === "requester" && card.status !== "pending_input" && (
          <span className="chip reply" title="The requester wrote the last message">
            Requester replied
          </span>
        )}
        {card.status === "pending_input" && card.pending_since && (
          <span className="chip" title="Reminder after 1 week, on hold after 2">
            Waiting {timeAgo(card.pending_since).replace(" ago", "")}
          </span>
        )}
        {card.message_count > 0 && <span className="muted count">{card.message_count} msg</span>}
      </div>
    </>
  );
}

function DraggableCard({ card }: { card: RequestSummary }) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({ id: card.id, disabled: card.read_only });
  return (
    <article
      ref={setNodeRef}
      className={`card ${isDragging ? "dragging" : ""} ${card.read_only ? "readonly" : ""} ${card.sla.state === "overdue" ? "late" : ""}`}
      {...attributes}
      {...listeners}
      aria-label={`${card.request_ref}, ${card.requester_name}`}
    >
      <CardBody card={card} />
    </article>
  );
}

function Column({ status, cards }: { status: StatusKey; cards: RequestSummary[] }) {
  const locked = status === "on_hold";
  // On hold still accepts the drop so the mover can explain why it is refused,
  // instead of the card silently snapping back.
  const { setNodeRef, isOver } = useDroppable({ id: status });
  return (
    <section
      ref={setNodeRef}
      className={`column status-col-${status} ${isOver ? "over" : ""} ${locked ? "locked" : ""}`}
      aria-label={`${STATUS_LABELS[status]}, ${cards.length} requests`}
      data-status={status}
    >
      <header className="column-head">
        <h3>{STATUS_LABELS[status]}</h3>
        <span className="count-pill">{cards.length}</span>
      </header>
      {locked && <p className="hint column-hint">Set automatically after 2 weeks with no reply. Cards can't be dropped here.</p>}
      <div className="column-body">
        {cards.map((c) => (
          <DraggableCard key={c.id} card={c} />
        ))}
        {cards.length === 0 && <p className="column-empty">{locked ? "Nothing on hold" : "Drop requests here"}</p>}
      </div>
    </section>
  );
}

// ---------- list view ----------

function ListView({
  cards,
  onMove,
}: {
  cards: RequestSummary[];
  onMove: (card: RequestSummary, to: StatusKey) => void;
}) {
  return (
    <div className="table-wrap">
      <table className="list">
        <thead>
          <tr>
            <th>Request</th>
            <th>Name</th>
            <th>Requester</th>
            <th>Rule</th>
            <th>Status</th>
            <th>SLA</th>
            <th>Updated</th>
          </tr>
        </thead>
        <tbody>
          {cards.map((c) => (
            <tr key={c.id} className={c.sla.state === "overdue" ? "late-row" : ""}>
              <td>
                <Link className="ref" to={`/requests/${c.id}`}>
                  {c.request_ref}
                </Link>
              </td>
              <td>
                {c.request_name}
                <LabelChips labels={c.labels} />
              </td>
              <td>{c.requester_name}</td>
              <td>{c.first_rule ? ruleText(c.first_rule) : "-"}</td>
              <td>
                {c.read_only ? (
                  <StatusBadge status={c.status} label={`${c.status_label} (unassigned from you)`} />
                ) : (
                  <select
                    aria-label={`Status of ${c.request_ref}`}
                    className="status-select"
                    value={c.status}
                    onChange={(e) => onMove(c, e.target.value as StatusKey)}
                  >
                    {STATUS_ORDER.map((s) => (
                      <option key={s} value={s} disabled={s === "on_hold" && c.status !== "on_hold"}>
                        {STATUS_LABELS[s]}
                      </option>
                    ))}
                  </select>
                )}
              </td>
              <td>
                <SlaChip sla={c.sla} />
              </td>
              <td>{c.updated_at ? dateTime.format(new Date(c.updated_at)) : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {cards.length === 0 && <p className="empty-note">No requests match.</p>}
    </div>
  );
}

// ---------- page ----------

export default function SpocBoard() {
  const [board, setBoard] = useState<Board | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<"board" | "list">(() => {
    try {
      return localStorage.getItem(VIEW_KEY) === "list" ? "list" : "board";
    } catch {
      return "board";
    }
  });
  const [q, setQ] = useState("");
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [labelId, setLabelId] = useState(""); // "" = every label
  const [dragging, setDragging] = useState<RequestSummary | null>(null);

  const load = useCallback(() => {
    api.board().then(setBoard).catch((e: Error) => setError(e.message));
  }, []);

  const mover = useStatusMover({
    onUpdated: (updated) => setBoard((b) => (b ? replaceCard(b, updated) : b)),
    onOptimistic: (card, to) => setBoard((b) => (b ? moveLocal(b, card.id, to) : b)),
    onRevert: load,
  });

  useEffect(load, [load]);
  // Pick up assignments, requester replies and automatic holds without a manual refresh.
  useEffect(() => {
    const t = window.setInterval(() => {
      if (!dragging && !mover.dialogOpen) load();
    }, 60_000);
    return () => window.clearInterval(t);
  }, [load, dragging, mover.dialogOpen]);

  const chooseView = (v: "board" | "list") => {
    setView(v);
    try {
      localStorage.setItem(VIEW_KEY, v);
    } catch {
      /* ignore */
    }
  };

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 200, tolerance: 8 } }),
    useSensor(KeyboardSensor),
  );

  const visible = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const match = (c: RequestSummary) =>
      (!overdueOnly || c.sla.state === "overdue") &&
      (!labelId || c.labels.some((l) => l.id === Number(labelId))) &&
      (!needle ||
        [c.request_ref, c.request_name, c.requester_name, c.requester_email, c.first_rule?.source_ip, c.first_rule?.destination_ip]
          .join(" ")
          .toLowerCase()
          .includes(needle));
    return board
      ? (Object.fromEntries(STATUS_ORDER.map((s) => [s, board.columns[s].filter(match)])) as Board["columns"])
      : null;
  }, [board, q, overdueOnly, labelId]);

  // The label filter offers the labels that appear on the requests in front of you.
  const labelOptions = useMemo(() => {
    const seen = new Map<number, string>();
    if (board) for (const s of STATUS_ORDER) for (const c of board.columns[s]) for (const l of c.labels) seen.set(l.id, l.name);
    return [...seen.entries()].sort((a, b) => a[1].localeCompare(b[1]));
  }, [board]);

  const all = useMemo(() => (visible ? sortCards(STATUS_ORDER.flatMap((s) => visible[s])) : []), [visible]);
  const total = board ? STATUS_ORDER.reduce((n, s) => n + board.columns[s].length, 0) : 0;
  const overdue = board ? STATUS_ORDER.flatMap((s) => board.columns[s]).filter((c) => c.sla.state === "overdue").length : 0;

  const onDragStart = (e: DragStartEvent) => {
    mover.clearError();
    const id = Number(e.active.id);
    setDragging(STATUS_ORDER.flatMap((s) => board?.columns[s] ?? []).find((c) => c.id === id) ?? null);
  };
  const onDragEnd = (e: DragEndEvent) => {
    const card = dragging;
    setDragging(null);
    if (card && e.over) mover.move(card, e.over.id as StatusKey);
  };

  return (
    <main className="container wide">
      <div className="board-head">
        <div>
          <h2>My assignments</h2>
          <p className="muted">
            {board ? `${total} request${total === 1 ? "" : "s"}` : "Loading"}
            {overdue > 0 && <span className="overdue-note"> · {overdue} overdue</span>}
          </p>
        </div>
        <div className="board-tools">
          <input
            type="search"
            aria-label="Search requests"
            placeholder="Search by reference, name or IP"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          {labelOptions.length > 0 && (
            <select aria-label="Label" value={labelId} onChange={(e) => setLabelId(e.target.value)}>
              <option value="">All labels</option>
              {labelOptions.map(([id, name]) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          )}
          <label className="toggle">
            <input type="checkbox" checked={overdueOnly} onChange={(e) => setOverdueOnly(e.target.checked)} />
            Overdue only
          </label>
          <div className="tabs" role="group" aria-label="View">
            <button type="button" aria-pressed={view === "board"} onClick={() => chooseView("board")}>
              Board
            </button>
            <button type="button" aria-pressed={view === "list"} onClick={() => chooseView("list")}>
              List
            </button>
          </div>
        </div>
      </div>

      {(error || mover.error) && (
        <p className="banner error" role="alert">
          {error ?? mover.error}
        </p>
      )}

      {!board && !error && <div className="skeleton-row" aria-busy="true" />}

      {visible && view === "board" && (
        <DndContext
          sensors={sensors}
          collisionDetection={collision}
          onDragStart={onDragStart}
          onDragEnd={onDragEnd}
          onDragCancel={() => setDragging(null)}
        >
          <div className="board" role="list">
            {STATUS_ORDER.map((s) => (
              <Column key={s} status={s} cards={visible[s]} />
            ))}
          </div>
          <DragOverlay>
            {dragging ? (
              <article className="card overlay">
                <CardBody card={dragging} />
              </article>
            ) : null}
          </DragOverlay>
        </DndContext>
      )}

      {visible && view === "list" && <ListView cards={all} onMove={mover.move} />}

      {board && total === 0 && (
        <div className="empty" style={{ marginTop: "1rem" }}>
          <strong>Nothing assigned to you yet</strong>
          <p className="muted">
            A manager assigns requests to you. They will appear here as soon as that happens.
          </p>
        </div>
      )}

      {mover.dialog}
    </main>
  );
}
