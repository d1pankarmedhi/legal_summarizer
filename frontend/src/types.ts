export interface Citation {
  section_no: number | null;
  heading: string;
  page_start: number;
  page_end: number;
  score: number;
}

export interface ClauseResult {
  index: number;
  clause: string;
  summary: string;
  found: boolean;
  citations: Citation[];
  mode: string;
  cached: boolean;
  timings: Record<string, number>;
  error: string | null;
}

export interface OutlineSection {
  index: number;
  number: number | null;
  heading: string;
  page_start: number;
  page_end: number;
  chars: number;
}

export interface VectorStoreInfo {
  type: string;
  collection: string | null;
  vectors: string;
  dim: number;
  points: number;
}

export interface DocumentMeta {
  id: string;
  filename: string;
  page_count: number;
  char_count: number;
  section_count: number;
  chunk_count: number;
  sections: OutlineSection[];
  extraction: Record<string, number | string>;
  vector_store?: VectorStoreInfo;
  warnings: string[];
  timings: Record<string, number | boolean>;
  cached: boolean;
}

export interface Health {
  status: string;
  app: string;
  llm: { provider: string; model: string };
  vector_store: {
    type: string;
    mode: string;
    location: string;
    reachable: boolean;
  };
  limits: {
    max_upload_mb: number;
    max_pages: number;
    max_clauses: number;
  };
}

export interface JobSnapshot {
  id: string;
  document_id: string;
  filename: string;
  status: string;
  stage: string;
  clauses: ClauseResult[];
  document: DocumentMeta | null;
  error: string | null;
  timings: Record<string, number>;
}

export interface JobEvent {
  type: string;
  ts: number;
  index?: number;
  clause?: string;
  delta?: string;
  message?: string;
  stage?: string;
  document?: DocumentMeta;
  provider?: { name: string; model: string };
  chunk_count?: number;
  section_count?: number;
  cached?: boolean;
  extraction?: Record<string, number>;
  timings?: Record<string, number>;
  error?: string | null;
  found?: boolean;
  summary?: string;
  citations?: Citation[];
  mode?: string;
  [key: string]: unknown;
}
