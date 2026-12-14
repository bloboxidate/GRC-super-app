import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, ApiError, setUnauthorizedHandler } from "./api";
import { getDevUser, setDevUser } from "./devUser";
import { keycloakActive, keycloakLogout, startAuth } from "./keycloak";
import ChangePassword from "./pages/ChangePassword";
import Login from "./pages/Login";
import type { Capability, User } from "./types";

interface AuthState {
  user: User;
  can: (capability: Capability) => boolean;
  signOut: () => Promise<void>;
  refresh: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

type Phase = { name: "loading" } | { name: "signedOut"; notice?: string } | { name: "signedIn"; user: User };

// Who is signed in comes from the server (/api/me): the session cookie, the dev account of this tab, or, with
// Keycloak, the bearer token from the realm login (`startAuth` sends the browser to Keycloak first when needed).
export function AuthProvider({ children }: { children: ReactNode }) {
  const [phase, setPhase] = useState<Phase>({ name: "loading" });

  const refresh = useCallback(async () => {
    try {
      await startAuth();
      setPhase({ name: "signedIn", user: await api.me() });
    } catch (e) {
      if (keycloakActive()) {
        // Signed in at Keycloak but the app refused (or can't be reached): say so instead of looping back to the realm.
        setPhase({ name: "signedOut", notice: e instanceof ApiError ? e.messages.join(" ") : "Could not reach the server." });
        return;
      }
      // Development without sign-in: a remembered account that no longer exists falls back to the default one.
      if (getDevUser()) {
        setDevUser(null);
        try {
          setPhase({ name: "signedIn", user: await api.me() });
          return;
        } catch {
          /* fall through to the sign-in page */
        }
      }
      setPhase({ name: "signedOut" });
    }
  }, []);

  useEffect(() => {
    void refresh();
    // Any later 401 (expired session, signed out on another device, account deactivated) returns to sign-in.
    setUnauthorizedHandler(() => setPhase({ name: "signedOut", notice: "Your session ended. Sign in again." }));
    return () => setUnauthorizedHandler(null);
  }, [refresh]);

  const signOut = useCallback(async () => {
    if (keycloakActive()) {
      keycloakLogout(); // ends the Keycloak session too and returns here
      return;
    }
    try {
      await api.logout();
    } finally {
      setPhase({ name: "signedOut" });
    }
  }, []);

  const value = useMemo<AuthState | null>(() => {
    if (phase.name !== "signedIn") return null;
    const user = phase.user;
    return { user, can: (c) => user.capabilities.includes(c), signOut, refresh };
  }, [phase, signOut, refresh]);

  if (phase.name === "loading") return <p className="muted pad">Loading...</p>;
  if (phase.name === "signedOut")
    return <Login notice={phase.notice} onSignedIn={(user) => setPhase({ name: "signedIn", user })} />;
  if (phase.user.must_change_password)
    return <ChangePassword forced user={phase.user} onDone={refresh} onSignOut={signOut} />;
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside a signed-in AuthProvider");
  return ctx;
}

export const useUser = () => useAuth().user;
