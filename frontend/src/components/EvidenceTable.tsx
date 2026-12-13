import React, { useState } from 'react'
import {
  fetchEvidenceMetadata,
  fetchEvidenceProvenance,
  generateImageEmbedding,
  generateTextEmbeddings,
  getEvidenceDownloadUrl,
  triggerFeatureExtraction,
  verifyEvidenceIntegrity,
} from '../services/api'
import type { Evidence, Provenance } from '../types'
import { MetadataModal } from './MetadataModal'
import { ProvenanceModal } from './ProvenanceModal'

interface EvidenceTableProps {
  evidenceList: Evidence[]
  onRefreshNeeded: () => void
}

export const EvidenceTable: React.FC<EvidenceTableProps> = ({
  evidenceList,
  onRefreshNeeded,
}) => {
  const [selectedMeta, setSelectedMeta] = useState<{
    filename: string
    fileType: string
    sha256: string
    metadata: Record<string, unknown> | null
  } | null>(null)

  const [selectedProv, setSelectedProv] = useState<Provenance | null>(null)
  const [verifyingId, setVerifyingId] = useState<number | null>(null)
  const [processingKey, setProcessingKey] = useState<string | null>(null)
  const [actionNotice, setActionNotice] = useState<string | null>(null)
  const [verifyStatus, setVerifyStatus] = useState<Record<number, { matches: boolean; message: string }>>({})
  const [copiedHash, setCopiedHash] = useState<string | null>(null)

  const handleExtractFeatures = async (ev: Evidence) => {
    setProcessingKey(`feat-${ev.id}`)
    setActionNotice(null)
    try {
      const res = await triggerFeatureExtraction(ev.id, false)
      setActionNotice(
        `Extracted features for ${ev.original_filename} (${res.modality}: ${res.extraction_status}).`
      )
      onRefreshNeeded()
    } catch (err: unknown) {
      setActionNotice(
        err instanceof Error ? err.message : `Feature extraction failed for ${ev.original_filename}`
      )
    } finally {
      setProcessingKey(null)
    }
  }

  const handleGenerateEmbeddings = async (ev: Evidence) => {
    setProcessingKey(`emb-${ev.id}`)
    setActionNotice(null)
    try {
      if (ev.file_type.toUpperCase() === 'IMAGE') {
        const res = await generateImageEmbedding(ev.id, false)
        setActionNotice(`CLIP embedding for ${ev.original_filename}: ${res.status}.`)
      } else {
        const res = await generateTextEmbeddings(ev.id, false)
        setActionNotice(
          `Text embeddings for ${ev.original_filename}: ${res.embedded_chunks}/${res.total_chunks} chunks (${res.status}).`
        )
      }
      onRefreshNeeded()
    } catch (err: unknown) {
      setActionNotice(
        err instanceof Error ? err.message : `Embedding generation failed for ${ev.original_filename}`
      )
    } finally {
      setProcessingKey(null)
    }
  }

  const handleVerify = async (ev: Evidence) => {
    setVerifyingId(ev.id)
    try {
      const res = await verifyEvidenceIntegrity(ev.id)
      setVerifyStatus((prev) => ({
        ...prev,
        [ev.id]: { matches: res.matches, message: res.message },
      }))
      onRefreshNeeded()
    } catch (err: unknown) {
      setVerifyStatus((prev) => ({
        ...prev,
        [ev.id]: {
          matches: false,
          message: err instanceof Error ? err.message : 'Verification failed',
        },
      }))
    } finally {
      setVerifyingId(null)
    }
  }

  const handleOpenMeta = async (ev: Evidence) => {
    try {
      const res = await fetchEvidenceMetadata(ev.id)
      setSelectedMeta({
        filename: ev.original_filename,
        fileType: ev.file_type,
        sha256: ev.sha256_hash,
        metadata: (res.metadata as Record<string, unknown>) || {},
      })
    } catch {
      setSelectedMeta({
        filename: ev.original_filename,
        fileType: ev.file_type,
        sha256: ev.sha256_hash,
        metadata: ev.extracted_metadata || {},
      })
    }
  }

  const handleOpenProv = async (ev: Evidence) => {
    try {
      const res = await fetchEvidenceProvenance(ev.id)
      setSelectedProv(res)
    } catch {
      alert('Unable to load provenance records.')
    }
  }

  const copyHash = (hash: string) => {
    navigator.clipboard.writeText(hash)
    setCopiedHash(hash)
    setTimeout(() => setCopiedHash(null), 2000)
  }

  const formatSize = (bytes: number): string => {
    if (bytes < 1024) return `${bytes} B`
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
  }

  const getTypeBadge = (type: string) => {
    switch (type.toUpperCase()) {
      case 'IMAGE':
        return 'bg-purple-950/70 border-purple-800 text-purple-300'
      case 'VIDEO':
        return 'bg-rose-950/70 border-rose-800 text-rose-300'
      case 'AUDIO':
        return 'bg-amber-950/70 border-amber-800 text-amber-300'
      case 'DOCUMENT':
        return 'bg-blue-950/70 border-blue-800 text-blue-300'
      case 'LOG':
        return 'bg-emerald-950/70 border-emerald-800 text-emerald-300'
      default:
        return 'bg-slate-800 border-slate-700 text-slate-300'
    }
  }

  if (evidenceList.length === 0) {
    return (
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-8 text-center text-slate-400">
        <p className="text-sm font-medium">No evidence assets registered in this case yet.</p>
        <p className="text-xs text-slate-500 mt-1">
          Use the ingestion dropzone above to upload multimodal forensic files.
        </p>
      </div>
    )
  }

  return (
    <>
      <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-xl">
        <div className="px-6 py-4 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-semibold text-slate-100">Ingested Evidence Vault</h3>
          <span className="text-xs bg-slate-800 text-slate-300 px-2.5 py-1 rounded font-mono">
            {evidenceList.length} items
          </span>
        </div>
        {actionNotice && (
          <div className="px-6 py-2.5 bg-slate-950/90 border-b border-slate-800 text-xs text-indigo-300">
            {actionNotice}
          </div>
        )}

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-950/80 uppercase font-semibold tracking-wider text-slate-400 border-b border-slate-800">
              <tr>
                <th className="px-4 py-3">Type</th>
                <th className="px-4 py-3">Filename</th>
                <th className="px-4 py-3">SHA-256 Cryptographic Fingerprint</th>
                <th className="px-4 py-3">Size</th>
                <th className="px-4 py-3">Integrity</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80 text-slate-300">
              {evidenceList.map((ev) => {
                const verified = verifyStatus[ev.id]
                return (
                  <tr key={ev.id} className="hover:bg-slate-800/30 transition">
                    <td className="px-4 py-3 whitespace-nowrap">
                      <span
                        className={`px-2 py-0.5 rounded font-bold uppercase tracking-wider text-[10px] border ${getTypeBadge(
                          ev.file_type
                        )}`}
                      >
                        {ev.file_type}
                      </span>
                    </td>
                    <td className="px-4 py-3 font-medium text-slate-100 max-w-[180px] truncate">
                      <span title={ev.original_filename}>{ev.original_filename}</span>
                      {ev.source_device && (
                        <span className="block text-[10px] text-slate-500 truncate">
                          Src: {ev.source_device}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 font-mono text-[11px] text-slate-400">
                      <div className="flex items-center gap-1.5">
                        <span className="text-slate-300" title={ev.sha256_hash}>
                          {ev.sha256_hash.substring(0, 14)}...{ev.sha256_hash.substring(58)}
                        </span>
                        <button
                          onClick={() => copyHash(ev.sha256_hash)}
                          className="hover:text-indigo-400 text-slate-500 transition px-1"
                          title="Copy Full SHA-256"
                        >
                          {copiedHash === ev.sha256_hash ? '✓' : '⧉'}
                        </button>
                      </div>
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-400 whitespace-nowrap">
                      {formatSize(ev.file_size)}
                    </td>
                    <td className="px-4 py-3 whitespace-nowrap">
                      {verified ? (
                        <span
                          className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase ${
                            verified.matches
                              ? 'bg-emerald-950 border border-emerald-800 text-emerald-400'
                              : 'bg-rose-950 border border-rose-800 text-rose-400'
                          }`}
                        >
                          {verified.matches ? 'Verified' : 'Compromised'}
                        </span>
                      ) : (
                        <span className="px-2 py-0.5 rounded text-[10px] font-mono bg-slate-800 text-slate-400">
                          Registered
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right whitespace-nowrap space-x-1.5">
                      {/* Extract Features */}
                      <button
                        onClick={() => handleExtractFeatures(ev)}
                        disabled={processingKey !== null}
                        className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-sky-300 rounded font-medium transition cursor-pointer disabled:opacity-50"
                        title="Extract multimodal structural & EXIF features"
                      >
                        {processingKey === `feat-${ev.id}` ? 'Extracting...' : 'Features'}
                      </button>

                      {/* Generate Embeddings */}
                      <button
                        onClick={() => handleGenerateEmbeddings(ev)}
                        disabled={processingKey !== null}
                        className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-purple-300 rounded font-medium transition cursor-pointer disabled:opacity-50"
                        title="Generate MiniLM text or CLIP image embeddings"
                      >
                        {processingKey === `emb-${ev.id}` ? 'Embedding...' : 'Embed'}
                      </button>

                      {/* Verify Button */}
                      <button
                        onClick={() => handleVerify(ev)}
                        disabled={verifyingId === ev.id}
                        className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded font-medium transition cursor-pointer disabled:opacity-50"
                        title="Recalculate SHA-256 from disk"
                      >
                        {verifyingId === ev.id ? 'Verifying...' : 'Verify'}
                      </button>

                      {/* Metadata Button */}
                      <button
                        onClick={() => handleOpenMeta(ev)}
                        className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-indigo-400 rounded font-medium transition cursor-pointer"
                        title="View Extracted Metadata"
                      >
                        Metadata
                      </button>

                      {/* Provenance Button */}
                      <button
                        onClick={() => handleOpenProv(ev)}
                        className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-emerald-400 rounded font-medium transition cursor-pointer"
                        title="View Chain-of-Custody"
                      >
                        Provenance
                      </button>

                      {/* Download */}
                      <a
                        href={getEvidenceDownloadUrl(ev.id)}
                        target="_blank"
                        rel="noreferrer"
                        className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded font-medium transition inline-block"
                        title="Download raw original evidence"
                      >
                        Download
                      </a>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Metadata Viewer Modal */}
      {selectedMeta && (
        <MetadataModal
          isOpen={true}
          onClose={() => setSelectedMeta(null)}
          filename={selectedMeta.filename}
          fileType={selectedMeta.fileType}
          sha256={selectedMeta.sha256}
          metadata={selectedMeta.metadata}
        />
      )}

      {/* Provenance Viewer Modal */}
      {selectedProv && (
        <ProvenanceModal
          isOpen={true}
          onClose={() => setSelectedProv(null)}
          provenance={selectedProv}
        />
      )}
    </>
  )
}
