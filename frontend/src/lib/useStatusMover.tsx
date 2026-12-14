import { useState, type ReactNode } from "react";
import { api, ApiError } from "../api";
import StatusPrompt from "../components/StatusPrompt";
import type { RequestSummary, StatusKey } from "../types";

interface PromptSpec {
  field: "message" | "note" | "reason";
  title: string;
  label: string;
  hint: string;
  confirm: string;
}

// The statuses that need a written message, note or reason before the move happens.
const PROMPTS: Partial<Record<StatusKey, PromptSpec>> = {
  pending_input: {
    field: "message",
    title: "Ask the requester for input",
    label: "Message to the requester",
    hint: "The requester is notified. The SLA clock pauses until they reply.",
    confirm: "Send and move to Pending input",
  },
  completed: {
    field: "note",
    title: "Complete this request",
    label: "What was implemented?",
    hint: "The requester will see this note.",
    confirm: "Mark as completed",
  },
  closed: {
    field: "reason",
    title: "Close this request",
    label: "Why is it being closed?",
    hint: "The requester will see this reason.",
    confirm: "Close request",
  },
};

const DESCRIPTION_PROMPT = {
  title: "Describe this project",
  label: "Small description",
  hint: "One or two sentences. The management team sees this in the CXO update. It is needed before the project leaves Initiation.",
  confirm: "Save description and continue",
};

const ON_HOLD_MESSAGE =
  "On hold is set automatically after two weeks without a reply from the requester. It can't be set by hand.";

interface Options {
  /** Called with the server's updated card after a successful move. */
  onUpdated: (updated: RequestSummary, previous: RequestSummary) => void;
  /** Called immediately for moves that need no prompt, so the UI can move the card at once. */
  onOptimistic?: (card: RequestSummary, to: StatusKey) => void;
  /** Called when the server rejects a move, or after a description was saved, so the UI can reload. */
  onRevert?: () => void;
}

type Pending = { card: RequestSummary; to: StatusKey; step: "description" | "text" };

// Shared by the board (drag and drop), the list view and the request page.
export function useStatusMover({ onUpdated, onOptimistic, onRevert }: Options) {
  const [pending, setPending] = useState<Pending | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const message = (e: unknown) => (e instanceof ApiError ? e.messages.join(" ") : (e as Error).message);

  const send = async (card: RequestSummary, to: StatusKey, text?: string) => {
    const spec = PROMPTS[to];
    const body = { to_status: to, ...(spec && text ? { [spec.field]: text } : {}) };
    const updated = await api.changeStatus(card.id, body);
    onUpdated(updated, card);
  };

  /** After any description has been handled: ask for message/note/reason, or just move. */
  const proceed = (card: RequestSummary, to: StatusKey) => {
    if (PROMPTS[to]) {
      setDialogError(null);
      setPending({ card, to, step: "text" });
      return;
    }
    setPending(null);
    onOptimistic?.(card, to);
    send(card, to).catch((e) => {
      setError(message(e));
      onRevert?.();
    });
  };

  const move = (card: RequestSummary, to: StatusKey) => {
    setError(null);
    if (card.status === to) return;
    if (card.read_only) {
      setError("This request is no longer assigned to you.");
      return;
    }
    if (to === "on_hold") {
      setError(ON_HOLD_MESSAGE);
      return;
    }
    if (card.status === "initiation" && !card.has_description) {
      setDialogError(null);
      setPending({ card, to, step: "description" });
      return;
    }
    proceed(card, to);
  };

  const confirm = async (text: string) => {
    if (!pending) return;
    setBusy(true);
    setDialogError(null);
    try {
      if (pending.step === "description") {
        await api.updateProject(pending.card.id, { description: text });
        onRevert?.(); // reload so the card shows its description state
        proceed({ ...pending.card, has_description: true }, pending.to);
      } else {
        await send(pending.card, pending.to, text);
        setPending(null);
      }
    } catch (e) {
      setDialogError(message(e));
    } finally {
      setBusy(false);
    }
  };

  const spec = pending && pending.step === "text" ? PROMPTS[pending.to] : undefined;
  let dialog: ReactNode = null;
  if (pending && pending.step === "description") {
    dialog = (
      <StatusPrompt
        key="description"
        title={`${DESCRIPTION_PROMPT.title} (${pending.card.request_ref})`}
        label={DESCRIPTION_PROMPT.label}
        hint={DESCRIPTION_PROMPT.hint}
        confirmLabel={DESCRIPTION_PROMPT.confirm}
        maxLength={500}
        error={dialogError}
        busy={busy}
        onConfirm={confirm}
        onCancel={() => setPending(null)}
      />
    );
  } else if (pending && spec) {
    dialog = (
      <StatusPrompt
        key="text"
        title={`${spec.title} (${pending.card.request_ref})`}
        label={spec.label}
        hint={spec.hint}
        confirmLabel={spec.confirm}
        error={dialogError}
        busy={busy}
        onConfirm={confirm}
        onCancel={() => setPending(null)}
      />
    );
  }

  return { move, dialog, error, clearError: () => setError(null), dialogOpen: pending !== null };
}
