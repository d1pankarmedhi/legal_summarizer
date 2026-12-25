import { useEffect, useState } from "react";
import type { Citation, ClauseResult } from "../types";

interface SummaryCardProps {
  result: ClauseResult;
  status: "pending" | "streaming" | "done";
}

function pagesLabel(citation: Citation): string {
  if (citation.page_start === citation.page_end) return `p. ${citation.page_start}`;
  return `pp. ${citation.page_start} to ${citation.page_end}`;
}

function citeLabel(citation: Citation): string {
  return citation.section_no ? `§${citation.section_no}` : "Preamble";
}

function formatMs(value: number): string {
  return value >= 1000 ? `${(value / 1000).toFixed(2)} s` : `${Math.round(value)} ms`;
}

export function SummaryCard({ result, status }: SummaryCardProps) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1600);
    return () => window.clearTimeout(timer);
  }, [copied]);

  const isStreaming = status === "streaming";
  const isPending = status === "pending" && !result.summary;
  const notFound = status === "done" && !result.error && !result.found;
  const hasText = result.summary.length > 0;

  async function copySummary() {
    const lines = [`Clause: ${result.clause}`, "", result.summary];
    if (result.citations.length) {
      lines.push("", "Sources:");
      for (const citation of result.citations) {
        lines.push(`- ${citeLabel(citation)} ${citation.heading} (${pagesLabel(citation)})`);
      }
    }
    try {
      await navigator.clipboard.writeText(lines.join("\n"));
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  return (
    <article
      className={`summary-card${isStreaming ? " is-streaming" : ""}${
        result.error ? " has-error" : ""
      }`}
    >
      <header className="summary-head">
        <h3>{result.clause}</h3>
        <div className="summary-meta">
          {result.cached && <span className="meta-item">cached</span>}
          {status === "done" && result.mode && result.mode !== "pending" && (
            <span className="meta-item">{result.mode}</span>
          )}
          {isStreaming && (
            <span className="meta-item live-label">
              <span className="live-dot" aria-hidden="true" />
              streaming
            </span>
          )}
          {status === "done" && !result.error && hasText && (
            <button type="button" className="btn-ghost btn-small" onClick={copySummary}>
              {copied ? "Copied" : "Copy"}
            </button>
          )}
        </div>
      </header>

      <div className="summary-body" aria-live={isStreaming ? "polite" : undefined}>
        {isPending ? <p className="placeholder-line">Retrieving relevant sections...</p> : null}

        {!isPending && notFound ? (
          <div className="empty-clause">
            <strong>Clause Not Found</strong>
            <p>The retrieved sections of this document do not address this clause.</p>
          </div>
        ) : null}

        {!isPending && !notFound && (
          <p className="summary-text">
            {result.summary}
            {isStreaming && <span className="caret" aria-hidden="true" />}
          </p>
        )}

        {result.error && (
          <p className="error-note" role="alert">
            <strong>Could not summarize.</strong> {result.error}
          </p>
        )}
      </div>

      {status === "done" && result.found && result.citations.length > 0 && (
        <footer className="citations">
          <span className="citations-label">Sources</span>
          <ul>
            {result.citations.map((citation, index) => (
              <li
                key={`${citation.section_no}-${citation.heading}-${index}`}
                className="citation-pill"
                title={`Relevance score ${citation.score.toFixed(3)}`}
              >
                <span className="citation-section">{citeLabel(citation)}</span>
                <span className="citation-heading">{citation.heading}</span>
                <span className="citation-page">{pagesLabel(citation)}</span>
              </li>
            ))}
          </ul>
        </footer>
      )}

      {status === "done" && Object.keys(result.timings).length > 0 && (
        <div className="card-timing">
          {typeof result.timings.retrieve_ms === "number" && (
            <span>retrieve {formatMs(result.timings.retrieve_ms)}</span>
          )}
          {typeof result.timings.llm_ms === "number" && (
            <span>llm {formatMs(result.timings.llm_ms)}</span>
          )}
          {typeof result.timings.total_ms === "number" && (
            <span>total {formatMs(result.timings.total_ms)}</span>
          )}
        </div>
      )}
    </article>
  );
}
