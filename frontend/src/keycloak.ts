import Keycloak from "keycloak-js";

// Sign-in through Keycloak (backend AUTH_MODE=keycloak). The backend says where the realm is (/api/auth/config), so
// the same build works for any address. The browser logs in at Keycloak (authorization code + PKCE), keeps the token
// in memory only, and api.ts sends it as a bearer token. Against any other backend mode this file does nothing.

interface AuthConfig {
  mode: string;
  url?: string;
  realm?: string;
  client_id?: string;
}

let kc: Keycloak | null = null;
let starting: Promise<void> | null = null;

// Call once before the first API request. It is safe to call again (React StrictMode runs effects twice, and a second
// init() on the same Keycloak object would throw or spend the one-time login code twice).
export function startAuth(): Promise<void> {
  starting ??= (async () => {
    const res = await fetch("/api/auth/config");
    const cfg = (res.ok ? await res.json() : { mode: "local" }) as AuthConfig;
    if (cfg.mode !== "keycloak") return;
    kc = new Keycloak({ url: cfg.url!, realm: cfg.realm!, clientId: cfg.client_id! });
    // Sends the browser to Keycloak's login page when nobody is signed in; resolves once they are back.
    await kc.init({ onLoad: "login-required", pkceMethod: "S256", checkLoginIframe: false });
  })().catch((e) => {
    kc = null; // let a later call start over instead of staying stuck on this failure
    starting = null;
    throw e;
  });
  return starting;
}

export const keycloakActive = () => kc !== null;

// A token that is valid for at least the next 30 seconds (it is refreshed in the background), or null without Keycloak.
export async function accessToken(): Promise<string | null> {
  if (!kc) return null;
  try {
    await kc.updateToken(30);
  } catch {
    // The Keycloak session itself is gone (signed out elsewhere, idle too long): sign in again.
    void kc.login();
    return null;
  }
  return kc.token ?? null;
}

export const keycloakLogin = () => void kc?.login();
export const keycloakLogout = () => void kc?.logout({ redirectUri: window.location.origin });
export const keycloakAccountUrl = () => kc?.createAccountUrl() ?? null;
