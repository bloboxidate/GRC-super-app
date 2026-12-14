import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { ACCEPT, fileProblem, formatBytes, MAX_FILES } from "../lib/files";
import { dateTime } from "../lib/format";
import { ATTACHMENT_KIND_LABELS, type Attachment, type AttachmentKind } from "../types";

const errText = (e: unknown) => (e instanceof ApiError ? e.messages.join(" ") : (e as Error).message);

// The files on a request: the GRC assessment email, VA reports, screenshots. Downloads go through the
// server, which checks the viewer may open the request; nothing is served as a static file.
export default function Attachments({
  requestId,
  canAdd,
  readOnlyReason,
  onChanged,
  initialError,
}: {
  requestId: number;
  canAdd: boolean;
  readOnlyReason?: string;
  onChanged?: () => void;
  initialError?: string | null;
}) {
  const [items, setItems] = useState<Attachment[] | null>(null);
  const [kind, setKind] = useState<AttachmentKind>("assessment");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(initialError ?? null);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    api
      .attachments(requestId)
      .then(setItems)
      .catch((e) => setError(errText(e)));
  }, [requestId]);

  useEffect(load, [load]);

  const upload = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setBusy(true);
    setError(null);
    const problems: string[] = [];
    for (const file of Array.from(files)) {
      const local = fileProblem(file);
      if (local) {
        problems.push(local);
        continue;
      }
      try {
        await api.uploadAttachment(requestId, file, kind);
      } catch (e) {
        problems.push(`${file.name}: ${errText(e)}`);
      }
    }
    if (input.current) input.current.value = "";
    setBusy(false);
    if (problems.length) setError(problems.join(" "));
    load();
    onChanged?.();
  };

  const remove = async (a: Attachment) => {
    setError(null);
    try {
      await api.deleteAttachment(requestId, a.id);
      load();
      onChanged?.();
    } catch (e) {
      setError(errText(e));
    }
  };

  return (
    <section className="panel" aria-labelledby="files-title">
      <h3 id="files-title">Files</h3>
      <p className="hint">
        The GRC assessment email, vulnerability assessment reports or screenshots. Up to {MAX_FILES} files.
      </p>
      {error && (
        <p className="banner error" role="alert">
          {error}
        </p>
      )}
      {items === null && !error && <div className="skeleton-row" aria-busy="true" />}
      {items && items.length === 0 && <p className="muted">No files attached.</p>}
      {items && items.length > 0 && (
        <ul className="files">
          {items.map((a) => (
            <li key={a.id}>
              <div className="file-main">
                <button
                  type="button"
                  className="link-btn file-name"
                  onClick={() => api.downloadAttachment(requestId, a.id, a.original_name).catch((e) => setError(errText(e)))}
                >
                  {a.original_name}
                </button>
                <span className="muted small-text">
                  {ATTACHMENT_KIND_LABELS[a.kind]} · {formatBytes(a.size)} · {a.uploaded_by_name} ·{" "}
                  {dateTime.format(new Date(a.created_at))}
                </span>
              </div>
              {a.can_delete && (
                <button type="button" className="link-btn danger" onClick={() => remove(a)} aria-label={`Remove ${a.original_name}`}>
                  Remove
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {canAdd ? (
        <div className="upload-row">
          <label className="field">
            <span className="label">Type</span>
            <select value={kind} onChange={(e) => setKind(e.target.value as AttachmentKind)}>
              {(Object.keys(ATTACHMENT_KIND_LABELS) as AttachmentKind[]).map((k) => (
                <option key={k} value={k}>
                  {ATTACHMENT_KIND_LABELS[k]}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span className="label">Add files</span>
            <input ref={input} type="file" multiple accept={ACCEPT} disabled={busy} onChange={(e) => void upload(e.target.files)} />
          </label>
          {busy && <span className="muted">Uploading...</span>}
        </div>
      ) : (
        readOnlyReason && <p className="hint">{readOnlyReason}</p>
      )}
    </section>
  );
}
