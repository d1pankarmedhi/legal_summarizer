interface StepperProps {
  stage: string;
  phase: "idle" | "uploading" | "streaming" | "done" | "error";
  hasClauses: boolean;
}

const STEPS = [
  { key: "extracting", label: "Extract and segment", detail: "Pages to sections" },
  { key: "indexing", label: "Index", detail: "BM25 and Qdrant" },
  { key: "summarizing", label: "Summarize", detail: "Retrieve, then stream" },
];

const ORDER = ["queued", "extracting", "indexing", "summarizing"];

export function Stepper({ stage, phase, hasClauses }: StepperProps) {
  const current = ORDER.indexOf(stage);
  const complete = phase === "done";
  const failed = phase === "error";

  return (
    <ol className="stepper" aria-label="Pipeline progress">
      {STEPS.map((step, index) => {
        const stepRank = ORDER.indexOf(step.key);
        const isActive = !complete && !failed && current === stepRank;
        const isDone =
          complete ||
          current > stepRank ||
          (step.key === "summarizing" && !hasClauses && current >= 2);
        return (
          <li
            key={step.key}
            className={`step${isActive ? " is-active" : ""}${isDone ? " is-done" : ""}${
              failed && isActive ? " is-failed" : ""
            }`}
            aria-current={isActive ? "step" : undefined}
          >
            <span className="step-marker" aria-hidden="true">
              {isDone ? "✓" : String(index + 1).padStart(2, "0")}
            </span>
            <span className="step-copy">
              <strong>{step.label}</strong>
              <span>{step.detail}</span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}
