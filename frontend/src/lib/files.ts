// Client-side checks for attachments. They only save a round trip: the server applies the same limits
// (and also checks the file's content) and is the one that decides.
export const MAX_FILE_BYTES = 10 * 1024 * 1024;
export const MAX_FILES = 10;
export const ALLOWED_EXTENSIONS = [".pdf", ".eml", ".msg", ".png", ".jpg", ".jpeg", ".txt", ".csv", ".xlsx", ".docx"];
export const ACCEPT = ALLOWED_EXTENSIONS.join(",");

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10 * 1024 ? 1 : 0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/** A reason this file can't be attached, or null when it looks fine. */
export function fileProblem(file: File): string | null {
  const dot = file.name.lastIndexOf(".");
  const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
  if (!ALLOWED_EXTENSIONS.includes(ext)) return `${file.name}: that file type isn't allowed (allowed: ${ALLOWED_EXTENSIONS.join(", ")})`;
  if (file.size === 0) return `${file.name}: the file is empty`;
  if (file.size > MAX_FILE_BYTES) return `${file.name}: larger than ${MAX_FILE_BYTES / (1024 * 1024)} MB`;
  return null;
}
