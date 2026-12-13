import React, { useCallback, useEffect, useState } from 'react'
import { fetchCaseDetail, fetchCaseWorkflowSummary } from '../services/api'
import type { CaseDetail as CaseDetailType, CaseWorkflowSummary, Evidence } from '../types'
import { CaseWorkflowStrip, type CaseSectionTab } from './CaseWorkflowStrip'
import { ClaimsAndRelationshipsPanel } from './ClaimsAndRelationshipsPanel'
import { ConflictDashboard } from './ConflictDashboard'
import { EvidenceTable } from './EvidenceTable'
import { EvidenceUploader } from './EvidenceUploader'
import { SearchModal } from './SearchModal'
import { TemporalTimeline } from './TemporalTimeline'
import { VisualSearchModal } from './VisualSearchModal'

interface CaseDetailProps {
  caseId: number
  onBack: () => void
}

export const CaseDetailView: React.FC<CaseDetailProps> = ({ caseId, onBack }) => {
  const [caseData, setCaseData] = useState<CaseDetailType | null>(null)
  const [workflowSummary, setWorkflowSummary] = useState<CaseWorkflowSummary | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [isSearchOpen, setIsSearchOpen] = useState(false)
  const [isVisualSearchOpen, setIsVisualSearchOpen] = useState(false)
  const [activeSection, setActiveSection] = useState<CaseSectionTab>('evidence')

  const refreshWorkflowSummary = useCallback(async () => {
    try {
      const summary = await fetchCaseWorkflowSummary(caseId)
      setWorkflowSummary(summary)
    } catch {
      // Keep UI responsive even if workflow summary refresh fails transiently
    }
  }, [caseId])

  const loadCase = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [data, summary] = await Promise.all([
        fetchCaseDetail(caseId),
        fetchCaseWorkflowSummary(caseId),
      ])
      setCaseData(data)
      setWorkflowSummary(summary)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to load case')
    } finally {
      setLoading(false)
    }
  }, [caseId])

  useEffect(() => {
    let cancelled = false
    Promise.all([fetchCaseDetail(caseId), fetchCaseWorkflowSummary(caseId)])
      .then(([data, summary]) => {
        if (!cancelled) {
          setCaseData(data)
          setWorkflowSummary(summary)
          setError(null)
          setLoading(false)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Failed to load case')
          setLoading(false)
        }
      })
    return () => {
      cancelled = true
    }
  }, [caseId])

  const handleEvidenceUploaded = (newEvidence: Evidence) => {
    if (caseData) {
      setCaseData({
        ...caseData,
        evidence_items: [newEvidence, ...caseData.evidence_items],
      })
    }
    void refreshWorkflowSummary()
  }

  if (loading) {
    return (
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-12 text-center text-slate-400">
        Loading case details, workflow readiness, and evidence vault...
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

  const flaggedConflictsCount = workflowSummary
    ? workflowSummary.conflicts_detected_count + workflowSummary.conflicts_requires_review_count
    : 0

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
          <div className="flex flex-wrap items-center gap-3">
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

        <div className="flex flex-wrap items-center gap-4 border-t md:border-t-0 md:border-l border-slate-800 pt-3 md:pt-0 md:pl-6 text-xs text-slate-400">
          <div>
            <span className="block text-slate-500 uppercase text-[10px] font-semibold">
              Evidence Items
            </span>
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
          <button
            onClick={() => setIsSearchOpen(true)}
            className="px-3.5 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold rounded-lg shadow-indigo-500/20 shadow-md transition cursor-pointer whitespace-nowrap"
          >
            Semantic Search
          </button>
          <button
            onClick={() => setIsVisualSearchOpen(true)}
            className="px-3.5 py-2 bg-purple-600 hover:bg-purple-500 text-white text-xs font-semibold rounded-lg shadow-purple-500/20 shadow-md transition cursor-pointer whitespace-nowrap"
          >
            Visual Search
          </button>
        </div>
      </div>

      {/* Connected 12-Stage Workflow Readiness Strip */}
      <CaseWorkflowStrip
        summary={workflowSummary}
        activeSection={activeSection}
        onNavigateSection={(sec) => setActiveSection(sec)}
      />

      {/* Section Switcher */}
      <div className="flex flex-wrap items-center gap-2 border-b border-slate-800 pb-3">
        <button
          type="button"
          onClick={() => setActiveSection('evidence')}
          className={`px-4 py-2 rounded-lg text-xs font-semibold transition cursor-pointer ${activeSection === 'evidence'
              ? 'bg-indigo-600 text-white'
              : 'bg-slate-900 text-slate-300 hover:bg-slate-800 border border-slate-800'
            }`}
        >
          Evidence Vault ({caseData.evidence_items.length})
        </button>
        <button
          type="button"
          onClick={() => setActiveSection('temporal')}
          className={`px-4 py-2 rounded-lg text-xs font-semibold transition cursor-pointer ${activeSection === 'temporal'
              ? 'bg-indigo-600 text-white'
              : 'bg-slate-900 text-slate-300 hover:bg-slate-800 border border-slate-800'
            }`}
        >
          Temporal Intelligence Timeline ({workflowSummary?.temporal_observations_count ?? 0})
        </button>
        <button
          type="button"
          onClick={() => setActiveSection('claims')}
          className={`px-4 py-2 rounded-lg text-xs font-semibold transition cursor-pointer ${activeSection === 'claims'
              ? 'bg-indigo-600 text-white'
              : 'bg-slate-900 text-slate-300 hover:bg-slate-800 border border-slate-800'
            }`}
        >
          Claims &amp; Relationships ({workflowSummary?.claims_count ?? 0})
        </button>
        <button
          type="button"
          onClick={() => setActiveSection('conflicts')}
          className={`px-4 py-2 rounded-lg text-xs font-semibold transition cursor-pointer ${activeSection === 'conflicts'
              ? 'bg-indigo-600 text-white'
              : 'bg-slate-900 text-slate-300 hover:bg-slate-800 border border-slate-800'
            }`}
        >
          Conflict Review Dashboard ({flaggedConflictsCount} flagged /{' '}
          {workflowSummary?.conflicts_total_count ?? 0} total)
        </button>
      </div>

      {activeSection === 'evidence' && (
        <>
          <EvidenceUploader caseId={caseData.id} onEvidenceUploaded={handleEvidenceUploaded} />
          <EvidenceTable evidenceList={caseData.evidence_items} onRefreshNeeded={loadCase} />
        </>
      )}

      {activeSection === 'temporal' && (
        <TemporalTimeline caseId={caseData.id} caseNumber={caseData.case_number} />
      )}

      {activeSection === 'claims' && (
        <ClaimsAndRelationshipsPanel
          caseId={caseData.id}
          onWorkflowChanged={() => void refreshWorkflowSummary()}
          onOpenConflicts={() => setActiveSection('conflicts')}
        />
      )}

      {activeSection === 'conflicts' && (
        <ConflictDashboard
          caseId={caseData.id}
          caseNumber={caseData.case_number}
          onWorkflowChanged={() => void refreshWorkflowSummary()}
        />
      )}

      {/* Case-Scoped Semantic Search Modal */}
      <SearchModal
        isOpen={isSearchOpen}
        onClose={() => setIsSearchOpen(false)}
        caseId={caseData.id}
        caseName={caseData.case_name}
        caseNumber={caseData.case_number}
      />

      {/* Case-Scoped CLIP Visual Search Modal */}
      <VisualSearchModal
        isOpen={isVisualSearchOpen}
        onClose={() => setIsVisualSearchOpen(false)}
        caseId={caseData.id}
        caseName={caseData.case_name}
        caseNumber={caseData.case_number}
        imageEvidenceList={caseData.evidence_items.filter(
          (ev) => ev.file_type.toUpperCase() === 'IMAGE'
        )}
      />
    </div>
  )
}
