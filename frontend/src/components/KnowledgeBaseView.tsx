import { useState } from "react";
import { ConfirmDialog } from "./ConfirmDialog";
import type {
  AgentMemoryCreatePayload,
  AgentMemoryItem,
  DocumentChunkItem,
  KnowledgeDocumentDetail,
  KnowledgeDocumentSummary,
  MemoryCapabilities,
  MemoryScope,
  Project,
  RAGRetrieveResponse,
  RetrievalMode,
} from "../types/api";

interface KnowledgeBaseViewProps {
  capabilities: MemoryCapabilities | null;
  projects: Project[];
  documents: KnowledgeDocumentSummary[];
  documentsLoading: boolean;
  selectedDocument: KnowledgeDocumentDetail | null;
  memories: AgentMemoryItem[];
  memoriesLoading: boolean;
  ragResult: RAGRetrieveResponse | null;
  uploading: boolean;
  retrieving: boolean;
  savingMemory: boolean;
  deletingDocId: string | null;
  deletingMemoryId: string | null;
  error: string | null;
  onRefresh: () => void;
  onUploadDocument: (payload: {
    file: File;
    title?: string;
    project_id?: string | null;
  }) => Promise<void>;
  onSelectDocument: (documentId: string) => Promise<void>;
  onDeleteDocument: (documentId: string) => Promise<void>;
  onRetrieve: (payload: {
    query: string;
    project_id?: string | null;
    top_k?: number;
    include_memories?: boolean;
  }) => Promise<void>;
  onCreateMemory: (payload: AgentMemoryCreatePayload) => Promise<void>;
  onTogglePinMemory: (memory: AgentMemoryItem) => Promise<void>;
  onDeleteMemory: (memoryId: string) => Promise<void>;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatUploadLimit(maxFileBytes: number | null | undefined): string | null {
  if (typeof maxFileBytes !== "number" || !Number.isFinite(maxFileBytes) || maxFileBytes <= 0) {
    return null;
  }
  const mib = maxFileBytes / (1024 * 1024);
  if (mib >= 1) {
    return Number.isInteger(mib) ? `${mib} MB` : `${mib.toFixed(1)} MB`;
  }
  const kib = maxFileBytes / 1024;
  return kib >= 1 ? `${Math.round(kib)} KB` : `${maxFileBytes} B`;
}

function getChunkEmbeddingMeta(chunk: DocumentChunkItem): {
  label: string;
  badgeClass: string;
} {
  if (!chunk.has_embedding) {
    return {
      label: "Lexical Only",
      badgeClass: "bg-slate-800 text-slate-300 border border-slate-700",
    };
  }
  if (chunk.is_test_embedding) {
    return {
      label: "Test Embedding — Not Production",
      badgeClass: "bg-amber-500/15 text-amber-300 border border-amber-500/30",
    };
  }
  return {
    label: "Semantic Embedding",
    badgeClass: "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30",
  };
}

function getRetrievalModeMeta(mode: RetrievalMode): {
  label: string;
  badgeClass: string;
} {
  switch (mode) {
    case "semantic":
      return {
        label: "Semantic retrieval",
        badgeClass: "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30",
      };
    case "hybrid":
      return {
        label: "Hybrid retrieval",
        badgeClass: "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30",
      };
    case "lexical_fallback":
      return {
        label: "Lexical fallback",
        badgeClass: "bg-amber-500/15 text-amber-300 border border-amber-500/30",
      };
    case "test_deterministic":
      return {
        label: "Deterministic test retrieval",
        badgeClass: "bg-amber-500/15 text-amber-300 border border-amber-500/30",
      };
    default:
      return {
        label: "No active retrieval matches",
        badgeClass: "bg-slate-800 text-slate-300 border border-slate-700",
      };
  }
}

interface EmbeddingStatusBadge {
  label: string;
  badgeClass: string;
}

function getEmbeddingStatusDisplay(capabilities: MemoryCapabilities): {
  primary: EmbeddingStatusBadge;
  secondary?: EmbeddingStatusBadge;
} {
  if (capabilities.semantic_available) {
    const modelSuffix = capabilities.embedding_model ? ` (${capabilities.embedding_model})` : "";
    return {
      primary: {
        label: `Real semantic provider available${modelSuffix}`,
        badgeClass: "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30",
      },
    };
  }

  if (capabilities.is_test_embedding || capabilities.embedding_provider === "deterministic_test") {
    return {
      primary: {
        label: "Test embeddings active",
        badgeClass: "bg-amber-500/15 text-amber-300 border border-amber-500/30",
      },
    };
  }

  const configured = capabilities.configured_embedding_provider?.trim().toLowerCase();
  if (configured && configured !== "none" && configured !== "test_deterministic") {
    return {
      primary: {
        label: "Provider configured but unavailable",
        badgeClass: "bg-rose-500/15 text-rose-300 border border-rose-500/30",
      },
      secondary: {
        label: "Lexical fallback active",
        badgeClass: "bg-amber-500/15 text-amber-300 border border-amber-500/30",
      },
    };
  }

  return {
    primary: {
      label: "No embedding provider configured",
      badgeClass: "bg-slate-800 text-slate-200 border border-slate-700",
    },
    secondary: {
      label: "Lexical fallback active",
      badgeClass: "bg-amber-500/15 text-amber-300 border border-amber-500/30",
    },
  };
}

export function KnowledgeBaseView({
  capabilities,
  projects,
  documents,
  documentsLoading,
  selectedDocument,
  memories,
  memoriesLoading,
  ragResult,
  uploading,
  retrieving,
  savingMemory,
  deletingDocId,
  deletingMemoryId,
  error,
  onRefresh,
  onUploadDocument,
  onSelectDocument,
  onDeleteDocument,
  onRetrieve,
  onCreateMemory,
  onTogglePinMemory,
  onDeleteMemory,
}: KnowledgeBaseViewProps) {
  // Upload form state
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [docTitle, setDocTitle] = useState("");
  const [docProjectId, setDocProjectId] = useState("");

  // RAG search state
  const [searchQuery, setSearchQuery] = useState("");
  const [searchProjectId, setSearchProjectId] = useState("");
  const [includeMemoriesInSearch, setIncludeMemoriesInSearch] = useState(true);

  // Memory form state
  const [memTitle, setMemTitle] = useState("");
  const [memContent, setMemContent] = useState("");
  const [memScope, setMemScope] = useState<MemoryScope>("USER");
  const [memProjectId, setMemProjectId] = useState("");
  const [memCategory, setMemCategory] = useState("architecture");
  const [memTags, setMemTags] = useState("");
  const [memPinned, setMemPinned] = useState(false);

  // Delete confirmations
  const [docPendingDelete, setDocPendingDelete] =
    useState<KnowledgeDocumentSummary | null>(null);
  const [memPendingDelete, setMemPendingDelete] =
    useState<AgentMemoryItem | null>(null);

  const projectMap = new Map(projects.map((p) => [p.id, p.name]));

  const handleUploadSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) return;
    await onUploadDocument({
      file: selectedFile,
      title: docTitle.trim() || undefined,
      project_id: docProjectId || null,
    });
    setSelectedFile(null);
    setDocTitle("");
  };

  const handleSearchSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (searchQuery.trim().length < 2) return;
    await onRetrieve({
      query: searchQuery.trim(),
      project_id: searchProjectId || null,
      top_k: 5,
      include_memories: includeMemoriesInSearch,
    });
  };

  const handleMemorySubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!memTitle.trim() || !memContent.trim()) return;
    await onCreateMemory({
      title: memTitle.trim(),
      content: memContent.trim(),
      scope: memScope,
      category: memCategory.trim() || "general",
      project_id: memScope === "PROJECT" || memProjectId ? memProjectId || null : null,
      tags: memTags
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean),
      is_pinned: memPinned,
    });
    setMemTitle("");
    setMemContent("");
    setMemTags("");
    setMemPinned(false);
  };

  return (
    <div className="space-y-6">
      {/* Header & Runtime Capability Status */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <h2 className="text-xl font-semibold text-white">
              Memory & Knowledge Base (Phase 8 RAG)
            </h2>
            <p className="text-sm text-slate-400 mt-1">
              Upload project documents (TXT, Markdown, PDF), inspect indexed chunks, run grounded
              retrieval, and manage long-term agent memories.
            </p>
          </div>
          <button
            type="button"
            onClick={onRefresh}
            className="self-start rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 cursor-pointer"
          >
            Refresh Workspace
          </button>
        </div>

        {capabilities && (() => {
          const embeddingDisplay = getEmbeddingStatusDisplay(capabilities);
          const dbIndexingAvailable = Boolean(capabilities.database_vector_indexing_available);
          const storageSummary =
            capabilities.vector_backend.storage_mode === "pgvector" && dbIndexingAvailable
              ? "Native pgvector column + database ANN indexing"
              : "JSON float-array storage + Python cosine similarity";

          return (
            <div className="mt-4 grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <span className="text-slate-400 font-medium">Embedding Engine</span>
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <span
                      className={`rounded-full px-2 py-0.5 font-medium ${embeddingDisplay.primary.badgeClass}`}
                    >
                      {embeddingDisplay.primary.label}
                    </span>
                    {embeddingDisplay.secondary && (
                      <span
                        className={`rounded-full px-2 py-0.5 font-medium ${embeddingDisplay.secondary.badgeClass}`}
                      >
                        {embeddingDisplay.secondary.label}
                      </span>
                    )}
                  </div>
                </div>
                {capabilities.embedding_notice && (
                  <p className="text-slate-400 mt-1.5 leading-relaxed">
                    {capabilities.embedding_notice}
                  </p>
                )}
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <span className="text-slate-400 font-medium">Embedding Storage Backend</span>
                  <span className="rounded-full px-2 py-0.5 font-medium bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
                    {storageSummary}
                  </span>
                </div>
                <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[11px] text-slate-300">
                  <div>
                    <span className="text-slate-400">Dialect:</span>{" "}
                    {capabilities.vector_backend.dialect}
                  </div>
                  <div>
                    <span className="text-slate-400">Storage mode:</span>{" "}
                    {capabilities.vector_backend.storage_mode}
                  </div>
                  <div>
                    <span className="text-slate-400">Native pgvector:</span>{" "}
                    {capabilities.vector_backend.pgvector_installed ? "Installed" : "Not installed"}
                  </div>
                  <div>
                    <span className="text-slate-400">DB vector indexing:</span>{" "}
                    {dbIndexingAvailable ? "Available" : "Unavailable"}
                  </div>
                </div>
                {capabilities.vector_backend.notice && (
                  <p className="text-slate-400 mt-1.5 leading-relaxed">
                    {capabilities.vector_backend.notice}
                  </p>
                )}
              </div>
            </div>
          );
        })()}

        {error && (
          <div className="mt-4 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
            {error}
          </div>
        )}
      </div>

      {/* Row 1: Upload Document + RAG Retrieval Tester */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Upload Form */}
        <form
          onSubmit={(e) => void handleUploadSubmit(e)}
          className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 space-y-4"
        >
          <div>
            <h3 className="text-base font-semibold text-white">Upload Knowledge Document</h3>
            <p className="text-xs text-slate-400 mt-0.5">
              Supported formats: <code>.txt</code>, <code>.md</code>, <code>.markdown</code>,{" "}
              <code>.pdf</code> (
              {(() => {
                const limitLabel = formatUploadLimit(capabilities?.max_file_bytes);
                return limitLabel ? `max ${limitLabel}` : "server-configured upload size limit";
              })()}
              , secret scan enforced).
            </p>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Document File
            </label>
            <input
              type="file"
              accept=".txt,.md,.markdown,.pdf"
              onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200 file:mr-3 file:rounded-md file:border-0 file:bg-indigo-600 file:px-3 file:py-1 file:text-xs file:font-medium file:text-white hover:file:bg-indigo-500"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1.5">
                Custom Title (optional)
              </label>
              <input
                type="text"
                value={docTitle}
                onChange={(e) => setDocTitle(e.target.value)}
                placeholder="Defaults to filename"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1.5">
                Project Scope (optional)
              </label>
              <select
                value={docProjectId}
                onChange={(e) => setDocProjectId(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none"
              >
                <option value="">Personal Workspace (All Projects)</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <button
            type="submit"
            disabled={!selectedFile || uploading}
            className="w-full rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
          >
            {uploading ? "Extracting & Indexing..." : "Upload & Index Document"}
          </button>
        </form>

        {/* Grounded RAG Retrieval Tester */}
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 space-y-4">
          <div>
            <h3 className="text-base font-semibold text-white">Test RAG & Memory Retrieval</h3>
            <p className="text-xs text-slate-400 mt-0.5">
              Inspect exact retrieved document chunks, scores, and citations used by agents.
            </p>
          </div>

          <form onSubmit={(e) => void handleSearchSubmit(e)} className="space-y-3">
            <div className="flex flex-col sm:flex-row gap-2">
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="e.g. FastAPI JWT authentication requirements"
                className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
              />
              <button
                type="submit"
                disabled={retrieving || searchQuery.trim().length < 2}
                className="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50 cursor-pointer"
              >
                {retrieving ? "Searching..." : "Retrieve"}
              </button>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
              <select
                value={searchProjectId}
                onChange={(e) => setSearchProjectId(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200 focus:border-indigo-500 focus:outline-none"
              >
                <option value="">All Owned Knowledge</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    Project: {p.name}
                  </option>
                ))}
              </select>

              <label className="inline-flex items-center gap-2 text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={includeMemoriesInSearch}
                  onChange={(e) => setIncludeMemoriesInSearch(e.target.checked)}
                  className="rounded border-slate-700 bg-slate-950 text-indigo-500"
                />
                Include Long-Term Memories
              </label>
            </div>
          </form>

          {ragResult && (() => {
            const retrievalMeta = getRetrievalModeMeta(ragResult.retrieval_mode);
            const hasMatches = ragResult.chunks.length > 0 || ragResult.memories.length > 0;
            return (
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 space-y-3 max-h-64 overflow-y-auto">
                <div className="flex items-center justify-between gap-2 flex-wrap text-xs">
                  <span className="font-medium text-slate-300">
                    Results ({ragResult.chunks.length} chunks, {ragResult.memories.length} memories)
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${retrievalMeta.badgeClass}`}
                  >
                    {retrievalMeta.label}
                  </span>
                </div>

                {ragResult.notice && (
                  <div
                    className={`rounded-lg border px-2.5 py-2 text-xs leading-relaxed ${
                      ragResult.retrieval_mode === "lexical_fallback" ||
                      ragResult.retrieval_mode === "test_deterministic" ||
                      !ragResult.semantic_available
                        ? "border-amber-500/30 bg-amber-500/10 text-amber-200"
                        : "border-slate-700 bg-slate-900 text-slate-300"
                    }`}
                  >
                    {ragResult.notice}
                  </div>
                )}

                {!hasMatches && !ragResult.notice && (
                  <p className="text-xs text-slate-400">No matching workspace records found.</p>
                )}

                {ragResult.chunks.map((ch) => (
                  <div
                    key={ch.chunk_id}
                    className="rounded-lg border border-slate-800 bg-slate-900/90 p-2.5 text-xs space-y-1"
                  >
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <span className="font-medium text-indigo-300">
                        {ch.document_title} ({ch.file_name}) • chunk #{ch.chunk_index}
                        {ch.page_number ? ` • p.${ch.page_number}` : ""}
                      </span>
                      <div className="flex items-center gap-1.5">
                        {ch.is_test_embedding && (
                          <span className="rounded px-1.5 py-0.5 text-[10px] font-medium bg-amber-500/15 text-amber-300 border border-amber-500/30">
                            Test Embedding — Not Production
                          </span>
                        )}
                        <span className="text-emerald-300 font-mono">
                          score {(ch.score * 100).toFixed(0)}%
                        </span>
                      </div>
                    </div>
                    <p className="text-slate-300 line-clamp-3 whitespace-pre-wrap">{ch.snippet}</p>
                  </div>
                ))}

                {ragResult.memories.map((mem) => (
                  <div
                    key={mem.memory_id}
                    className="rounded-lg border border-amber-500/20 bg-amber-500/5 p-2.5 text-xs space-y-1"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-amber-300">
                        Memory [{mem.scope}/{mem.category}]: {mem.title}
                      </span>
                      <span className="text-amber-200 font-mono">
                        {(mem.score * 100).toFixed(0)}%
                      </span>
                    </div>
                    <p className="text-slate-300 whitespace-pre-wrap">{mem.content}</p>
                  </div>
                ))}
              </div>
            );
          })()}
        </div>
      </div>

      {/* Row 2: Uploaded Documents + Chunk Inspector */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-base font-semibold text-white">
              Indexed Documents ({documents.length})
            </h3>
          </div>

          {documentsLoading ? (
            <p className="text-sm text-slate-400">Loading documents...</p>
          ) : documents.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-sm text-slate-400">
              No knowledge documents uploaded yet. Upload a TXT, Markdown, or PDF file above.
            </div>
          ) : (
            <div className="space-y-2.5 max-h-96 overflow-y-auto pr-1">
              {documents.map((doc) => (
                <div
                  key={doc.id}
                  className={`rounded-xl border p-3.5 transition-colors ${
                    selectedDocument?.id === doc.id
                      ? "border-indigo-500/60 bg-indigo-500/10"
                      : "border-slate-800 bg-slate-950/60"
                  }`}
                >
                  <div className="flex items-start justify-between gap-3">
                    <button
                      type="button"
                      onClick={() => void onSelectDocument(doc.id)}
                      className="text-left flex-1 cursor-pointer"
                    >
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="text-sm font-medium text-white">{doc.title}</span>
                        <span className="rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase bg-slate-800 text-slate-300">
                          {doc.file_format}
                        </span>
                        <span className="rounded px-1.5 py-0.5 text-[10px] font-semibold bg-emerald-500/15 text-emerald-300">
                          {doc.status}
                        </span>
                      </div>
                      <p className="text-xs text-slate-400 mt-1">
                        {doc.file_name} • {formatBytes(doc.file_size_bytes)} • {doc.page_count}{" "}
                        page(s) • {doc.chunk_count} chunk(s)
                        {doc.project_id
                          ? ` • Project: ${projectMap.get(doc.project_id) ?? doc.project_id}`
                          : ""}
                      </p>
                    </button>

                    <button
                      type="button"
                      onClick={() => setDocPendingDelete(doc)}
                      disabled={deletingDocId === doc.id}
                      className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-xs font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer"
                    >
                      {deletingDocId === doc.id ? "..." : "Delete"}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Chunk Inspector */}
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 space-y-4">
          <h3 className="text-base font-semibold text-white">Document Chunk Inspector</h3>
          {!selectedDocument ? (
            <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-sm text-slate-400">
              Select a document on the left to inspect its extracted chunks and provenance
              metadata.
            </div>
          ) : (
            <div className="space-y-3">
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-xs text-slate-300">
                <div className="font-medium text-white">{selectedDocument.title}</div>
                <div className="text-slate-400 mt-1">
                  SHA-256: <span className="font-mono">{selectedDocument.content_sha256.slice(0, 16)}...</span>{" "}
                  • Provider: {selectedDocument.embedding_provider}
                  {selectedDocument.is_test_embedding && (
                    <span className="ml-2 rounded px-1.5 py-0.5 text-[10px] font-medium bg-amber-500/15 text-amber-300 border border-amber-500/30">
                      Test Embedding — Not Production
                    </span>
                  )}
                </div>
                {selectedDocument.warnings.length > 0 && (
                  <p className="text-amber-300 mt-1">
                    Warnings: {selectedDocument.warnings.join(" ")}
                  </p>
                )}
              </div>

              <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                {selectedDocument.chunks.map((chunk) => {
                  const chunkEmbedMeta = getChunkEmbeddingMeta(chunk);
                  return (
                    <div
                      key={chunk.id}
                      className="rounded-xl border border-slate-800 bg-slate-950/80 p-3 text-xs space-y-1"
                    >
                      <div className="flex items-center justify-between gap-2 flex-wrap text-slate-400">
                        <span className="font-medium text-indigo-300">
                          Chunk #{chunk.chunk_index}
                          {chunk.page_number ? ` • Page ${chunk.page_number}` : ""}
                          {chunk.section_title ? ` • ${chunk.section_title}` : ""}
                        </span>
                        <div className="flex items-center gap-2">
                          <span>~{chunk.token_count} tokens</span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${chunkEmbedMeta.badgeClass}`}
                          >
                            {chunkEmbedMeta.label}
                          </span>
                        </div>
                      </div>
                      <p className="text-slate-200 whitespace-pre-wrap leading-relaxed">
                        {chunk.content}
                      </p>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Row 3: Long-Term Agent Memory Management */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <form
          onSubmit={(e) => void handleMemorySubmit(e)}
          className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 space-y-4"
        >
          <div>
            <h3 className="text-base font-semibold text-white">Save Long-Term Agent Memory</h3>
            <p className="text-xs text-slate-400 mt-0.5">
              Store reusable architectural preferences, coding conventions, or project facts
              automatically recalled by Research and Planner agents.
            </p>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1">Memory Title</label>
            <input
              type="text"
              value={memTitle}
              onChange={(e) => setMemTitle(e.target.value)}
              placeholder="e.g. Standard Backend Stack Preference"
              required
              minLength={2}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">Scope</label>
              <select
                value={memScope}
                onChange={(e) => setMemScope(e.target.value as MemoryScope)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
              >
                <option value="USER">USER (Personal)</option>
                <option value="PROJECT">PROJECT</option>
                <option value="WORKFLOW">WORKFLOW</option>
              </select>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">Category</label>
              <input
                type="text"
                value={memCategory}
                onChange={(e) => setMemCategory(e.target.value)}
                placeholder="architecture"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Project {memScope === "PROJECT" ? "(required)" : "(optional)"}
              </label>
              <select
                value={memProjectId}
                onChange={(e) => setMemProjectId(e.target.value)}
                required={memScope === "PROJECT"}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
              >
                <option value="">None</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1">Memory Content</label>
            <textarea
              rows={3}
              value={memContent}
              onChange={(e) => setMemContent(e.target.value)}
              placeholder="Always use PostgreSQL with Alembic migrations, Argon2 passwords, and pytest unit coverage."
              required
              minLength={3}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <input
              type="text"
              value={memTags}
              onChange={(e) => setMemTags(e.target.value)}
              placeholder="Tags (comma separated, e.g. python, security)"
              className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
            />
            <label className="inline-flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={memPinned}
                onChange={(e) => setMemPinned(e.target.checked)}
                className="rounded border-slate-700 bg-slate-950 text-indigo-500"
              />
              Pin for agent recall
            </label>
          </div>

          <button
            type="submit"
            disabled={savingMemory || !memTitle.trim() || !memContent.trim()}
            className="w-full rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
          >
            {savingMemory ? "Saving..." : "Save Long-Term Memory"}
          </button>
        </form>

        {/* Memory List */}
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 space-y-4">
          <h3 className="text-base font-semibold text-white">
            Stored Memories ({memories.length})
          </h3>

          {memoriesLoading ? (
            <p className="text-sm text-slate-400">Loading memories...</p>
          ) : memories.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-sm text-slate-400">
              No long-term memories stored yet. Create one on the left or run a workflow.
            </div>
          ) : (
            <div className="space-y-2.5 max-h-96 overflow-y-auto pr-1">
              {memories.map((mem) => (
                <div
                  key={mem.id}
                  className="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5 space-y-1.5"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="text-sm font-medium text-white">{mem.title}</span>
                        <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-300">
                          {mem.scope}
                        </span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                          {mem.category}
                        </span>
                        {mem.is_pinned && (
                          <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">
                            PINNED
                          </span>
                        )}
                      </div>
                      {mem.project_id && (
                        <p className="text-[11px] text-slate-400 mt-0.5">
                          Project: {projectMap.get(mem.project_id) ?? mem.project_id}
                        </p>
                      )}
                    </div>

                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => void onTogglePinMemory(mem)}
                        className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-800 cursor-pointer"
                      >
                        {mem.is_pinned ? "Unpin" : "Pin"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setMemPendingDelete(mem)}
                        disabled={deletingMemoryId === mem.id}
                        className="rounded border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-[11px] text-rose-300 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer"
                      >
                        Delete
                      </button>
                    </div>
                  </div>

                  <p className="text-xs text-slate-300 whitespace-pre-wrap">{mem.content}</p>
                  {mem.tags.length > 0 && (
                    <div className="flex flex-wrap gap-1 pt-1">
                      {mem.tags.map((t) => (
                        <span
                          key={t}
                          className="rounded bg-slate-800/80 px-1.5 py-0.5 text-[10px] text-slate-400"
                        >
                          #{t}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Delete Confirmations */}
      <ConfirmDialog
        open={Boolean(docPendingDelete)}
        title="Delete Knowledge Document"
        message={
          docPendingDelete
            ? `Permanently delete "${docPendingDelete.title}" (${docPendingDelete.chunk_count} indexed chunk(s) and stored file)?`
            : ""
        }
        confirmLabel="Delete Document"
        submitting={Boolean(deletingDocId)}
        onCancel={() => setDocPendingDelete(null)}
        onConfirm={() => {
          if (docPendingDelete) {
            const targetId = docPendingDelete.id;
            setDocPendingDelete(null);
            void onDeleteDocument(targetId);
          }
        }}
      />

      <ConfirmDialog
        open={Boolean(memPendingDelete)}
        title="Delete Long-Term Memory"
        message={
          memPendingDelete
            ? `Permanently delete memory "${memPendingDelete.title}"? Agents will no longer recall it.`
            : ""
        }
        confirmLabel="Delete Memory"
        submitting={Boolean(deletingMemoryId)}
        onCancel={() => setMemPendingDelete(null)}
        onConfirm={() => {
          if (memPendingDelete) {
            const targetId = memPendingDelete.id;
            setMemPendingDelete(null);
            void onDeleteMemory(targetId);
          }
        }}
      />
    </div>
  );
}
