import { useEffect, useMemo, useRef, useState } from "react";
import { fetchHealth, summarizeDocument, uploadDocument } from "./api";
import { ClausePicker } from "./components/ClausePicker";
import { Dropzone } from "./components/Dropzone";
import { Outline } from "./components/Outline";
import { Stepper } from "./components/Stepper";
import { SummaryCard } from "./components/SummaryCard";
import type { ClauseResult, DocumentMeta, Health, JobEvent } from "./types";

const PRESETS = [
  "Early termination",
  "Indemnification",
  "Insurance",
  "Payment terms",
  "Governing law",
  "Confidentiality",
];
const MAX_CLAUSES = 8;
const DEFAULT_SELECTED = ["Early termination", "Indemnification", "Insurance"];

type Phase = "idle" | "uploading" | "streaming" | "done" | "error";
type CardStatus = "pending" | "streaming" | "done";

interface IndexedInfo {
  chunk_count: number;
  section_count: number;
  cached: boolean;
}

function fileToken(file: File): string {
  return `${file.name}:${file.size}:${file.lastModified}`;
}

function pendingResults(clauses: string[]): ClauseResult[] {
  return clauses.map((clause, index) => ({
    index,
    clause,
    summary: "",
    found: true,
    citations: [],
    mode: "pending",
    cached: false,
    timings: {},
    error: null,
  }));
}

