import { useRef, useState } from "react";

interface DropzoneProps {
  file: File | null;
  onSelect: (file: File | null) => void;
  disabled?: boolean;
  maxMb: number;
}

export function Dropzone({ file, onSelect, disabled, maxMb }: DropzoneProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [hint, setHint] = useState<string | null>(null);

  function acceptFile(candidate: File | null) {
    if (!candidate) return;
    if (!candidate.name.toLowerCase().endsWith(".pdf")) {
      setHint("Only PDF files are supported.");
      return;
    }
    if (candidate.size > maxMb * 1024 * 1024) {
      setHint(`File is larger than ${maxMb} MB.`);
      return;
    }
    setHint(null);
    onSelect(candidate);
  }

  function formatSize(bytes: number): string {
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  if (file) {
    return (
      <div className="file-chip">
        <span className="file-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.7">
            <path d="M7 3h7l4 4v14H7z" />
            <path d="M14 3v4h4" />
          </svg>
        </span>
        <div className="file-chip-text">
          <strong title={file.name}>{file.name}</strong>
          <span>
            {formatSize(file.size)} · PDF
          </span>
        </div>
        <button
          type="button"
          className="btn-ghost btn-small"
          onClick={() => {
            setHint(null);
            onSelect(null);
          }}
          disabled={disabled}
        >
          Remove
        </button>
      </div>
    );
  }

  return (
    <div>
      <div
        className={`dropzone${dragging ? " is-dragging" : ""}`}
        onDragOver={(event) => {
          event.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          if (!disabled) acceptFile(event.dataTransfer.files?.[0] ?? null);
        }}
      >
        <div className="dropzone-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" strokeWidth="1.5">
            <path d="M7 3h7l4 4v14H7z" />
            <path d="M14 3v4h4" />
            <path d="M12 11v5M9.5 13.5 12 11l2.5 2.5" />
          </svg>
        </div>
        <p className="dropzone-title">Drop a contract PDF here</p>
        <p className="dropzone-sub">or choose a file · up to {maxMb} MB</p>
        <button
          type="button"
          className="btn-secondary btn-small"
          onClick={() => inputRef.current?.click()}
          disabled={disabled}
        >
          Choose PDF
        </button>
        <input
          ref={inputRef}
          type="file"
          accept="application/pdf,.pdf"
          className="sr-only"
          tabIndex={-1}
          onChange={(event) => {
            acceptFile(event.target.files?.[0] ?? null);
            event.target.value = "";
          }}
        />
      </div>
      {hint && (
        <p className="field-hint is-warning" role="alert">
          {hint}
        </p>
      )}
    </div>
  );
}
