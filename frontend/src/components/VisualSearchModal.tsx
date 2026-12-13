import React, { useState } from 'react'
import {
  generateImageEmbedding,
  getEvidenceDownloadUrl,
  searchTextToImage,
  searchVisualSimilarity,
} from '../services/api'
import type { Evidence, ImageSearchResponse } from '../types'

interface VisualSearchModalProps {
  isOpen: boolean
  onClose: () => void
  caseId: number
  caseName: string
  caseNumber: string
  imageEvidenceList: Evidence[]
}

export const VisualSearchModal: React.FC<VisualSearchModalProps> = ({
  isOpen,
  onClose,
  caseId,
  caseName,
  caseNumber,
  imageEvidenceList,
}) => {
  const [mode, setMode] = useState<'text_to_image' | 'visual'>('text_to_image')
  const [query, setQuery] = useState('')
  const [selectedEvidenceId, setSelectedEvidenceId] = useState<number>(
    imageEvidenceList[0]?.id ?? 0
  )
  const [includeSelf, setIncludeSelf] = useState(false)
  const [topK, setTopK] = useState(10)
  const [loading, setLoading] = useState(false)
  const [indexing, setIndexing] = useState(false)
  const [indexNotice, setIndexNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [searchResponse, setSearchResponse] = useState<ImageSearchResponse | null>(null)

  if (!isOpen) return null

  const activeSourceId =
    selectedEvidenceId && imageEvidenceList.some((ev) => ev.id === selectedEvidenceId)
      ? selectedEvidenceId
      : (imageEvidenceList[0]?.id ?? 0)

  const handleIndexAllCaseImages = async () => {
    if (imageEvidenceList.length === 0) return
    setIndexing(true)
    setError(null)
    setIndexNotice(null)
    try {
      let processed = 0
      for (const imgEv of imageEvidenceList) {
        await generateImageEmbedding(imgEv.id, false)
        processed += 1
      }
      setIndexNotice(
        `Indexed CLIP embeddings for ${processed} image asset${processed === 1 ? '' : 's'} in Case ${caseNumber}.`
      )
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to generate image embeddings')
    } finally {
      setIndexing(false)
    }
  }

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setLoading(true)
    try {
      if (mode === 'text_to_image') {
        const trimmed = query.trim()
        if (!trimmed) {
          setLoading(false)
          return
        }
        const res = await searchTextToImage({
          query: trimmed,
          case_id: caseId,
          top_k: topK,
        })
        setSearchResponse(res)
      } else {
        if (!activeSourceId) {
          setError('Select a source image asset from this case first.')
          setLoading(false)
          return
        }
        const res = await searchVisualSimilarity({
          evidence_id: activeSourceId,
          case_id: caseId,
          top_k: topK,
          include_self: includeSelf,
        })
        setSearchResponse(res)
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Visual similarity search failed')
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
              <span className="text-[10px] px-2 py-0.5 rounded bg-purple-500/20 text-purple-300 border border-purple-500/30 font-bold uppercase tracking-wider">
                CLIP Visual Search
              </span>
              <h2 className="text-lg font-bold text-slate-100">Multimodal Image Retrieval</h2>
            </div>
            <p className="text-xs text-slate-400 mt-1">
              Scoped strictly to <span className="text-slate-200 font-semibold">{caseName}</span>{' '}
              <span className="font-mono text-indigo-400">({caseNumber})</span> •{' '}
              {imageEvidenceList.length} image asset{imageEvidenceList.length === 1 ? '' : 's'}
            </p>
          </div>
          <button
            onClick={onClose}
            className="text-slate-400 hover:text-slate-200 text-lg px-2 py-1 rounded cursor-pointer"
            aria-label="Close visual search modal"
          >
            ✕
          </button>
        </div>

        {/* Mode Switch & Index Bar */}
        <div className="px-5 pt-4 pb-3 border-b border-slate-800 bg-slate-950/40 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="inline-flex rounded-lg bg-slate-950 p-1 border border-slate-800">
              <button
                type="button"
                onClick={() => {
                  setMode('text_to_image')
                  setError(null)
                }}
                className={`px-3 py-1.5 rounded-md text-xs font-semibold transition cursor-pointer ${
                  mode === 'text_to_image'
                    ? 'bg-indigo-600 text-white'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                Text-to-Image (CLIP)
              </button>
              <button
                type="button"
                onClick={() => {
                  setMode('visual')
                  setError(null)
                }}
                className={`px-3 py-1.5 rounded-md text-xs font-semibold transition cursor-pointer ${
                  mode === 'visual'
                    ? 'bg-indigo-600 text-white'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                Image-to-Image
              </button>
            </div>

            <button
              type="button"
              onClick={handleIndexAllCaseImages}
              disabled={indexing || loading || imageEvidenceList.length === 0}
              className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-purple-300 border border-slate-700 rounded-lg text-xs font-medium transition cursor-pointer"
            >
              {indexing ? 'Indexing CLIP Vectors...' : 'Index Case Images'}
            </button>
          </div>

          {/* Search Form */}
          <form onSubmit={handleSearch} className="space-y-2.5">
            {mode === 'text_to_image' ? (
              <div className="flex flex-col sm:flex-row gap-2.5">
                <input
                  type="text"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Describe visual evidence (e.g., dark sedan parked at night, receipt scan)..."
                  className="flex-1 bg-slate-950 border border-slate-800 rounded-lg px-3.5 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-indigo-500"
                  disabled={loading}
                />
                <div className="flex items-center gap-2">
                  <select
                    value={topK}
                    onChange={(e) => setTopK(Number(e.target.value))}
                    className="bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-2 text-xs text-slate-300 focus:outline-none focus:border-indigo-500"
                    disabled={loading}
                    aria-label="Top K visual results"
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
                    {loading ? 'Searching...' : 'Search Images'}
                  </button>
                </div>
              </div>
            ) : (
              <div className="flex flex-col sm:flex-row gap-2.5 items-stretch sm:items-center">
                <select
                  value={activeSourceId}
                  onChange={(e) => setSelectedEvidenceId(Number(e.target.value))}
                  disabled={loading || imageEvidenceList.length === 0}
                  className="flex-1 bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
                  aria-label="Select source image evidence"
                >
                  {imageEvidenceList.length === 0 ? (
                    <option value={0}>No image evidence uploaded in this case</option>
                  ) : (
                    imageEvidenceList.map((ev) => (
                      <option key={ev.id} value={ev.id}>
                        #{ev.id} — {ev.original_filename}
                      </option>
                    ))
                  )}
                </select>
                <label className="flex items-center gap-1.5 text-[11px] text-slate-400 px-1 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={includeSelf}
                    onChange={(e) => setIncludeSelf(e.target.checked)}
                    className="rounded border-slate-700 bg-slate-950"
                  />
                  Include source
                </label>
                <button
                  type="submit"
                  disabled={loading || !activeSourceId}
                  className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-semibold rounded-lg transition cursor-pointer whitespace-nowrap"
                >
                  {loading ? 'Matching...' : 'Find Visually Similar'}
                </button>
              </div>
            )}
          </form>
        </div>

        {/* Results & Disclaimer Body */}
        <div className="p-5 overflow-y-auto space-y-4 flex-1 text-xs">
          {indexNotice && (
            <div className="p-3 bg-emerald-950/40 border border-emerald-800 rounded-lg text-emerald-300">
              {indexNotice}
            </div>
          )}

          {error && (
            <div className="p-3.5 bg-rose-950/40 border border-rose-800 rounded-lg text-rose-300">
              {error}
            </div>
          )}

          {searchResponse && (
            <>
              {apiDisclaimer && (
                <div
                  role="note"
                  aria-label="Forensic visual similarity disclaimer"
                  className="p-3.5 bg-amber-950/40 border border-amber-700/60 rounded-lg text-amber-200 leading-relaxed"
                >
                  {apiDisclaimer}
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400 bg-slate-950 px-3.5 py-2 rounded-lg border border-slate-800">
                <span>
                  Matches:{' '}
                  <strong className="text-slate-200 font-mono">{searchResponse.total_matches}</strong>
                  {' • '}Mode:{' '}
                  <span className="text-purple-300 font-mono">{searchResponse.search_mode}</span>
                </span>
                <span className="font-mono text-slate-400 truncate">
                  Model: <span className="text-indigo-400">{searchResponse.model_name}</span> • Rev:{' '}
                  <span className="text-slate-300" title={searchResponse.model_version}>
                    {searchResponse.model_version.slice(0, 12)}
                  </span>
                </span>
              </div>

              {searchResponse.results.length === 0 ? (
                <div className="text-center py-10 text-slate-400 bg-slate-950/50 rounded-xl border border-slate-800">
                  <p className="font-semibold text-slate-300">
                    No matching image assets found in this case.
                  </p>
                  <p className="text-[11px] text-slate-500 mt-1">
                    Click &ldquo;Index Case Images&rdquo; above if uploaded images have not been embedded yet.
                  </p>
                </div>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  {searchResponse.results.map((item, idx) => (
                    <div
                      key={`${item.evidence_id}-${idx}`}
                      className="bg-slate-950/80 border border-slate-800 rounded-xl p-3.5 space-y-2.5 hover:border-slate-700 transition flex flex-col"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-300 font-bold">
                            #{idx + 1}
                          </span>
                          <span
                            className="font-semibold text-slate-100 truncate"
                            title={item.original_filename}
                          >
                            {item.original_filename}
                          </span>
                        </div>
                        <span className="px-2 py-0.5 rounded text-[11px] font-mono font-bold bg-purple-950/80 border border-purple-800 text-purple-300 whitespace-nowrap">
                          {item.similarity_score.toFixed(4)}
                        </span>
                      </div>

                      <div className="h-36 bg-slate-900 rounded-lg border border-slate-800/80 overflow-hidden flex items-center justify-center">
                        <img
                          src={getEvidenceDownloadUrl(item.evidence_id)}
                          alt={item.original_filename}
                          className="max-h-full max-w-full object-contain"
                        />
                      </div>

                      <div className="flex items-center justify-between text-[10px] font-mono text-slate-500">
                        <span>Evidence ID #{item.evidence_id}</span>
                        <span>Rev: {item.model_version.slice(0, 10)}</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}

          {!searchResponse && !error && !loading && (
            <div className="text-center py-10 text-slate-500">
              {mode === 'text_to_image'
                ? `Enter a visual description to search CLIP-indexed images inside Case ${caseNumber}.`
                : `Select a source image above to locate visually similar evidence inside Case ${caseNumber}.`}
            </div>
          )}
        </div>

        {/* Modal Footer */}
        <div className="p-4 border-t border-slate-800 flex justify-end">
          <button
            onClick={onClose}
            className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium rounded-lg cursor-pointer"
          >
            Close Visual Search
          </button>
        </div>
      </div>
    </div>
  )
}
