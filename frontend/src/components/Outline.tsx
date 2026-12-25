import type { DocumentMeta } from "../types";

interface OutlineProps {
  document: DocumentMeta;
}

export function Outline({ document }: OutlineProps) {
  return (
    <details className="outline">
      <summary>
        <span className="outline-title">Document outline</span>
        <span className="outline-meta">
          {document.section_count} sections · {document.page_count} pages
        </span>
      </summary>
      <ol className="outline-list">
        {document.sections.map((section) => (
          <li key={section.index}>
            <span className="outline-number">
              {section.number !== null ? `§${section.number}` : "Intro"}
            </span>
            <span className="outline-heading">{section.heading}</span>
            <span className="outline-page">
              {section.page_start === section.page_end
                ? `p.${section.page_start}`
                : `p.${section.page_start}–${section.page_end}`}
            </span>
          </li>
        ))}
      </ol>
      {document.warnings.length > 0 && (
        <ul className="warning-list">
          {document.warnings.map((warning, index) => (
            <li key={index}>{warning}</li>
          ))}
        </ul>
      )}
    </details>
  );
}
