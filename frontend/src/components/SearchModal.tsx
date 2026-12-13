import React, { useState } from 'react'
import { searchEvidenceEmbeddings } from '../services/api'
import type { EmbeddingSearchResponse } from '../types'

interface SearchModalProps {
  isOpen: boolean
  onClose: () => void
  caseId: number
  caseName: string
  caseNumber: string
  evidenceId?: number
  evidenceFilename?: string
}

export const SearchModal: React.FC<SearchModalProps> = ({
  isOpen,
  onClose,
  caseId,
  caseName,
  caseNumber,
  evidenceId,
  evidenceFilename,
}) => {
  const [query, setQuery] = useState('')
  const [topK, setTopK] = useState(10)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [searchResponse, setSearchResponse] = useState<EmbeddingSearchResponse | null>(null)

  if (!isOpen) return null

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = query.trim()
    if (!trimmed) return

    setLoading(true)
    setError(null)
    try {
      const response = await searchEvidenceEmbeddings({
        query: trimmed,
        case_id: caseId,
        evidence_id: evidenceId,
        top_k: topK,
      })
      setSearchResponse(response)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Semantic search failed')
      setSearchResponse(null)
    } finally {
      setLoading(false)
    }
  }

  const apiDisclaimer =
    typeof searchResponse?.disclaimer === 'string' && searchResponse.disclaimer.trim().length > 0
      ? searchResponse.disclaimer.trim()
      : null

  return (
    <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-3xl max-h-[88vh] flex flex-col shadow-2xl">
        {/* Modal Header */}
        <div className="flex items-center justify-between p-5 border-b border-slate-800">
          <div>
            <div className="flex items-center gap-2">
              <span className="text-[10px] px-2 py-0.5 rounded bg-indigo-500/20 text-indigo-400 border border-indigo-500/30 font-bold uppercase tracking-wider">
                Case-Isolated Search
              </span>
              <h2 className="text-lg font-bold text-slate-100">Semantic Evidence Search</h2>
            </div>
            <p className="text-xs text-slate-400 mt-1">
              Scoped strictly to <span className="text-slate-200 font-semibold">{caseName}</span>{' '}
              <span className="font-mono text-indigo-400">({caseNumber})</span>
              {evidenceFilename ? ` • File: ${evidenceFilename}` : ''}
            </p>
          </div>
          <button
            onClick={onClose}
            className="text-slate-400 hover:text-slate-200 text-lg px-2 py-1 rounded cursor-pointer"
            aria-label="Close search modal"
          >
            ✕
          </button>
        </div>

        {/* Search Input Bar */}
        <form onSubmit={handleSearch} className="p-5 border-b border-slate-800 bg-slate-950/40 space-y-3">
          <div className="flex flex-col sm:flex-row gap-2.5">
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Enter natural-language forensic query (e.g., unauthorized VPN login at 03:00 UTC)..."
              className="flex-1 bg-slate-950 border border-slate-800 rounded-lg px-3.5 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-indigo-500"
              disabled={loading}
            />
            <div className="flex items-center gap-2">
              <select
                value={topK}
                onChange={(e) => setTopK(Number(e.target.value))}
                className="bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-2 text-xs text-slate-300 focus:outline-none focus:border-indigo-500"
                disabled={loading}
                aria-label="Top K results"
              >
                <option value={5}>Top 5</option>
                <option value={10}>Top 10</option>
                <option value={25}>Top 25</option>
              </select>
              <button
                type="submit"
                disabled={loading || !query.trim()}
                className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-semibold rounded-lg transition cursor-pointer whitespace-nowrap"
              >
                {loading ? 'Searching...' : 'Search Vault'}
              </button>
            </div>
          </div>
        </form>

        {/* Results & Forensic Disclaimer Body */}
        <div className="p-5 overflow-y-auto space-y-4 flex-1 text-xs">
          {error && (
            <div className="p-3.5 bg-rose-950/40 border border-rose-800 rounded-lg text-rose-300">
              {error}
            </div>
          )}

          {searchResponse && (
            <>
              {/* API-Supplied Forensic Disclaimer Banner */}
              {apiDisclaimer && (
                <div
                  role="note"
                  aria-label="Forensic similarity search disclaimer"
                  className="p-3.5 bg-amber-950/40 border border-amber-700/60 rounded-lg text-amber-200 leading-relaxed"
                >
                  {apiDisclaimer}
                </div>
              )}

              {/* Search Metadata Bar */}
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400 bg-slate-950 px-3.5 py-2 rounded-lg border border-slate-800">
                <span>
                  Matches: <strong className="text-slate-200 font-mono">{searchResponse.total_matches}</strong>
                </span>
                <span className="font-mono text-slate-400 truncate">
                  Model: <span className="text-indigo-400">{searchResponse.model_name}</span> • Rev:{' '}
                  <span className="text-slate-300" title={searchResponse.model_version}>
                    {searchResponse.model_version.slice(0, 12)}
                  </span>
                </span>
              </div>

              {/* Ranked Chunks */}
              {searchResponse.results.length === 0 ? (
                <div className="text-center py-10 text-slate-400 bg-slate-950/50 rounded-xl border border-slate-800">
                  <p className="font-semibold text-slate-300">No matching evidence chunks found in this case.</p>
                  <p className="text-[11px] text-slate-500 mt-1">
                    Ensure text extraction and embedding generation have completed for documents in this case.
                  </p>
                </div>
              ) : (
                <div className="space-y-3">
                  {searchResponse.results.map((item, idx) => (
                    <div
                      key={`${item.evidence_id}-${item.chunk_index}-${idx}`}
                      className="bg-slate-950/80 border border-slate-800 rounded-xl p-4 space-y-2 hover:border-slate-700 transition"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-300 font-bold">
                            #{idx + 1}
                          </span>
                          <span className="font-semibold text-slate-100 truncate" title={item.original_filename}>
                            {item.original_filename}
                          </span>
                          <span className="text-[10px] font-mono text-slate-500">
                            Chunk {item.chunk_index}
                          </span>
                        </div>
                        <span className="px-2 py-0.5 rounded text-[11px] font-mono font-bold bg-indigo-950/80 border border-indigo-800 text-indigo-300">
                          Score: {item.similarity_score.toFixed(4)}
                        </span>
                      </div>
                      <p className="text-slate-300 leading-relaxed whitespace-pre-wrap bg-slate-900/60 p-3 rounded-lg border border-slate-800/80">
                        {item.chunk_text}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}

          {!searchResponse && !error && !loading && (
            <div className="text-center py-10 text-slate-500">
              Submit a semantic query above to search indexed evidence chunks within Case {caseNumber}.
            </div>
          )}
        </div>

        {/* Modal Footer */}
        <div className="p-4 border-t border-slate-800 flex justify-end">
          <button
            onClick={onClose}
            className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium rounded-lg cursor-pointer"
          >
            Close Search
          </button>
        </div>
      </div>
    </div>
  )
}
