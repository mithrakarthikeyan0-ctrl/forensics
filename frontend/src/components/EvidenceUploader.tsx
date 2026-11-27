import React, { useRef, useState } from 'react'
import { uploadEvidence } from '../services/api'
import type { Evidence } from '../types'

interface EvidenceUploaderProps {
  caseId: number
  onEvidenceUploaded: (evidence: Evidence) => void
}

export const EvidenceUploader: React.FC<EvidenceUploaderProps> = ({
  caseId,
  onEvidenceUploaded,
}) => {
  const [isDragging, setIsDragging] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [sourceDevice, setSourceDevice] = useState('')
  const [sourceDescription, setSourceDescription] = useState('')
  const [statusMessage, setStatusMessage] = useState<{ type: 'success' | 'error'; text: string } | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const handleFiles = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return

    setUploading(true)
    setStatusMessage(null)

    const file = fileList[0]
    try {
      const result = await uploadEvidence(
        caseId,
        file,
        sourceDevice.trim() || undefined,
        sourceDescription.trim() || undefined
      )
      setStatusMessage({
        type: 'success',
        text: `Successfully ingested "${file.name}" (SHA-256: ${result.sha256_hash.substring(0, 16)}...)`,
      })
      onEvidenceUploaded(result)
      if (fileInputRef.current) fileInputRef.current.value = ''
    } catch (err: unknown) {
      setStatusMessage({
        type: 'error',
        text: err instanceof Error ? err.message : 'Ingestion failed.',
      })
    } finally {
      setUploading(false)
    }
  }

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-6 shadow-xl space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-3 border-b border-slate-800">
        <div>
          <h3 className="text-lg font-semibold text-slate-100">Ingest Digital Evidence Asset</h3>
          <p className="text-xs text-slate-400">
            Accepts raw files, calculates SHA-256 fingerprints, extracts metadata, and binds to chain-of-custody.
          </p>
        </div>
        <span className="text-xs font-mono bg-indigo-500/10 text-indigo-400 border border-indigo-500/20 px-2.5 py-1 rounded self-start">
          Max: 100 MB
        </span>
      </div>

      {/* Metadata input fields */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label className="block text-xs font-medium text-slate-400 mb-1">
            Source Device / Origin
          </label>
          <input
            type="text"
            value={sourceDevice}
            onChange={(e) => setSourceDevice(e.target.value)}
            placeholder="e.g. iPhone 15 Pro, Linux Server, USB Drive"
            className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
          />
        </div>
        <div>
          <label className="block text-xs font-medium text-slate-400 mb-1">
            Acquisition Description / Context
          </label>
          <input
            type="text"
            value={sourceDescription}
            onChange={(e) => setSourceDescription(e.target.value)}
            placeholder="e.g. Bitstream image seized at crime scene"
            className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
          />
        </div>
      </div>

      {/* Drag & Drop Zone */}
      <div
        onDragOver={(e) => {
          e.preventDefault()
          setIsDragging(true)
        }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={(e) => {
          e.preventDefault()
          setIsDragging(false)
          handleFiles(e.dataTransfer.files)
        }}
        onClick={() => fileInputRef.current?.click()}
        className={`border-2 border-dashed rounded-xl p-8 text-center cursor-pointer transition-all ${
          isDragging
            ? 'border-indigo-500 bg-indigo-950/20'
            : 'border-slate-800 hover:border-slate-700 bg-slate-950/40'
        }`}
      >
        <input
          ref={fileInputRef}
          type="file"
          onChange={(e) => handleFiles(e.target.files)}
          className="hidden"
        />

        <div className="flex flex-col items-center justify-center space-y-2">
          <div className="w-12 h-12 rounded-full bg-indigo-600/20 text-indigo-400 flex items-center justify-center text-xl font-bold">
            {uploading ? '⏳' : '⬆'}
          </div>
          <div className="text-sm font-medium text-slate-200">
            {uploading ? 'Processing evidence & calculating SHA-256...' : 'Drop evidence file here or click to browse'}
          </div>
          <div className="text-xs text-slate-500">
            Supported formats: JPG, PNG, WEBP, MP4, AVI, MOV, MKV, MP3, WAV, M4A, PDF, DOCX, TXT, LOG, CSV, JSON
          </div>
        </div>
      </div>

      {/* Format pills */}
      <div className="flex flex-wrap gap-1.5 text-[11px] text-slate-400">
        <span className="font-semibold text-slate-300">Supported:</span>
        <span className="px-2 py-0.5 rounded bg-purple-950/60 border border-purple-800/40 text-purple-300">Images (JPG, PNG, WEBP)</span>
        <span className="px-2 py-0.5 rounded bg-rose-950/60 border border-rose-800/40 text-rose-300">Videos (MP4, AVI, MOV, MKV)</span>
        <span className="px-2 py-0.5 rounded bg-amber-950/60 border border-amber-800/40 text-amber-300">Audio (MP3, WAV, M4A)</span>
        <span className="px-2 py-0.5 rounded bg-blue-950/60 border border-blue-800/40 text-blue-300">Documents (PDF, TXT, DOCX)</span>
        <span className="px-2 py-0.5 rounded bg-emerald-950/60 border border-emerald-800/40 text-emerald-300">Logs & Data (LOG, CSV, JSON)</span>
      </div>

      {/* Feedback Alert */}
      {statusMessage && (
        <div
          className={`p-3 rounded-lg text-xs font-medium border ${
            statusMessage.type === 'success'
              ? 'bg-emerald-950/50 border-emerald-800 text-emerald-300'
              : 'bg-rose-950/50 border-rose-800 text-rose-300'
          }`}
        >
          {statusMessage.text}
        </div>
      )}
    </div>
  )
}
