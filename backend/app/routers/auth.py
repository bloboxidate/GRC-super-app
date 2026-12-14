import os

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth, keycloak, security
from ..db import get_db
from ..models import Account
from ..schemas import ChangePasswordIn, LoginIn, UserOut

router = APIRouter(prefix="/api")


def user_out(user: auth.User) -> UserOut:
    return UserOut(
        id=user.id, username=user.username, name=user.name, email=user.email, phone=user.phone,
        role=user.role, role_label=auth.ROLE_LABELS.get(user.role, user.role), staff_id=user.staff_id,
        capabilities=user.capabilities, must_change_password=user.must_change_password,
        auth_mode=auth.auth_mode(),
    )


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        auth.COOKIE_NAME, token, httponly=True, samesite="lax",
        secure=os.getenv("COOKIE_SECURE") == "1", max_age=auth.SESSION_HOURS * 3600, path="/",
    )


@router.get("/auth/config")
def auth_config():
    """Public: how the browser should sign in. With Keycloak it says where the realm is and which client to use."""
    mode = auth.auth_mode()
    if mode != "keycloak":
        return {"mode": mode}
    cfg = keycloak.settings()
    return {"mode": mode, "url": cfg.public_url, "realm": cfg.realm, "client_id": cfg.client_id}


@router.get("/dev/personas")
def dev_personas(db: Session = Depends(get_db)):
    """Accounts the tab switcher can act as. Exists only in AUTH_MODE=open (APP_ENV=dev), where nobody signs in."""
    if auth.auth_mode() != "open" or auth.app_env() != "dev":
        raise HTTPException(status_code=404, detail="Not found")
    order = {r: i for i, r in enumerate(["manager", "demand_manager", "spoc", "auditor", "requester"])}
    rows = []
    for account in db.scalars(select(Account).where(Account.active.is_(True))).all():
        role, _ = auth.role_of(db, account.user_id)
        rows.append({"username": account.username, "name": account.name, "role": role,
                     "role_label": auth.ROLE_LABELS.get(role, role)})
    return sorted(rows, key=lambda r: (order.get(r["role"], 9), r["name"].lower()))


@router.post("/auth/login", response_model=UserOut)
def login(body: LoginIn, response: Response, db: Session = Depends(get_db)):
    if auth.auth_mode() != "local":
        raise HTTPException(status_code=501, detail="Sign in is handled by the identity provider.")
    username = auth.normalize_username(body.username)
    wait = security.throttle.seconds_locked(username)
    if wait:
        raise HTTPException(status_code=429, detail=f"Too many failed attempts. Try again in {max(1, wait // 60)} minute(s).")
    account = db.scalar(select(Account).where(Account.username == username))
    # Always run the password check (against a dummy hash if there is no such account).
    ok = security.verify_password(body.password, account.password_hash if account else None)
    if not (ok and account is not None and account.active):
        security.throttle.failed(username)
        raise HTTPException(status_code=401, detail="Incorrect username or password.")
    security.throttle.succeeded(username)
    token = auth.create_session(db, account.user_id)
    _set_cookie(response, token)
    role, staff_id = auth.role_of(db, account.user_id)
    return user_out(auth.User(
        id=account.user_id, name=account.name, email=account.email, phone=account.phone, role=role,
        staff_id=staff_id, username=account.username, must_change_password=account.must_change_password,
    ))


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = auth.token_from_request(request)
    if token:
        auth.revoke_session(db, token)
    response.delete_cookie(auth.COOKIE_NAME, path="/")


@router.post("/auth/change-password", status_code=204)
def change_password(
    body: ChangePasswordIn,
    request: Request,
    user: auth.User = Depends(auth.get_session_user),
    db: Session = Depends(get_db),
):
    if auth.auth_mode() == "keycloak":
        raise HTTPException(status_code=501, detail="Passwords are managed in Keycloak.")
    account = db.scalar(select(Account).where(Account.user_id == user.id))
    if account is None or not security.verify_password(body.current_password, account.password_hash):
        raise HTTPException(status_code=403, detail="Your current password is not correct.")
    try:
        security.check_password_policy(body.new_password)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if body.new_password == body.current_password:
        raise HTTPException(status_code=422, detail="Choose a password you have not used just now.")
    account.password_hash = security.hash_password(body.new_password)
    account.must_change_password = False
    db.commit()
    # Sign out every other device; keep this one.
    auth.revoke_user_sessions(db, user.id, keep_token=auth.token_from_request(request))
