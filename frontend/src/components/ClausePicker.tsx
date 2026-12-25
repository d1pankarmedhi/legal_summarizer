import { useState } from "react";

interface ClausePickerProps {
  presets: string[];
  selectedPresets: string[];
  onTogglePreset: (preset: string) => void;
  customClauses: string[];
  onAddCustom: (clause: string) => void;
  onRemoveCustom: (clause: string) => void;
  total: number;
  maxClauses: number;
  disabled?: boolean;
}

export function ClausePicker({
  presets,
  selectedPresets,
  onTogglePreset,
  customClauses,
  onAddCustom,
  onRemoveCustom,
  total,
  maxClauses,
  disabled,
}: ClausePickerProps) {
  const [draft, setDraft] = useState("");
  const [hint, setHint] = useState<string | null>(null);

  function submitCustom(event?: { preventDefault?: () => void }) {
    event?.preventDefault?.();
    const value = draft.replace(/\s+/g, " ").trim();
    if (!value) return;
    if (value.length > 200) {
      setHint("Keep clauses under 200 characters.");
      return;
    }
    if (total >= maxClauses) {
      setHint(`You can summarize up to ${maxClauses} clauses per run.`);
      return;
    }
    setHint(null);
    onAddCustom(value);
    setDraft("");
  }

  return (
    <div className="clause-picker">
      <div className="preset-grid" role="group" aria-label="Suggested clauses">
        {presets.map((preset) => {
          const selected = selectedPresets.includes(preset);
          return (
            <button
              key={preset}
              type="button"
              className={`chip${selected ? " is-selected" : ""}`}
              aria-pressed={selected}
              onClick={() => onTogglePreset(preset)}
              disabled={disabled || (!selected && total >= maxClauses)}
            >
              <span className="chip-mark" aria-hidden="true">
                {selected ? "✓" : ""}
              </span>
              {preset}
            </button>
          );
        })}
      </div>

      {customClauses.length > 0 && (
        <ul className="custom-list" aria-label="Custom clauses">
          {customClauses.map((clause) => (
            <li key={clause} className="custom-item">
              <span>{clause}</span>
              <button
                type="button"
                className="remove-x"
                aria-label={`Remove ${clause}`}
                onClick={() => onRemoveCustom(clause)}
                disabled={disabled}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="custom-field">
        <label htmlFor="custom-clause" className="field-label">
          Custom clause
        </label>
        <div className="custom-form">
          <input
            id="custom-clause"
            type="text"
            className="text-input"
            placeholder="For example: Force majeure"
            value={draft}
            maxLength={200}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                submitCustom(event);
              }
            }}
            disabled={disabled || total >= maxClauses}
          />
          <button
            type="button"
            className="btn-secondary btn-small"
            onClick={() => submitCustom()}
            disabled={disabled || !draft.trim() || total >= maxClauses}
          >
            Add
          </button>
        </div>
      </div>

      <div className="clause-meta">
        <span>
          {total} of {maxClauses} clauses selected
        </span>
        {hint && (
          <span className="field-hint is-warning" role="alert">
            {hint}
          </span>
        )}
      </div>
    </div>
  );
}
