import type { Health } from "./types";

async function readError(response: Response): Promise<string> {
  try {
    const data = await response.json();
    if (typeof data?.detail === "string") return data.detail;
    if (Array.isArray(data?.detail)) {
      return data.detail.map((item: { msg?: string }) => item.msg ?? "Invalid request").join(", ");
    }
  } catch {
    // fall through
  }
  return `Request failed (${response.status})`;
}

export async function fetchHealth(): Promise<Health> {
  const response = await fetch("/api/health");
  if (!response.ok) throw new Error(await readError(response));
  return response.json();
}

export interface JobHandle {
  document_id: string;
  job_id: string;
  filename?: string;
}

export async function uploadDocument(file: File, clauses: string[]): Promise<JobHandle> {
  const form = new FormData();
  form.append("file", file);
  form.append("clauses", JSON.stringify(clauses));
  const response = await fetch("/api/documents", { method: "POST", body: form });
  if (!response.ok) throw new Error(await readError(response));
  return response.json();
}

export async function summarizeDocument(
  documentId: string,
  clauses: string[],
): Promise<JobHandle> {
  const response = await fetch(`/api/documents/${encodeURIComponent(documentId)}/summarize`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ clauses }),
  });
  if (!response.ok) throw new Error(await readError(response));
  return response.json();
}
