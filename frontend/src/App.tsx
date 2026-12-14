import { useEffect, type ReactNode } from "react";
import { Link, Navigate, NavLink, Route, Routes, useNavigate } from "react-router-dom";
import { useAuth } from "./auth";
import CommandPalette from "./components/CommandPalette";
import DevSwitcher from "./components/DevSwitcher";
import NotificationBell from "./components/NotificationBell";
import UserMenu from "./components/UserMenu";
import AllRequests from "./pages/AllRequests";
import AssignQueue from "./pages/AssignQueue";
import ChangePassword from "./pages/ChangePassword";
import Cxo from "./pages/Cxo";
import Kpis from "./pages/Kpis";
import NewRequest from "./pages/NewRequest";
import RequestList from "./pages/RequestList";
import RequestWorkspace from "./pages/RequestWorkspace";
import SpocBoard from "./pages/SpocBoard";
import Team from "./pages/Team";
import type { Capability } from "./types";

// Where each role lands after signing in. The server enforces access; this only picks the first screen.
function RoleHome() {
  const { can } = useAuth();
  if (can("view_reports")) return <Navigate to="/reports/kpis" replace />;
  if (can("assign")) return <Navigate to="/manage" replace />;
  if (can("work_projects")) return <Navigate to="/spoc" replace />;
  return <Navigate to="/my" replace />;
}

// Routes need a capability. The server checks it again on every API call; this just avoids
// showing a screen that would only return errors.
function Gate({ need, children }: { need: Capability | Capability[]; children: ReactNode }) {
  const { can } = useAuth();
  if ((Array.isArray(need) ? need : [need]).some((c) => can(c))) return <>{children}</>;
  return (
    <main className="container">
      <h2>This area is not available to you</h2>
      <p className="muted">
        Your role doesn't include it. Go to <Link to="/">your home page</Link>.
      </p>
    </main>
  );
}

function ChangePasswordPage() {
  const { user, refresh } = useAuth();
  const navigate = useNavigate();
  return <ChangePassword user={user} onDone={async () => { await refresh(); navigate("/"); }} />;
}

export default function App() {
  const { can, user } = useAuth();
  const open = user.auth_mode === "open";

  // Tabs are told apart by their title, since every tab can be a different person.
  useEffect(() => {
    document.title = open ? `${user.name} (${user.role_label}) · Assign me a SPOC` : "Assign me a SPOC";
  }, [open, user.name, user.role_label]);

  // Roles with many navigation links (demand manager, manager) need the two-row top bar on laptop widths.
  const navLinks = [can("assign"), can("assign") || can("audit_read"), can("work_projects"), can("view_reports") || can("view_stats"), can("view_cxo"), can("manage_users"), true].filter(Boolean).length;

  return (
    <>
      <header className={`topbar${navLinks >= 5 ? " topbar--many" : ""}`}>
        <div className="container wide">
          <Link to="/" className="brand">
            <span className="brand-mark" aria-hidden="true">SP</span>
            Assign me a SPOC
          </Link>
          <nav aria-label="Main">
            {can("assign") && (
              <NavLink to="/manage" end className="navlink">
                Unassigned
              </NavLink>
            )}
            {(can("assign") || can("audit_read")) && (
              <NavLink to="/manage/all" className="navlink">
                All requests
              </NavLink>
            )}
            {can("work_projects") && (
              <NavLink to="/spoc" className="navlink">
                My assignments
              </NavLink>
            )}
            {(can("view_reports") || can("view_stats")) && (
              <NavLink to="/reports/kpis" className="navlink">
                {can("view_reports") ? "KPIs" : "Statistics"}
              </NavLink>
            )}
            {can("view_cxo") && (
              <NavLink to="/reports/cxo" className="navlink">
                CXO update
              </NavLink>
            )}
            {can("manage_users") && (
              <NavLink to="/manage/team" className="navlink">
                Team
              </NavLink>
            )}
            <NavLink to="/my" className="navlink">
              My requests
            </NavLink>
          </nav>
          <CommandPalette />
          <NotificationBell />
          <Link to="/new" className="btn small">
            New request
          </Link>
          {open ? <DevSwitcher /> : <UserMenu />}
        </div>
      </header>
      <Routes>
        <Route path="/" element={<RoleHome />} />
        <Route path="/my" element={<RequestList />} />
        <Route path="/new" element={<NewRequest />} />
        <Route path="/requests/:id" element={<RequestWorkspace />} />
        <Route path="/account/password" element={<ChangePasswordPage />} />
        <Route path="/spoc" element={<Gate need="work_projects"><SpocBoard /></Gate>} />
        <Route path="/manage" element={<Gate need="assign"><AssignQueue /></Gate>} />
        <Route path="/manage/all" element={<Gate need={["assign", "audit_read"]}><AllRequests /></Gate>} />
        <Route path="/manage/team" element={<Gate need="manage_users"><Team /></Gate>} />
        <Route path="/reports/kpis" element={<Gate need={["view_reports", "view_stats"]}><Kpis /></Gate>} />
        <Route path="/reports/cxo" element={<Gate need="view_cxo"><Cxo /></Gate>} />
        <Route
          path="*"
          element={
            <main className="container">
              <h2>Page not found</h2>
              <p className="muted">
                Go back to <Link to="/">your home page</Link>.
              </p>
            </main>
          }
        />
      </Routes>
    </>
  );
}
