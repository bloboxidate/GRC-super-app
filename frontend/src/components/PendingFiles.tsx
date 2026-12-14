import { useRef } from "react";
import { ACCEPT, fileProblem, formatBytes, MAX_FILES } from "../lib/files";
import { ATTACHMENT_KIND_LABELS, type AttachmentKind } from "../types";

export interface PendingFile {
  file: File;
  kind: AttachmentKind;
}

// Files chosen while filling in the form. A browser can't keep them in a saved draft, so they live in memory
// and are uploaded right after the request is created.
export default function PendingFiles({
  files,
  onChange,
  onProblem,
  defaultKind,
}: {
  files: PendingFile[];
  onChange: (files: PendingFile[]) => void;
  onProblem: (message: string | null) => void;
  defaultKind: AttachmentKind;
}) {
  const input = useRef<HTMLInputElement>(null);

  const add = (list: FileList | null) => {
    if (!list) return;
    const next = [...files];
    const problems: string[] = [];
    for (const file of Array.from(list)) {
      const problem = fileProblem(file);
      if (problem) problems.push(problem);
      else if (next.length >= MAX_FILES) problems.push(`Only ${MAX_FILES} files can be attached.`);
      else if (!next.some((f) => f.file.name === file.name && f.file.size === file.size)) next.push({ file, kind: defaultKind });
    }
    onProblem(problems.length ? problems.join(" ") : null);
    onChange(next);
    if (input.current) input.current.value = "";
  };

  return (
    <div>
      {files.length > 0 && (
        <ul className="files">
          {files.map((f, i) => (
            <li key={`${f.file.name}-${f.file.size}`}>
              <div className="file-main">
                <span className="file-name">{f.file.name}</span>
                <span className="muted small-text">{formatBytes(f.file.size)}</span>
              </div>
              <select
                aria-label={`Type of ${f.file.name}`}
                className="status-select"
                value={f.kind}
                onChange={(e) => onChange(files.map((x, j) => (j === i ? { ...x, kind: e.target.value as AttachmentKind } : x)))}
              >
                {(Object.keys(ATTACHMENT_KIND_LABELS) as AttachmentKind[]).map((k) => (
                  <option key={k} value={k}>
                    {ATTACHMENT_KIND_LABELS[k]}
                  </option>
                ))}
              </select>
              <button type="button" className="link-btn danger" onClick={() => onChange(files.filter((_, j) => j !== i))}>
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
      <label className="field">
        <span className="label">Attach files (optional)</span>
        <input ref={input} type="file" multiple accept={ACCEPT} onChange={(e) => add(e.target.files)} />
        <span className="hint">
          PDF, .eml, .msg, images, Word or Excel, up to 10 MB each. Files are sent when you submit. They are not saved in
          the draft, so choose them again if you come back later.
        </span>
      </label>
    </div>
  );
}
