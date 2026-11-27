import React, { useEffect, useState } from 'react'
import { fetchCaseDetail } from '../services/api'
import type { CaseDetail as CaseDetailType, Evidence } from '../types'
import { EvidenceTable } from './EvidenceTable'
import { EvidenceUploader } from './EvidenceUploader'

interface CaseDetailProps {
  caseId: number
  onBack: () => void
}

export const CaseDetailView: React.FC<CaseDetailProps> = ({ caseId, onBack }) => {
  const [caseData, setCaseData] = useState<CaseDetailType | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const loadCase = async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await fetchCaseDetail(caseId)
      setCaseData(data)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to load case')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadCase()
  }, [caseId])

  const handleEvidenceUploaded = (newEvidence: Evidence) => {
    if (caseData) {
      setCaseData({
        ...caseData,
        evidence_items: [newEvidence, ...caseData.evidence_items],
      })
    }
  }

  if (loading) {
    return (
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-12 text-center text-slate-400">
        Loading case details and evidence vault...
      </div>
    )
  }

  if (error || !caseData) {
    return (
      <div className="bg-rose-950/40 border border-rose-800 rounded-xl p-6 text-rose-300 space-y-4">
        <div>Error loading case: {error}</div>
        <button
          onClick={onBack}
          className="px-4 py-2 bg-slate-800 text-slate-200 text-xs font-semibold rounded-lg"
        >
          ← Return to Cases
        </button>
      </div>
    )
  }

  return (
    <div className="space-y-6">
      {/* Case Header Banner */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-6 shadow-xl flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <button
            onClick={onBack}
            className="text-xs text-indigo-400 hover:text-indigo-300 font-semibold mb-2 flex items-center gap-1 cursor-pointer"
          >
            ← Back to All Cases
          </button>
          <div className="flex items-center gap-3">
            <h2 className="text-2xl font-bold text-slate-100">{caseData.case_name}</h2>
            <span className="font-mono text-xs px-2.5 py-0.5 rounded bg-indigo-500/20 text-indigo-400 border border-indigo-500/30">
              {caseData.case_number}
            </span>
            <span className="text-xs px-2.5 py-0.5 rounded font-bold uppercase bg-emerald-950 text-emerald-400 border border-emerald-800">
              {caseData.status}
            </span>
          </div>
          {caseData.description && (
            <p className="text-sm text-slate-400 mt-2 max-w-3xl">{caseData.description}</p>
          )}
        </div>

        <div className="flex gap-4 border-t md:border-t-0 md:border-l border-slate-800 pt-3 md:pt-0 md:pl-6 text-xs text-slate-400">
          <div>
            <span className="block text-slate-500 uppercase text-[10px] font-semibold">Evidence Items</span>
            <strong className="text-xl font-bold text-slate-100 font-mono">
              {caseData.evidence_items.length}
            </strong>
          </div>
          <div>
            <span className="block text-slate-500 uppercase text-[10px] font-semibold">Created</span>
            <span className="text-slate-300 font-mono">
              {new Date(caseData.created_at).toLocaleDateString()}
            </span>
          </div>
        </div>
      </div>

      {/* Upload Zone */}
      <EvidenceUploader caseId={caseData.id} onEvidenceUploaded={handleEvidenceUploaded} />

      {/* Evidence Table */}
      <EvidenceTable evidenceList={caseData.evidence_items} onRefreshNeeded={loadCase} />
    </div>
  )
}