function formatMs(value: number): string {
  if (value >= 1000) return `${(value / 1000).toFixed(2)} s`;
  return `${Math.round(value)} ms`;
}

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [healthError, setHealthError] = useState(false);

  const [file, setFile] = useState<File | null>(null);
  const [uploadedToken, setUploadedToken] = useState<string | null>(null);
  const [selectedPresets, setSelectedPresets] = useState<string[]>(DEFAULT_SELECTED);
  const [customClauses, setCustomClauses] = useState<string[]>([]);

  const [phase, setPhase] = useState<Phase>("idle");
  const [stage, setStage] = useState("queued");
  const [stageMessage, setStageMessage] = useState("");
  const [doc, setDoc] = useState<DocumentMeta | null>(null);
  const [indexed, setIndexed] = useState<IndexedInfo | null>(null);
  const [provider, setProvider] = useState<{ name: string; model: string } | null>(null);
  const [results, setResults] = useState<ClauseResult[]>([]);
  const [cardStatus, setCardStatus] = useState<Record<number, CardStatus>>({});
  const [timings, setTimings] = useState<Record<string, number>>({});
  const [jobError, setJobError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [connectionNote, setConnectionNote] = useState(false);

  const esRef = useRef<EventSource | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchHealth()
      .then((data) => {
        if (!cancelled) setHealth(data);
      })
      .catch(() => {
        if (!cancelled) setHealthError(true);
      });
    return () => {
      cancelled = true;
      esRef.current?.close();
    };
  }, []);

  const allClauses = useMemo(() => {
    const output: string[] = [];
    const seen = new Set<string>();
    for (const clause of [...selectedPresets, ...customClauses]) {
      const clean = clause.replace(/\s+/g, " ").trim();
      const key = clean.toLowerCase();
      if (!key || seen.has(key)) continue;
      seen.add(key);
      output.push(clean);
      if (output.length >= MAX_CLAUSES) break;
    }
    return output;
  }, [selectedPresets, customClauses]);

  const busy = phase === "uploading" || phase === "streaming";
  const activeProvider =
    provider ?? (health ? { name: health.llm.provider, model: health.llm.model } : null);
  const canReuseDocument = doc !== null && file !== null && uploadedToken === fileToken(file);

  function closeStream() {
    esRef.current?.close();
    esRef.current = null;
  }

  function resetRun() {
    closeStream();
    setPhase("idle");
    setStage("queued");
    setStageMessage("");
    setDoc(null);
    setIndexed(null);
    setProvider(null);
    setResults([]);
    setCardStatus({});
    setTimings({});
    setJobError(null);
    setActionError(null);
    setConnectionNote(false);
    setUploadedToken(null);
  }

  function handleSelectFile(next: File | null) {
    setActionError(null);
    if (!next) {
      setFile(null);
      return;
    }
    if (uploadedToken && fileToken(next) !== uploadedToken) {
      resetRun();
    } else if (!uploadedToken) {
      setResults([]);
      setDoc(null);
      setPhase("idle");
      setJobError(null);
    }
    setFile(next);
  }

  function togglePreset(preset: string) {
    setSelectedPresets((previous) => {
      if (previous.includes(preset)) return previous.filter((item) => item !== preset);
      if (allClauses.length >= MAX_CLAUSES) return previous;
      return [...previous, preset];
    });
  }

  function addCustom(clause: string) {
    if (allClauses.some((item) => item.toLowerCase() === clause.toLowerCase())) return;
    if (allClauses.length >= MAX_CLAUSES) return;
    setCustomClauses((previous) => [...previous, clause]);
  }

  function removeCustom(clause: string) {
    setCustomClauses((previous) => previous.filter((item) => item !== clause));
  }

  function attachStream(jobId: string) {
    closeStream();
    const source = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/stream`);
    esRef.current = source;
    let finished = false;

    source.onopen = () => setConnectionNote(false);

    source.onmessage = (message) => {
      let event: JobEvent;
      try {
        event = JSON.parse(message.data) as JobEvent;
      } catch {
        return;
      }
      setConnectionNote(false);

      switch (event.type) {
        case "status": {
          if (event.stage) setStage(event.stage);
          setStageMessage(event.message ?? "");
          break;
        }
        case "provider": {
          if (event.provider) setProvider(event.provider);
          break;
        }
        case "document": {
          if (event.document) setDoc(event.document);
          break;
        }
        case "indexed": {
          setIndexed({
            chunk_count: Number(event.chunk_count ?? 0),
            section_count: Number(event.section_count ?? 0),
            cached: Boolean(event.cached),
          });
          break;
        }
        case "clause_start": {
          const index = Number(event.index);
          setCardStatus((previous) => ({ ...previous, [index]: "streaming" }));
          break;
        }
        case "clause_delta": {
          const index = Number(event.index);
          const delta = String(event.delta ?? "");
          setCardStatus((previous) =>
            previous[index] === "done" ? previous : { ...previous, [index]: "streaming" },
          );
          setResults((previous) =>
            previous.map((result) =>
              result.index === index ? { ...result, summary: result.summary + delta } : result,
            ),
          );
          break;
        }
        case "clause_done": {
          const updated: ClauseResult = {
            index: Number(event.index),
            clause: String(event.clause ?? ""),
            summary: String(event.summary ?? ""),
            found: event.found !== false,
            citations: Array.isArray(event.citations) ? event.citations : [],
            mode: String(event.mode ?? "pending"),
            cached: Boolean(event.cached),
            timings: event.timings ?? {},
            error: typeof event.error === "string" ? event.error : null,
          };
          setResults((previous) => {
            if (previous.some((result) => result.index === updated.index)) {
              return previous.map((result) =>
                result.index === updated.index ? updated : result,
              );
            }
            return [...previous, updated].sort((a, b) => a.index - b.index);
          });
          setCardStatus((previous) => ({ ...previous, [updated.index]: "done" }));
          break;
        }
        case "done": {
          setTimings(event.timings ?? {});
          setPhase("done");
          setStage("done");
          finished = true;
          source.close();
          if (esRef.current === source) esRef.current = null;
          break;
        }
        case "error": {
          const message = String(event.message ?? "The job failed.");
          setJobError(message);
          setPhase("error");
          setResults((previous) =>
            previous.map((result) =>
              !result.summary && !result.error ? { ...result, error: message } : result,
            ),
          );
          setCardStatus((previous) =>
            Object.fromEntries(
              Object.keys(previous).map((key) => [key, "done" as CardStatus]),
            ),
          );
          finished = true;
          source.close();
          if (esRef.current === source) esRef.current = null;
          break;
        }
      }
    };

    source.onerror = () => {
      if (!finished) setConnectionNote(true);
    };
  }

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (busy) return;
    setActionError(null);
    if (!file) {
      setActionError("Choose a contract PDF first.");
      return;
    }
    if (!allClauses.length) {
      setActionError("Select or add at least one clause.");
      return;
    }

    closeStream();
    setJobError(null);
    setConnectionNote(false);
    setTimings({});
    setIndexed(null);

    const initial = pendingResults(allClauses);
    setResults(initial);
    setCardStatus(
      Object.fromEntries(allClauses.map((_, index) => [index, "pending" as CardStatus])),
    );

    const reuse = canReuseDocument && doc !== null;
    setPhase("uploading");
    setStage("queued");
    setStageMessage(reuse ? "Queuing clauses on indexed document" : "Uploading PDF");

    try {
      const job = reuse
        ? await summarizeDocument(doc.id, allClauses)
        : await uploadDocument(file, allClauses);
      if (!reuse) setUploadedToken(fileToken(file));
      setPhase("streaming");
      attachStream(job.job_id);
    } catch (error) {
      const message = error instanceof Error ? error.message : "Upload failed.";
      setActionError(message);
      setJobError(message);
      setPhase("error");
      setResults(initial.map((result) => ({ ...result, error: message })));
      setCardStatus(
        Object.fromEntries(allClauses.map((_, index) => [index, "done" as CardStatus])),
      );
    }
  }

  function downloadReport() {
    if (!doc) return;
    const lines: string[] = [
      "# ClauseSense report",
      "",
      `**Document:** ${doc.filename}`,
      `**Pages:** ${doc.page_count} · **Sections:** ${doc.section_count} · **Chunks:** ${doc.chunk_count}`,
      `**Generated:** ${new Date().toLocaleString()}`,
      "",
    ];
    for (const result of results) {
      lines.push(`## ${result.clause}`, "", result.summary || "No summary", "");
      if (result.citations.length) {
        lines.push("**Sources**");
        for (const citation of result.citations) {
          const pages =
            citation.page_start === citation.page_end
              ? `p. ${citation.page_start}`
              : `pp. ${citation.page_start}-${citation.page_end}`;
          const section = citation.section_no ? `§${citation.section_no}` : "Preamble";
          lines.push(`- ${section} ${citation.heading} (${pages})`);
        }
        lines.push("");
      }
    }
    const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${doc.filename.replace(/\.pdf$/i, "")}-clauses.md`;
    anchor.click();
    URL.revokeObjectURL(url);
  }

  const submitLabel = busy
    ? phase === "uploading"
      ? "Starting..."
      : "Summarizing..."
    : canReuseDocument
      ? "Update summaries"
      : "Summarize clauses";

  const timingRows = doc
    ? [
        ["Extract", doc.timings.extract_ms],
        ["Segment", doc.timings.segment_ms],
        ["Chunk", doc.timings.chunk_ms],
        ["BM25 index", doc.timings.bm25_ms],
        ["Vectorize", doc.timings.vectorize_ms],
        ["Qdrant upsert", doc.timings.qdrant_ms],
        ["Summarize", timings.summarize_ms],
        ["Total job", timings.total_ms],
      ].filter((entry): entry is [string, number] => typeof entry[1] === "number")
    : [];

  return (
    <div className="page">
      <a className="skip-link" href="#workspace">
        Skip to document review
      </a>

      <header className="masthead">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">
            §
          </div>
          <div className="brand-lockup">
            <h1>ClauseSense</h1>
            <p className="brand-tagline">Contract clause review</p>
          </div>
        </div>

        <div className="status-bar" aria-label="Service status">
          <div className="status-item">
            <span
              className={`status-dot ${
                activeProvider ? "is-ok" : healthError ? "is-error" : "is-pending"
              }`}
              aria-hidden="true"
            />
            <span className="status-key">LLM</span>
            <span className="status-value">
              {activeProvider
                ? `${activeProvider.name} · ${activeProvider.model}`
                : healthError
                  ? "API offline"
                  : "checking"}
            </span>
          </div>
          <div className="status-item">
            <span
              className={`status-dot ${
                health?.vector_store.reachable
                  ? "is-ok"
                  : healthError
                    ? "is-error"
                    : "is-pending"
              }`}
              aria-hidden="true"
            />
            <span className="status-key">Qdrant</span>
            <span className="status-value">
              {health
                ? `${health.vector_store.mode} · ${
                    health.vector_store.reachable ? "reachable" : "unreachable"
                  }`
                : healthError
                  ? "API offline"
                  : "checking"}
            </span>
          </div>
        </div>
      </header>

      <main className="sheet" id="workspace">
        <section className="setup-pane" aria-label="Document and clauses">
          <form onSubmit={handleSubmit}>
            <div className="panel-section">
              <div className="section-heading">
                <span className="section-index">01</span>
                <h2>Document</h2>
              </div>
              <Dropzone
                file={file}
                onSelect={handleSelectFile}
                disabled={busy}
                maxMb={health?.limits.max_upload_mb ?? 25}
              />

              {doc && (
                <div className="doc-facts">
                  <strong>{doc.filename}</strong>
                  <span>
                    {doc.page_count} pages · {doc.section_count} sections · {doc.chunk_count}{" "}
                    chunks{doc.cached ? " · cached" : ""}
                  </span>
                  {doc.vector_store && (
                    <span>
                      Qdrant · {doc.vector_store.collection ?? "not indexed"} ·{" "}
                      {doc.vector_store.vectors}
                    </span>
                  )}
                </div>
              )}
            </div>

            <div className="panel-section">
              <div className="section-heading">
                <span className="section-index">02</span>
                <h2>Clauses</h2>
              </div>
              <p className="section-note">
                Choose suggested clauses or add your own. Each clause is retrieved and summarized
                separately.
              </p>
              <ClausePicker
                presets={PRESETS}
                selectedPresets={selectedPresets}
                onTogglePreset={togglePreset}
                customClauses={customClauses}
                onAddCustom={addCustom}
                onRemoveCustom={removeCustom}
                total={allClauses.length}
                maxClauses={MAX_CLAUSES}
                disabled={busy}
              />
            </div>

            <div className="submit-area">
              {actionError && (
                <p className="alert alert-error" role="alert">
                  {actionError}
                </p>
              )}
              <button type="submit" className="btn-primary" disabled={busy}>
                {submitLabel}
              </button>
              <p className="privacy-note">
                The PDF is parsed locally. Only retrieved excerpts are sent to the configured LLM.
              </p>
            </div>
          </form>

          {doc && (
            <div className="panel-section outline-section">
              <Outline document={doc} />
            </div>
          )}
        </section>

        <section className="review-pane" aria-label="Summaries">
          <div className="results-head">
            <div>
              <div className="section-heading">
                <span className="section-index">03</span>
                <h2>Review</h2>
              </div>
              <p className="section-note">
                Summaries stream as they are written. Citations come from the sections retrieved
                for each clause.
              </p>
            </div>
            {phase === "done" && doc && results.length > 0 && (
              <button type="button" className="btn-secondary" onClick={downloadReport}>
                Download report
              </button>
            )}
          </div>

          {phase !== "idle" && (
            <div className="progress-block">
              <Stepper stage={stage} phase={phase} hasClauses={allClauses.length > 0} />
              {phase === "streaming" && (
                <p className="stage-message" role="status" aria-live="polite">
                  {stageMessage || "Working"}
                </p>
              )}
            </div>
          )}

          {connectionNote && busy && (
            <p className="alert alert-warning" role="status">
              Connection interrupted. Reconnecting to the job stream.
            </p>
          )}

          {jobError && phase === "error" && (
            <p className="alert alert-error" role="alert">
              {jobError}
            </p>
          )}

          {results.length === 0 ? (
            <div className="empty-state">
              <h3>From dense contract to a citable brief.</h3>
              <p className="empty-intro">
                Each review runs three stages, then reports where every summary came from.
              </p>
              <ol className="empty-steps">
                <li>
                  <span className="empty-step-index">01</span>
                  <div>
                    <strong>Read the structure</strong>
                    <p>
                      PyMuPDF reads the text layer page by page, with OCR only when a page needs
                      it, then splits numbered sections and the preamble.
                    </p>
                  </div>
                </li>
                <li>
                  <span className="empty-step-index">02</span>
                  <div>
                    <strong>Retrieve the evidence</strong>
                    <p>
                      Section-aware chunks are ranked with BM25 keywords and Qdrant vectors, then
                      fused into one top list.
                    </p>
                  </div>
                </li>
                <li>
                  <span className="empty-step-index">03</span>
                  <div>
                    <strong>Write, then cite</strong>
                    <p>
                      Each clause streams a plain-English summary at temperature 0. Citations are
                      attached from retrieval and never generated.
                    </p>
                  </div>
                </li>
              </ol>
            </div>
          ) : (
            <>
              {indexed && (
                <p className="fact-row">
                  {indexed.section_count} sections · {indexed.chunk_count} chunks ·{" "}
                  {indexed.cached ? "document cache hit" : "freshly indexed"}
                </p>
              )}
              <div className="summary-list">
                {results.map((result) => (
                  <SummaryCard
                    key={result.index}
                    result={result}
                    status={cardStatus[result.index] ?? "pending"}
                  />
                ))}
              </div>
            </>
          )}

          {doc && timingRows.length > 0 && (
            <details className="metrics">
              <summary>Performance breakdown</summary>
              <dl>
                {timingRows.map(([label, value]) => (
                  <div key={label}>
                    <dt>{label}</dt>
                    <dd>{formatMs(value)}</dd>
                  </div>
                ))}
              </dl>
            </details>
          )}
        </section>
      </main>

      <footer className="site-footer">
        <span>ClauseSense</span>
        <span>Drafting aid only. Verify every summary against the source document.</span>
      </footer>
    </div>
  );
}
