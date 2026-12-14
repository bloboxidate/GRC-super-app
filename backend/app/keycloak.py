"""Sign-in through Keycloak (AUTH_MODE=keycloak).

The browser logs in at Keycloak (authorization code + PKCE) and sends the access token as
`Authorization: Bearer <jwt>`. Here the token is verified (signature from the realm's published keys, issuer,
expiry, and that it was issued to this app's client) and turned into the same `auth.User` every route already
uses, so nothing downstream changes.

Who is allowed to do what comes from the token's **realm roles** (`requester`, `spoc`, `demand_manager`, `manager`,
`auditor`); a person with none is a plain requester. The app keeps a local `accounts` + `staff` row per person
because requests, messages and assignments point at it; those rows are created and kept in step with Keycloak here
(name, email, role, active). The demand type (the team) is NOT in Keycloak: it stays on `staff.demand_id` and is
edited on the Team page, and this module never clears it for a role that keeps one.

Trust notes:
* The issuer is the browser-facing URL (KEYCLOAK_URL), because that is what Keycloak writes into the token.
  The keys are fetched from KEYCLOAK_INTERNAL_URL when set (inside Docker the backend reaches Keycloak by a different
  name than the browser does).
* An existing local account is linked to a Keycloak user by username the first time that user signs in. That is only
  safe because nobody can register themselves in the realm (self-registration is off in `keycloak/realm-grc.json`):
  whoever creates users in Keycloak is trusted to give them the right username.
"""
import logging
import os
from dataclasses import dataclass

import jwt
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import auth
from .models import Account, Staff

log = logging.getLogger("spoc.keycloak")

# Highest first: a person with several roles gets the strongest one.
ROLE_PRIORITY = [auth.MANAGER, auth.DEMAND_MANAGER, auth.SPOC, auth.AUDITOR, auth.REQUESTER]
# Not a usable password hash (the real login can't match it), for accounts that only ever sign in through Keycloak.
NO_PASSWORD = "!keycloak"


@dataclass(frozen=True)
class Settings:
    public_url: str  # what the browser (and so the token's `iss`) uses, e.g. http://localhost:8080
    internal_url: str  # what this server uses to fetch the keys
    realm: str
    client_id: str

    @property
    def issuer(self) -> str:
        return f"{self.public_url}/realms/{self.realm}"

    @property
    def jwks_url(self) -> str:
        return f"{self.internal_url}/realms/{self.realm}/protocol/openid-connect/certs"


def settings() -> Settings:
    public = os.getenv("KEYCLOAK_URL", "http://localhost:8080").strip().rstrip("/")
    internal = os.getenv("KEYCLOAK_INTERNAL_URL", "").strip().rstrip("/") or public
    return Settings(public, internal, os.getenv("KEYCLOAK_REALM", "grc").strip() or "grc",
                    os.getenv("KEYCLOAK_CLIENT_ID", "sr-tool").strip() or "sr-tool")


_jwk_clients: dict[str, jwt.PyJWKClient] = {}


def signing_key(token: str):
    """The public key that signed `token`, from the realm's key set (cached; refetched when a new key id appears)."""
    url = settings().jwks_url
    client = _jwk_clients.get(url)
    if client is None:
        client = _jwk_clients[url] = jwt.PyJWKClient(url, cache_keys=True, lifespan=3600, timeout=5)
    return client.get_signing_key_from_jwt(token).key


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail)


def decode_token(token: str) -> dict:
    """Verify the access token and return its claims, or raise a 401."""
    cfg = settings()
    try:
        key = signing_key(token)
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=cfg.issuer,
                            options={"require": ["exp", "iss", "sub"], "verify_aud": False})
    except jwt.ExpiredSignatureError:
        raise _unauthorized("Your session has expired. Sign in again.")
    except jwt.PyJWKClientConnectionError:
        log.error("Cannot reach Keycloak at %s to fetch its keys.", cfg.jwks_url)
        raise HTTPException(status_code=503, detail="The sign-in service is not reachable. Try again in a moment.")
    except jwt.PyJWTError:
        raise _unauthorized("Sign in to continue.")
    # Keycloak puts the client the token was issued to in `azp` (and the default `aud` is only "account"), so check
    # that rather than the audience: a token for some other app in the same realm must not work here.
    audience = claims.get("aud")
    audiences = [audience] if isinstance(audience, str) else list(audience or [])
    if claims.get("azp") != cfg.client_id and cfg.client_id not in audiences:
        raise _unauthorized("Sign in to continue.")
    return claims


