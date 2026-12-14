import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

interface Props {
  title: string;
  label: string;
  hint?: string;
  confirmLabel: string;
  maxLength?: number;
  error?: string | null;
  busy?: boolean;
  onConfirm: (text: string) => void;
  onCancel: () => void;
}

// Modal that asks for the text a status change needs (a message, note or reason).
export default function StatusPrompt({ title, label, hint, confirmLabel, maxLength, error, busy, onConfirm, onCancel }: Props) {
  const [text, setText] = useState("");
  const dialogRef = useRef<HTMLDivElement>(null);
  const opener = useRef<Element | null>(document.activeElement);

  useEffect(() => {
    const previous = opener.current as HTMLElement | null;
    return () => previous?.focus?.();
  }, []);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (text.trim()) onConfirm(text.trim());
  };

  // Escape closes; Tab stays inside the dialog.
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape") onCancel();
    if (e.key !== "Tab" || !dialogRef.current) return;
    const focusable = dialogRef.current.querySelectorAll<HTMLElement>("textarea, button:not([disabled])");
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last?.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first?.focus();
    }
  };

  return (
    <div className="modal-backdrop" onMouseDown={onCancel}>
      <div
        ref={dialogRef}
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="prompt-title"
        onMouseDown={(e) => e.stopPropagation()}
        onKeyDown={onKeyDown}
      >
        <form onSubmit={submit}>
          <h3 id="prompt-title">{title}</h3>
          <label className="field" style={{ marginTop: "1rem" }}>
            <span className="label">{label}</span>
            <textarea autoFocus required rows={5} maxLength={maxLength} value={text} onChange={(e) => setText(e.target.value)} />
            {hint && <span className="hint">{hint}</span>}
          </label>
          {error && (
            <p className="banner error" role="alert">
              {error}
            </p>
          )}
          <div className="modal-actions">
            <button type="button" className="btn secondary" onClick={onCancel} disabled={busy}>
              Cancel
            </button>
            <button type="submit" className="btn" disabled={busy || !text.trim()}>
              {busy ? "Saving..." : confirmLabel}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
