"""Upgrade an existing database in place.

There is no migration tool yet (Alembic is a later step) and the real database
holds real accounts, so changes that only ADD things are applied here at startup,
idempotently: missing columns are added and the unique/index statements use
IF NOT EXISTS. `Base.metadata.create_all` creates any brand-new tables first.
"""
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

# (table, column, column definition)
NEW_COLUMNS = [
    ("staff", "demand_id", "INTEGER REFERENCES demands(id)"),
    ("service_requests", "sla_warned_at", "DATETIME"),
    ("request_messages", "internal", "BOOLEAN NOT NULL DEFAULT 0"),
    ("accounts", "keycloak_sub", "VARCHAR(200)"),
]

# (table, statement): applied only when the table exists
INDEXES = [
    ("staff", "CREATE INDEX IF NOT EXISTS ix_staff_demand_id ON staff (demand_id)"),
    # SQLite can't add a UNIQUE column, so the uniqueness of `accounts.keycloak_sub` is this index.
    ("accounts", "CREATE UNIQUE INDEX IF NOT EXISTS ix_accounts_keycloak_sub ON accounts (keycloak_sub)"),
]

# History of "who is on whose team":
#  1. `demands.owner_staff_id` (one owner per Demand) and `staff.team_lead_id` (a SPOC reports to one demand manager).
#  2. 2026-11-18: a demand type can have several demand managers: `staff.demand_id` on the demand manager.
#  3. 2026-11-18: the demand type IS the team. SPOCs get `staff.demand_id` too (the type of the demand manager they
#     used to report to) and `team_lead_id` is no longer used.
# The old columns are left in place in old databases (dropping them is not additive) but nothing reads or writes them.
# Each copy runs exactly once, guarded by its own flag in `app_meta`, so a change the manager makes later is never
# undone at the next start.
OWNER_COPIED = "demand_owners_copied"
SPOC_COPIED = "spoc_types_copied"


def _columns(insp, table: str) -> set[str]:
    return {c["name"] for c in insp.get_columns(table)} if insp.has_table(table) else set()


def _run_once(conn, flag: str, sql: str, applicable: bool) -> bool:
    """Run `sql` once (when `applicable`: the old column it reads exists), then record `flag`. Returns True when
    `sql` ran. Never inspect the schema in here: the inspector may share this connection and roll back what has
    been written so far, so everything it is needed for is worked out before the first write."""
    if conn.execute(text("SELECT 1 FROM app_meta WHERE key = :k"), {"k": flag}).first():
        return False
    if applicable:
        conn.execute(text(sql))
    conn.execute(text("INSERT INTO app_meta (key, value) VALUES (:k, '1')"), {"k": flag})
    return applicable


# Each demand manager takes the demand type they owned.
_COPY_OWNERS = (
    "UPDATE staff SET demand_id = (SELECT d.id FROM demands d WHERE d.owner_staff_id = staff.id) "
    "WHERE demand_id IS NULL AND EXISTS (SELECT 1 FROM demands d WHERE d.owner_staff_id = staff.id)")
# Each SPOC takes the demand type of the demand manager they reported to (so this must run after the copy above).
_COPY_SPOC_TYPES = (
    "UPDATE staff SET demand_id = (SELECT l.demand_id FROM staff l WHERE l.id = staff.team_lead_id) "
    "WHERE role = 'spoc' AND demand_id IS NULL AND team_lead_id IS NOT NULL")


def ensure_schema(engine: Engine) -> list[str]:
    """Add anything missing. Returns what it changed (useful for logs and tests)."""
    changes: list[str] = []
    insp = inspect(engine)
    # Everything the inspector is needed for, before the first write (see `_run_once`).
    tables = {t: _columns(insp, t) for t in {t for t, _, _ in NEW_COLUMNS} | {t for t, _ in INDEXES} | {"staff", "demands"}}
    have = {t: insp.has_table(t) for t in tables}
    can_copy = have["staff"] and insp.has_table("app_meta")  # a bare old database gets the flag table at the next create_all
    with engine.begin() as conn:
        for table, column, ddl in NEW_COLUMNS:
            if have[table] and column not in tables[table]:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
                changes.append(f"{table}.{column}")
        for table, statement in INDEXES:
            if have[table]:
                conn.execute(text(statement))
        if can_copy:
            if _run_once(conn, OWNER_COPIED, _COPY_OWNERS, "owner_staff_id" in tables["demands"]):
                changes.append("demand owners copied to staff.demand_id")
            if _run_once(conn, SPOC_COPIED, _COPY_SPOC_TYPES, "team_lead_id" in tables["staff"]):
                changes.append("spoc teams copied to staff.demand_id")
    return changes