def role_from_claims(claims: dict) -> str:
    granted = set((claims.get("realm_access") or {}).get("roles") or [])
    for role in ROLE_PRIORITY:
        if role in granted:
            return role
    return auth.REQUESTER


def _display_name(claims: dict, username: str) -> str:
    name = (claims.get("name") or "").strip()
    if not name:
        name = f"{claims.get('given_name', '')} {claims.get('family_name', '')}".strip()
    return (name or username)[:200]


def _find_or_create(db: Session, sub: str, username: str, name: str, email: str) -> Account:
    account = db.scalar(select(Account).where(Account.keycloak_sub == sub))
    if account is not None:
        return account
    account = db.scalar(select(Account).where(Account.username == username))
    if account is not None:
        if account.keycloak_sub and account.keycloak_sub != sub:
            # Same username, different Keycloak user (one was deleted and recreated, or the realm changed).
            raise _unauthorized("This username already belongs to another account. Ask a manager.")
        account.keycloak_sub = sub  # first sign-in of a person who already had an account here
        return account
    account = Account(user_id=sub, username=username, name=name, email=email, phone="", keycloak_sub=sub,
                      password_hash=NO_PASSWORD, active=True, must_change_password=False)
    db.add(account)
    db.flush()
    return account


def user_from_claims(claims: dict, db: Session) -> auth.User:
    """Make the local account and staff row match the token, and return the user for this request."""
    sub = claims["sub"]
    username = auth.normalize_username(claims.get("preferred_username") or "")
    if not username or len(username) > 60:
        raise _unauthorized("Your Keycloak account has no usable username.")
    name = _display_name(claims, username)
    email = (claims.get("email") or "").strip()[:254]
    role = role_from_claims(claims)

    try:
        account = _find_or_create(db, sub, username, name, email)
        _sync(db, account, name, email, role)
        db.commit()
    except IntegrityError:
        # Two first requests from the same new user raced; the other one created the row, so read it.
        db.rollback()
        account = _find_or_create(db, sub, username, name, email)
        _sync(db, account, name, email, role)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    staff_role, staff_id = auth.role_of(db, account.user_id)
    return auth.User(id=account.user_id, name=account.name, email=account.email, phone=account.phone,
                     role=staff_role, staff_id=staff_id, username=account.username, must_change_password=False)


def _sync(db: Session, account: Account, name: str, email: str, role: str) -> None:
    """Copy name, email, active and role from Keycloak. Writes only when something differs, so a normal request
    does not touch the database."""
    if account.name != name:
        account.name = name
    if email and account.email != email:
        account.email = email
    if not account.active:
        account.active = True  # Keycloak decides who may sign in; a disabled user never gets a token
    if account.must_change_password:
        account.must_change_password = False

    staff = db.scalar(select(Staff).where(Staff.user_id == account.user_id))
    if role == auth.REQUESTER:
        if staff is not None and staff.active:
            staff.active = False
        return
    if staff is None:
        db.add(Staff(user_id=account.user_id, name=account.name, email=account.email, role=role, active=True))
        return
    if (staff.name, staff.email, staff.role, staff.active) != (account.name, account.email, role, True):
        staff.name, staff.email, staff.role, staff.active = account.name, account.email, role, True
    # Only demand managers and SPOCs have a demand type (the team); it is kept for those and cleared for the rest.
    if role not in (auth.SPOC, auth.DEMAND_MANAGER) and staff.demand_id is not None:
        staff.demand_id = None
