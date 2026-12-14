import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { FORMS } from "../forms";
import type { RequestType } from "../types";
import { ChevronIcon, ShieldIcon } from "./Icons";

// The request types a person can start, shown as cards. Only types that have a
// form in FORMS are offered.
export default function TypeCards() {
  const [types, setTypes] = useState<RequestType[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.requestTypes().then(setTypes).catch((e: Error) => setError(e.message));
  }, []);

  if (error) return <p className="banner error">Could not load request types: {error}</p>;
  if (!types)
    return (
      <div className="type-grid" aria-busy="true">
        <div className="skeleton" />
      </div>
    );

  return (
    <div className="type-grid">
      {types
        .filter((t) => FORMS[t.key])
        .map((t) => (
          <Link key={t.key} to={`/new?type=${t.key}`} className="type-card">
            <span className="type-icon">
              <ShieldIcon />
            </span>
            <strong>{t.label}</strong>
            <span className="desc">{t.description}</span>
            <span className="go">
              Start request <ChevronIcon />
            </span>
          </Link>
        ))}
    </div>
  );
}
