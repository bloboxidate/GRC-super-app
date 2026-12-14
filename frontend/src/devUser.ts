// Development only (backend AUTH_MODE=open, no sign-in): which account THIS browser tab acts as.
// It lives in sessionStorage, which is per tab, so every tab can be a different role at the same time.
// Open a tab as someone with  http://localhost:5173/?as=sara  (the parameter is stored, then removed from the address).
// Against a backend that has the real sign-in on, none of this is used.
const KEY = "spoc:dev-user";

export function getDevUser(): string | null {
  try {
    return sessionStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function setDevUser(username: string | null): void {
  try {
    if (username) sessionStorage.setItem(KEY, username);
    else sessionStorage.removeItem(KEY);
  } catch {
    /* storage blocked: the backend's default account is used */
  }
}

// Runs once when the page loads, before anything calls the API.
export function adoptUserFromAddress(): void {
  try {
    const url = new URL(window.location.href);
    const as = url.searchParams.get("as");
    if (as === null) return;
    setDevUser(as.trim().toLowerCase() || null);
    url.searchParams.delete("as");
    window.history.replaceState(null, "", url.pathname + url.search + url.hash);
  } catch {
    /* ignore */
  }
}

export const tabLink = (username: string) => `/?as=${encodeURIComponent(username)}`;
