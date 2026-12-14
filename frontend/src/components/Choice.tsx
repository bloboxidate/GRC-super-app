import type { ReactNode } from "react";

// Yes/No as a segmented control. Native radios underneath, so keyboard and
// screen-reader behaviour comes for free.
export function YesNoChoice({
  name,
  label,
  hint,
  value,
  onChange,
}: {
  name: string;
  label: ReactNode;
  hint?: string;
  value: boolean | null;
  onChange: (v: boolean) => void;
}) {
  return (
    <fieldset className="field">
      <legend>{label}</legend>
      {hint && <span className="hint">{hint}</span>}
      <div className="seg">
        {[true, false].map((opt) => (
          <label key={String(opt)}>
            <input
              className="visually-hidden"
              type="radio"
              name={name}
              required
              checked={value === opt}
              onChange={() => onChange(opt)}
            />
            <span>{opt ? "Yes" : "No"}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

// A small set of mutually exclusive options shown as selectable cards.
export function OptionCards<T extends string>({
  name,
  label,
  options,
  value,
  onChange,
}: {
  name: string;
  label: ReactNode;
  options: { value: T; label: string }[];
  value: T | null;
  onChange: (v: T) => void;
}) {
  return (
    <fieldset className="field">
      <legend>{label}</legend>
      <div className="opt-grid">
        {options.map((o) => (
          <label key={o.value} className="opt">
            <input
              className="visually-hidden"
              type="radio"
              name={name}
              required
              checked={value === o.value}
              onChange={() => onChange(o.value)}
            />
            <span className="opt-body">
              <span className="opt-dot" aria-hidden="true" />
              {o.label}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
