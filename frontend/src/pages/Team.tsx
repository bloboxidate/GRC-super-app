import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import { useAuth } from "../auth";
import LabelsAdmin from "../components/LabelsAdmin";
import { dateOnly } from "../lib/format";
import type { Demand, Holiday, Role, Team as TeamData, TeamMember, Teams, UserAdmin } from "../types";

const errText = (e: unknown) => (e instanceof ApiError ? e.messages.join(" ") : (e as Error).message);

const ALL_ROLES: { value: Role; label: string }[] = [
  { value: "requester", label: "Requester" },
  { value: "spoc", label: "SPOC" },
  { value: "demand_manager", label: "Demand manager" },
  { value: "manager", label: "Manager" },
  { value: "auditor", label: "Auditor (read-only)" },
];

const ROLE_NAME: Partial<Record<Role, string>> = { demand_manager: "Demand manager", spoc: "SPOC" };
const NEW_TYPE = "new";

// Teams, accounts, demand types and holidays.
// A demand type (ETISALAT, superpay) IS the team: the demand managers (any number) and the SPOCs who work its
// projects. Every demand manager of a type can assign any SPOC of it. The manager creates demand managers and SPOCs,
// puts each on a demand type and can change that at any time. A demand manager sees and manages only their own type.
// The server enforces all of this too.
export default function Team() {
  const { user: me, can } = useAuth();
  const isManager = can("manage_all_roles");
  // With Keycloak, people, roles and passwords are managed there; only the demand type (the team) is edited here.
  const external = me.auth_mode === "keycloak";
  const roleChoices = ALL_ROLES.filter((r) => isManager || r.value === "requester" || r.value === "spoc");

  const [teams, setTeams] = useState<Teams | null>(null);
  const [users, setUsers] = useState<UserAdmin[]>([]);
  const [demands, setDemands] = useState<Demand[]>([]);
  const [holidays, setHolidays] = useState<Holiday[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [secret, setSecret] = useState<{ who: string; password: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [person, setPerson] = useState({ username: "", name: "", email: "", role: "spoc" as Role });
  const [typePick, setTypePick] = useState(""); // an existing demand type's id, NEW_TYPE (demand managers) or ""
  const [newTypeName, setNewTypeName] = useState("");
  const [demandName, setDemandName] = useState("");
  const [holiday, setHoliday] = useState({ day: "", name: "" });
  // Deactivated people (for example ones deleted in Keycloak) are hidden unless asked for.
  const [showInactive, setShowInactive] = useState(false);
  const shown = <T extends { active: boolean }>(list: T[]) => (showInactive ? list : list.filter((p) => p.active));
  const hiddenCount = users.filter((u) => !u.active).length;

  const load = useCallback(() => {
    Promise.all([api.teams(), api.users(), api.demands(), api.holidays()])
      .then(([t, u, d, h]) => {
        setTeams(t);
        setUsers(u);
        setDemands(d);
        setHolidays(h);
      })
      .catch((e) => setError(errText(e)));
  }, []);
  useEffect(load, [load]);

  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      load();
    } catch (e) {
      setError(errText(e));
    }
  };

  const activeTypes = demands.filter((d) => d.active);
  const setType = (accountId: number | null, demandId: number) => {
    if (accountId != null) void run(() => api.updateUser(accountId, { demand_id: demandId }));
  };

  const createAccount = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const body: Parameters<typeof api.createUser>[0] = { ...person };
      if (isManager && (person.role === "spoc" || person.role === "demand_manager")) {
        if (typePick === NEW_TYPE) body.new_demand_name = newTypeName.trim();
        else body.demand_id = Number(typePick);
      }
      const created = await api.createUser(body);
      setSecret({ who: created.user.name, password: created.temporary_password });
      setCopied(false);
      setPerson({ username: "", name: "", email: "", role: person.role });
      setNewTypeName("");
    });
  };

  const reset = (m: { account_id: number | null; name: string }) => {
    if (m.account_id == null || !window.confirm(`Reset the password for ${m.name}? They will be signed out.`)) return;
    void run(async () => {
      const r = await api.resetPassword(m.account_id!);
      setSecret({ who: m.name, password: r.temporary_password });
      setCopied(false);
    });
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(secret!.password);
      setCopied(true);
    } catch {
      /* the password is still on screen */
    }
  };

  // The demand type of a person as a select (manager only): any active type, or none yet.
  const typeSelect = (label: string, accountId: number | null, current: { id: number; name: string } | null, placeholder: string) => (
    <select
      className="status-select"
      aria-label={label}
      value={current?.id ?? ""}
      onChange={(e) => e.target.value && setType(accountId, Number(e.target.value))}
    >
      {!current && <option value="">{placeholder}</option>}
      {activeTypes.map((d) => (
        <option key={d.id} value={d.id}>
          {d.name}
        </option>
      ))}
      {current && !activeTypes.some((d) => d.id === current.id) && <option value={current.id}>{current.name} (inactive)</option>}
    </select>
  );

  const memberRow = (team: TeamData, m: TeamMember) => {
    const mine = m.staff_id === me.staff_id;
    const canManageAccount = m.account_id != null && !mine && (isManager || m.role === "spoc");
    return (
      <tr key={m.staff_id} className={m.active ? "" : "inactive-row"}>
        <td>
          {m.name}
          {mine && <span className="chip"> you</span>}
        </td>
        <td>{ROLE_NAME[m.role] ?? m.role}</td>
        <td>{m.email}</td>
        <td>{m.open_count} open</td>
        {isManager && (
          <td>
            {m.account_id != null && !mine && (
              <select
                className="status-select"
                aria-label={`Move ${m.name} to another demand type`}
                value=""
                onChange={(e) => e.target.value && setType(m.account_id, Number(e.target.value))}
              >
                <option value="">Move to...</option>
                {activeTypes
                  .filter((d) => d.id !== team.demand.id)
                  .map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}
                    </option>
                  ))}
              </select>
            )}
          </td>
        )}
        <td>
          {canManageAccount && (
            <>
              {/* With Keycloak a deleted person never signs in again, so this is how they leave the team; someone who
                  signs in again is reactivated automatically, so there is no Activate button. */}
              {(!external || m.active) && (
                <button type="button" className="link-btn" onClick={() => run(() => api.updateUser(m.account_id!, { active: !m.active }))}>
                  {m.active ? "Deactivate" : "Activate"}
                </button>
              )}
              {!external && (
                <button type="button" className="link-btn" onClick={() => reset(m)}>
                  Reset password
                </button>
              )}
            </>
          )}
        </td>
      </tr>
    );
  };

  return (
    <main className="container wide">
      <div className="page-intro">
        <h2>{isManager ? "Teams, accounts and demand types" : "Your team"}</h2>
        <p>
          {isManager
            ? "A demand type (such as ETISALAT or superpay) is a team: the demand managers and SPOCs who work its projects. A type can have several demand managers, and each of them can assign any SPOC of the type."
            : "Your team is everyone on your demand type. You and the other demand managers of the type can assign any of its SPOCs."}
        </p>
      </div>
      {external && (
        <p className="banner info">
          People, roles and passwords are managed in Keycloak. Someone appears here after they first sign in; here you put
          demand managers and SPOCs on a demand type.
        </p>
      )}
      {error && (
        <p className="banner error" role="alert">
          {error}
        </p>
      )}
      {(hiddenCount > 0 || showInactive) && (
        <label className="check-row">
          <input type="checkbox" checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} /> Show deactivated
          people ({hiddenCount})
        </label>
      )}
      {secret && (
        <div className="banner success secret" role="status">
          <div>
            <strong>Temporary password for {secret.who}:</strong> <code>{secret.password}</code>
            <div className="small-text">Shown once. They must choose their own password when they first sign in.</div>
          </div>
          <div>
            <button type="button" className="btn small" onClick={copy}>
              {copied ? "Copied" : "Copy"}
            </button>{" "}
            <button type="button" className="link-btn" onClick={() => setSecret(null)}>
              Dismiss
            </button>
          </div>
        </div>
      )}

      {teams?.teams.map((t) => (
        <section className={`panel team-card${t.active ? "" : " inactive-row"}`} key={t.demand.id}>
          <header className="team-head">
            <div>
              <h3>
                {t.demand.name}
                {!t.active && <span className="chip warn">inactive</span>}
              </h3>
              <span className="muted small-text">
                {t.managers.some((m) => m.active) ? `Demand managers: ${t.managers.filter((m) => m.active).map((m) => m.name).join(", ")}` : "No demand manager yet"} · {t.members.filter((m) => m.active).length} SPOC
                {t.members.filter((m) => m.active).length === 1 ? "" : "s"} · {t.project_count} project{t.project_count === 1 ? "" : "s"}
              </span>
            </div>
            {isManager && (
              <div className="team-demand">
                <span>
                  <button
                    type="button"
                    className="link-btn"
                    onClick={() => {
                      const name = window.prompt("Rename this demand type", t.demand.name);
                      if (name && name.trim() && name.trim() !== t.demand.name) void run(() => api.updateDemand(t.demand.id, { name: name.trim() }));
                    }}
                  >
                    Rename
                  </button>
                  <button type="button" className="link-btn" onClick={() => run(() => api.updateDemand(t.demand.id, { active: !t.active }))}>
                    {t.active ? "Deactivate" : "Activate"}
                  </button>
                </span>
              </div>
            )}
          </header>
          {!t.managers.some((m) => m.active) && (
            <p className="banner info">This demand type has no demand manager yet, so nothing can be assigned under it. Add one below.</p>
          )}
          {shown(t.managers).length + shown(t.members).length === 0 ? (
            <p className="muted">Nobody is on this demand type yet.</p>
          ) : (
            <div className="table-wrap flat">
              <table className="list">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Role</th>
                    <th>Email</th>
                    <th>Work</th>
                    {isManager && <th>Change demand type</th>}
                    <th>Account</th>
                  </tr>
                </thead>
                <tbody>
                  {shown(t.managers).map((m) => memberRow(t, m))}
                  {shown(t.members).map((m) => memberRow(t, m))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      ))}

      {isManager && teams && shown(teams.unassigned).length > 0 && (
        <section className="panel team-card">
          <h3>People without a demand type</h3>
          <p className="hint">They can't be assigned work until they are put on a demand type.</p>
          <div className="table-wrap flat">
            <table className="list">
              <tbody>
                {shown(teams.unassigned).map((m) => (
                  <tr key={m.staff_id} className={m.active ? "" : "inactive-row"}>
                    <td>{m.name}</td>
                    <td>{ROLE_NAME[m.role] ?? m.role}</td>
                    <td>{m.email}</td>
                    <td>
                      {typeSelect(`Put ${m.name} on a demand type`, m.account_id, null, "Put on a demand type...")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {!external && (
      <section className="panel">
        <h3>Create an account</h3>
        <form onSubmit={createAccount} className="inline-form first">
          <div className="grid">
            <label className="field">
              <span className="label">Username</span>
              <input required autoCapitalize="none" value={person.username} onChange={(e) => setPerson({ ...person, username: e.target.value })} />
              <span className="hint">Lowercase letters, digits, dot, dash or underscore.</span>
            </label>
            <label className="field">
              <span className="label">Full name</span>
              <input required value={person.name} onChange={(e) => setPerson({ ...person, name: e.target.value })} />
            </label>
            <label className="field">
              <span className="label">Company email</span>
              <input required type="email" value={person.email} onChange={(e) => setPerson({ ...person, email: e.target.value })} />
            </label>
            <label className="field">
              <span className="label">Role</span>
              <select
                value={person.role}
                onChange={(e) => {
                  const role = e.target.value as Role;
                  setPerson({ ...person, role });
                  setTypePick(role === "demand_manager" ? NEW_TYPE : "");
                }}
              >
                {roleChoices.map((r) => (
                  <option key={r.value} value={r.value}>
                    {r.label}
                  </option>
                ))}
              </select>
            </label>
            {isManager && (person.role === "spoc" || person.role === "demand_manager") && (
              <>
                <label className="field">
                  <span className="label">Demand type</span>
                  <select required value={typePick} onChange={(e) => setTypePick(e.target.value)}>
                    {person.role === "demand_manager" ? (
                      <option value={NEW_TYPE}>A new demand type...</option>
                    ) : (
                      <option value="">Choose a demand type</option>
                    )}
                    {activeTypes.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                </label>
                {person.role === "demand_manager" && typePick === NEW_TYPE && (
                  <label className="field">
                    <span className="label">New demand type name</span>
                    <input required value={newTypeName} onChange={(e) => setNewTypeName(e.target.value)} />
                  </label>
                )}
              </>
            )}
          </div>
          {!isManager && person.role === "spoc" && <p className="hint">A SPOC you create joins your own demand type.</p>}
          <button className="btn small" type="submit">
            Create account
          </button>
        </form>
      </section>
      )}

      {isManager && (
        <section className="panel">
          <h3>All accounts</h3>
          <div className="table-wrap flat">
            <table className="list">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Username</th>
                  <th>Role</th>
                  <th>Demand type</th>
                  <th>Account</th>
                </tr>
              </thead>
              <tbody>
                {shown(users).map((u) => {
                  const mine = u.user_id === me.id;
                  return (
                    <tr key={u.id} className={u.active ? "" : "inactive-row"}>
                      <td>
                        {u.name}
                        {mine && <span className="chip"> you</span>}
                        {u.must_change_password && <span className="chip warn">temporary password</span>}
                      </td>
                      <td className="muted">{u.username}</td>
                      <td>
                        {mine || external ? (
                          u.role_label
                        ) : (
                          <select
                            aria-label={`Role of ${u.name}`}
                            className="status-select"
                            value={u.role}
                            onChange={(e) => run(() => api.updateUser(u.id, { role: e.target.value as Role }))}
                          >
                            {ALL_ROLES.map((r) => (
                              <option key={r.value} value={r.value}>
                                {r.label}
                              </option>
                            ))}
                          </select>
                        )}
                      </td>
                      <td>
                        {u.role === "demand_manager" || u.role === "spoc"
                          ? typeSelect(`Demand type of ${u.name}`, u.id, u.demand, "No demand type")
                          : "-"}
                      </td>
                      <td>
                        {mine ? (
                          <span className="muted">Your account</span>
                        ) : (
                          <>
                            {external && <span className="muted">In Keycloak </span>}
                            {(!external || u.active) && (
                              <button type="button" className="link-btn" onClick={() => run(() => api.updateUser(u.id, { active: !u.active }))}>
                                {u.active ? "Deactivate" : "Activate"}
                              </button>
                            )}
                            {!external && (
                              <button type="button" className="link-btn" onClick={() => reset({ account_id: u.id, name: u.name })}>
                                Reset password
                              </button>
                            )}
                          </>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {isManager && (
        <section className="panel">
          <h3>New demand type</h3>
          <p className="hint">Then put its demand managers and SPOCs on it with the "Demand type" dropdowns above.</p>
          <form
            className="inline-form first"
            onSubmit={(e) => {
              e.preventDefault();
              void run(async () => {
                await api.addDemand(demandName.trim());
                setDemandName("");
              });
            }}
          >
            <div className="grid">
              <label className="field">
                <span className="label">Name</span>
                <input required value={demandName} onChange={(e) => setDemandName(e.target.value)} />
              </label>
            </div>
            <button className="btn small" type="submit">
              Add demand type
            </button>
          </form>
        </section>
      )}

      {can("manage_labels") && <LabelsAdmin />}

      <section className="panel">
        <h3>Public holidays</h3>
        <p className="hint">Skipped when counting the 3 working days. Friday and Saturday are always skipped.</p>
        <ul className="plain-list">
          {holidays.length === 0 && <li className="muted">No holidays added yet.</li>}
          {holidays.map((h) => (
            <li key={h.id}>
              <span>
                <strong>{dateOnly.format(new Date(h.day + "T00:00:00"))}</strong> {h.name}
              </span>
              <button type="button" className="link-btn danger" onClick={() => run(() => api.deleteHoliday(h.id))}>
                Remove
              </button>
            </li>
          ))}
        </ul>
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              await api.addHoliday(holiday.day, holiday.name);
              setHoliday({ day: "", name: "" });
            });
          }}
        >
          <div className="grid">
            <label className="field">
              <span className="label">Date</span>
              <input required type="date" value={holiday.day} onChange={(e) => setHoliday({ ...holiday, day: e.target.value })} />
            </label>
            <label className="field">
              <span className="label">Name</span>
              <input required value={holiday.name} onChange={(e) => setHoliday({ ...holiday, name: e.target.value })} />
            </label>
          </div>
          <button className="btn small" type="submit">
            Add holiday
          </button>
        </form>
      </section>
    </main>
  );
}
