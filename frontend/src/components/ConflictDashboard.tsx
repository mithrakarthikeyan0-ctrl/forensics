import React, { useCallback, useEffect, useState } from 'react'
import {
  analyzeCaseConflicts,
  fetchCaseConflictDetail,
  fetchCaseConflicts,
  submitConflictReview,
} from '../services/api'
import type {
  ConflictAssessment,
  ConflictDetailResponse,
  ConflictOverviewSummary,
  ConflictReviewDecisionType,
} from '../types'

interface ConflictDashboardProps {
  caseId: number
  caseNumber: string
  onWorkflowChanged: () => void
}

const EPISTEMIC_CAUTION_TEXT =
  'Automated findings are investigative indicators, not proof of authenticity, manipulation, guilt or factual truth. Human assessment is required.'

function getDecisionBadge(state: string): { label: string; className: string } {
  switch (state) {
    case 'DETECTED':
      return {
        label: 'DETECTED',
        className: 'bg-rose-950/70 border-rose-700 text-rose-300',
      }
    case 'REQUIRES_REVIEW':
      return {
        label: 'REQUIRES_REVIEW',
        className: 'bg-amber-950/70 border-amber-700 text-amber-300',
      }
    case 'SUPPRESSED':
      return {
        label: 'SUPPRESSED (Not a Conflict)',
        className: 'bg-slate-800/90 border-slate-600 text-slate-300',
      }
    case 'INSUFFICIENT_INFORMATION':
      return {
        label: 'INSUFFICIENT_INFORMATION',
        className: 'bg-sky-950/60 border-sky-800 text-sky-300',
      }
    default:
      return {
        label: state,
        className: 'bg-slate-800 border-slate-700 text-slate-300',
      }
  }
}

function getSeverityBadge(severity: string): string {
  switch (severity) {
    case 'CRITICAL':
      return 'bg-rose-950 border-rose-600 text-rose-200'
    case 'HIGH':
      return 'bg-orange-950 border-orange-700 text-orange-300'
    case 'MEDIUM':
      return 'bg-amber-950 border-amber-700 text-amber-300'
    case 'LOW':
      return 'bg-slate-800 border-slate-600 text-slate-300'
    default:
      return 'bg-slate-900 border-slate-700 text-slate-400'
  }
}

function getReviewStatusBadge(status: string): string {
  switch (status) {
    case 'ACCEPTED':
      return 'bg-emerald-950/70 border-emerald-700 text-emerald-300'
    case 'REJECTED':
      return 'bg-slate-800 border-slate-600 text-slate-300 line-through'
    case 'DEFERRED':
      return 'bg-amber-950/70 border-amber-700 text-amber-300'
    case 'INCONCLUSIVE':
      return 'bg-purple-950/70 border-purple-700 text-purple-300'
    case 'SUPPRESSED_INSUFFICIENT_CONTEXT':
      return 'bg-slate-900 border-slate-700 text-slate-400'
    default:
      return 'bg-indigo-950/70 border-indigo-700 text-indigo-300'
  }
}

export const ConflictDashboard: React.FC<ConflictDashboardProps> = ({
  caseId,
  caseNumber,
  onWorkflowChanged,
}) => {
  const [conflicts, setConflicts] = useState<ConflictAssessment[]>([])
  const [summary, setSummary] = useState<ConflictOverviewSummary | null>(null)
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [analyzing, setAnalyzing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  // Filters
  const [categoryFilter, setCategoryFilter] = useState('')
  const [decisionFilter, setDecisionFilter] = useState('')
  const [severityFilter, setSeverityFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [includeSuppressed, setIncludeSuppressed] = useState(true)
  const [includeHistorical, setIncludeHistorical] = useState(false)

  // Detail & Audited Review Drawer State
  const [detail, setDetail] = useState<ConflictDetailResponse | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [reviewDecision, setReviewDecision] = useState<ConflictReviewDecisionType>('ACCEPTED')
  const [reviewerAttr, setReviewerAttr] = useState('Lead Investigator (Local Demo)')
  const [reviewerNotes, setReviewerNotes] = useState('')
  const [reviewSubmitting, setReviewSubmitting] = useState(false)
  const [reviewError, setReviewError] = useState<string | null>(null)
  const [reviewSuccess, setReviewSuccess] = useState<string | null>(null)

  const loadConflicts = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await fetchCaseConflicts(caseId, {
        conflictCategory: categoryFilter || undefined,
        decisionState: decisionFilter || undefined,
        severity: severityFilter || undefined,
        assessmentStatus: statusFilter || undefined,
        includeSuppressed,
        includeHistorical,
        limit: 100,
      })
      setConflicts(res.items)
      setTotal(res.total)
      setSummary(res.summary ?? null)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to load conflict assessments')
    } finally {
      setLoading(false)
    }
  }, [
    caseId,
    categoryFilter,
    decisionFilter,
    severityFilter,
    statusFilter,
    includeSuppressed,
    includeHistorical,
  ])

  useEffect(() => {
    let cancelled = false
    fetchCaseConflicts(caseId, {
      conflictCategory: categoryFilter || undefined,
      decisionState: decisionFilter || undefined,
      severity: severityFilter || undefined,
      assessmentStatus: statusFilter || undefined,
      includeSuppressed,
      includeHistorical,
      limit: 100,
    })
      .then((res) => {
        if (!cancelled) {
          setConflicts(res.items)
          setTotal(res.total)
          setSummary(res.summary ?? null)
          setError(null)
          setLoading(false)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Failed to load conflict assessments')
          setLoading(false)
        }
      })
    return () => {
      cancelled = true
    }
  }, [
    caseId,
    categoryFilter,
    decisionFilter,
    severityFilter,
    statusFilter,
    includeSuppressed,
    includeHistorical,
  ])

  const handleRunAnalysis = async () => {
    setAnalyzing(true)
    setError(null)
    setNotice(null)
    try {
      const res = await analyzeCaseConflicts(caseId)
      setNotice(
        `Analysis complete (${res.detector_version}): ${res.detected_count} DETECTED, ` +
          `${res.requires_review_count} REQUIRES_REVIEW, ${res.suppressed_count} SUPPRESSED, ` +
          `${res.insufficient_information_count} INSUFFICIENT_INFORMATION. ` +
          `Preserved ${res.preserved_analyst_decisions} prior analyst decision(s).`
      )
      await loadConflicts()
      onWorkflowChanged()
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Conflict analysis failed')
    } finally {
      setAnalyzing(false)
    }
  }

  const handleOpenDetail = async (conflict: ConflictAssessment) => {
    setDetailLoading(true)
    setReviewError(null)
    setReviewSuccess(null)
    const canAccept =
      conflict.is_conflict &&
      conflict.conflict_category !== 'INSUFFICIENT_CORROBORATION' &&
      (conflict.decision_state === 'DETECTED' || conflict.decision_state === 'REQUIRES_REVIEW')
    setReviewDecision(canAccept ? 'ACCEPTED' : 'INCONCLUSIVE')
    setReviewerNotes('')
    try {
      const res = await fetchCaseConflictDetail(caseId, conflict.id)
      setDetail(res)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to fetch conflict detail')
    } finally {
      setDetailLoading(false)
    }
  }

  const handleSubmitReview = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!detail) return
    setReviewSubmitting(true)
    setReviewError(null)
    setReviewSuccess(null)
    try {
      const res = await submitConflictReview(caseId, detail.assessment.id, {
        review_decision: reviewDecision,
        reviewer_attribution: reviewerAttr,
        reviewer_notes: reviewerNotes,
      })
      setReviewSuccess(
        `Transition recorded: ${res.previous_assessment_status} -> ${res.new_assessment_status}`
      )
      setReviewerNotes('')
      const refreshed = await fetchCaseConflictDetail(caseId, detail.assessment.id)
      setDetail(refreshed)
      await loadConflicts()
      onWorkflowChanged()
    } catch (err: unknown) {
      setReviewError(err instanceof Error ? err.message : 'Failed to submit review')
    } finally {
      setReviewSubmitting(false)
    }
  }

  const s = summary || {
    total_current: 0,
    detected_count: 0,
    requires_review_count: 0,
    suppressed_count: 0,
    insufficient_information_count: 0,
    open_count: 0,
    accepted_count: 0,
    rejected_count: 0,
    deferred_count: 0,
    inconclusive_count: 0,
  }

  const detailAssessment = detail?.assessment ?? null
  const canAcceptSelected =
    detailAssessment !== null &&
    detailAssessment.is_conflict &&
    detailAssessment.conflict_category !== 'INSUFFICIENT_CORROBORATION' &&
    (detailAssessment.decision_state === 'DETECTED' ||
      detailAssessment.decision_state === 'REQUIRES_REVIEW')

  return (
    <div className="space-y-6">
      {/* Persistent Epistemic Caution Banner */}
      <div
        role="alert"
        className="bg-amber-950/35 border border-amber-700/70 rounded-xl px-4 py-3 text-xs text-amber-200 flex items-start gap-3"
      >
        <span className="px-2 py-0.5 rounded bg-amber-900/80 border border-amber-700 font-bold uppercase text-[10px] text-amber-200 shrink-0 mt-0.5">
          Forensic Caution
        </span>
        <p className="leading-relaxed">{EPISTEMIC_CAUTION_TEXT}</p>
      </div>

      {/* Overview Header + Trigger */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg space-y-4">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div>
            <h3 className="text-base font-bold text-slate-100">
              Case Conflict Overview &mdash; <span className="font-mono text-indigo-400">{caseNumber}</span>
            </h3>
            <p className="text-xs text-slate-400">
              Deterministic evaluation over verified case relationships. Existing human reviews are never overwritten.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={analyzing}
              onClick={handleRunAnalysis}
              className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold transition cursor-pointer disabled:opacity-50"
            >
              {analyzing ? 'Analyzing Relationships...' : 'Run / Refresh Conflict Analysis'}
            </button>
          </div>
        </div>

        {/* KPI Cards (Phase 3A) */}
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
          <div className="bg-slate-950 border border-rose-900/60 rounded-lg p-3">
            <span className="block text-[10px] uppercase font-semibold text-rose-400">
              Detected Conflicts
            </span>
            <strong className="text-2xl font-bold font-mono text-rose-300">{s.detected_count}</strong>
          </div>
          <div className="bg-slate-950 border border-amber-900/60 rounded-lg p-3">
            <span className="block text-[10px] uppercase font-semibold text-amber-400">
              Requires Review
            </span>
            <strong className="text-2xl font-bold font-mono text-amber-300">
              {s.requires_review_count}
            </strong>
          </div>
          <div className="bg-slate-950 border border-emerald-900/60 rounded-lg p-3">
            <span className="block text-[10px] uppercase font-semibold text-emerald-400">
              Accepted
            </span>
            <strong className="text-2xl font-bold font-mono text-emerald-300">
              {s.accepted_count}
            </strong>
          </div>
          <div className="bg-slate-950 border border-slate-800 rounded-lg p-3">
            <span className="block text-[10px] uppercase font-semibold text-slate-400">
              Rejected
            </span>
            <strong className="text-2xl font-bold font-mono text-slate-200">{s.rejected_count}</strong>
          </div>
          <div className="bg-slate-950 border border-purple-900/50 rounded-lg p-3">
            <span className="block text-[10px] uppercase font-semibold text-purple-400">
              Deferred / Inconcl.
            </span>
            <strong className="text-2xl font-bold font-mono text-purple-300">
              {s.deferred_count + s.inconclusive_count}
            </strong>
          </div>
          <div className="bg-slate-950 border border-sky-900/50 rounded-lg p-3">
            <span className="block text-[10px] uppercase font-semibold text-sky-400">
              Suppressed / Insuff.
            </span>
            <strong className="text-2xl font-bold font-mono text-sky-300">
              {s.suppressed_count + s.insufficient_information_count}
            </strong>
          </div>
        </div>
      </div>

      {notice && (
        <div className="bg-emerald-950/40 border border-emerald-800 rounded-lg px-4 py-2.5 text-xs text-emerald-300">
          {notice}
        </div>
      )}
      {error && (
        <div className="bg-rose-950/40 border border-rose-800 rounded-lg px-4 py-2.5 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* Conflict Explorer Filters (Phase 3B) */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 shadow-lg space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
          <div>
            <label className="block text-[10px] uppercase text-slate-400 mb-1">
              Conflict Category
            </label>
            <select
              aria-label="Filter by Conflict Category"
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
              className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-slate-200"
            >
              <option value="">All Categories</option>
              <option value="TEMPORAL_INCONSISTENCY">TEMPORAL_INCONSISTENCY</option>
              <option value="SEMANTIC_CONTRADICTION">SEMANTIC_CONTRADICTION</option>
              <option value="PROVENANCE_INCONSISTENCY">PROVENANCE_INCONSISTENCY</option>
              <option value="CROSS_MODAL_INCONSISTENCY">CROSS_MODAL_INCONSISTENCY</option>
              <option value="INSUFFICIENT_CORROBORATION">INSUFFICIENT_CORROBORATION</option>
            </select>
          </div>
          <div>
            <label className="block text-[10px] uppercase text-slate-400 mb-1">
              Decision State
            </label>
            <select
              aria-label="Filter by Decision State"
              value={decisionFilter}
              onChange={(e) => setDecisionFilter(e.target.value)}
              className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-slate-200"
            >
              <option value="">All States</option>
              <option value="DETECTED">DETECTED</option>
              <option value="REQUIRES_REVIEW">REQUIRES_REVIEW</option>
              <option value="SUPPRESSED">SUPPRESSED</option>
              <option value="INSUFFICIENT_INFORMATION">INSUFFICIENT_INFORMATION</option>
            </select>
          </div>
          <div>
            <label className="block text-[10px] uppercase text-slate-400 mb-1">Severity</label>
            <select
              aria-label="Filter by Severity"
              value={severityFilter}
              onChange={(e) => setSeverityFilter(e.target.value)}
              className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-slate-200"
            >
              <option value="">All Severities</option>
              <option value="CRITICAL">CRITICAL</option>
              <option value="HIGH">HIGH</option>
              <option value="MEDIUM">MEDIUM</option>
              <option value="LOW">LOW</option>
              <option value="INFO">INFO</option>
            </select>
          </div>
          <div>
            <label className="block text-[10px] uppercase text-slate-400 mb-1">
              Review Status
            </label>
            <select
              aria-label="Filter by Review Status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-slate-200"
            >
              <option value="">All Review Statuses</option>
              <option value="OPEN">OPEN</option>
              <option value="ACCEPTED">ACCEPTED</option>
              <option value="REJECTED">REJECTED</option>
              <option value="DEFERRED">DEFERRED</option>
              <option value="INCONCLUSIVE">INCONCLUSIVE</option>
              <option value="SUPPRESSED_INSUFFICIENT_CONTEXT">SUPPRESSED_INSUFFICIENT_CONTEXT</option>
            </select>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 text-xs pt-1 border-t border-slate-800/70">
          <div className="flex flex-wrap items-center gap-4 text-slate-300">
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={includeSuppressed}
                onChange={(e) => setIncludeSuppressed(e.target.checked)}
              />
              Show Suppressed &amp; Insufficient-Info Assessments
            </label>
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={includeHistorical}
                onChange={(e) => setIncludeHistorical(e.target.checked)}
              />
              Show Superseded Historical Versions
            </label>
          </div>
          <span className="font-mono text-slate-400">Showing {conflicts.length} of {total}</span>
        </div>
      </div>

      {/* Findings Table */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-lg">
        {loading ? (
          <div className="p-10 text-center text-xs text-slate-400">
            Loading conflict assessments...
          </div>
        ) : conflicts.length === 0 ? (
          <div className="p-10 text-center text-xs text-slate-400 space-y-2">
            <p className="text-slate-200 font-medium">
              No conflict assessments match the selected filters.
            </p>
            <p>
              Verify relationship candidates first, then click{' '}
              <strong className="text-indigo-400">Run / Refresh Conflict Analysis</strong>.
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/80 text-slate-400 uppercase text-[10px]">
                <tr>
                  <th className="px-4 py-3">Assessment</th>
                  <th className="px-4 py-3">Decision State &amp; Severity</th>
                  <th className="px-4 py-3">Evidence &amp; Claims</th>
                  <th className="px-4 py-3">Explanation &amp; Rule</th>
                  <th className="px-4 py-3">Review Status</th>
                  <th className="px-4 py-3 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {conflicts.map((c) => {
                  const decBadge = getDecisionBadge(c.decision_state)
                  const ruleName = String(c.reasoning_trace?.rule || c.detection_method)
                  return (
                    <tr
                      key={c.id}
                      className={`hover:bg-slate-800/35 ${
                        c.decision_state === 'SUPPRESSED' ||
                        c.decision_state === 'INSUFFICIENT_INFORMATION'
                          ? 'opacity-85'
                          : ''
                      }`}
                    >
                      <td className="px-4 py-3 align-top">
                        <div className="font-mono text-indigo-400 font-semibold">
                          Conflict #{c.id} {!c.is_current && '(Historical)'}
                        </div>
                        <div className="font-semibold text-slate-200 mt-0.5">{c.conflict_category}</div>
                        <div className="text-[10px] font-mono text-slate-500 mt-0.5">
                          {c.relationship_id ? `Rel #${c.relationship_id}` : 'Case-level check'}
                        </div>
                      </td>
                      <td className="px-4 py-3 align-top space-y-1.5">
                        <div>
                          <span
                            className={`inline-block px-2 py-0.5 rounded border text-[10px] font-bold uppercase ${decBadge.className}`}
                          >
                            {decBadge.label}
                          </span>
                        </div>
                        <div>
                          <span
                            className={`inline-block px-2 py-0.5 rounded border text-[10px] font-bold uppercase ${getSeverityBadge(
                              c.severity
                            )}`}
                          >
                            Severity: {c.severity}
                          </span>
                        </div>
                      </td>
                      <td className="px-4 py-3 align-top font-mono text-[11px] text-slate-300 space-y-1">
                        <div>Ev: {c.involved_evidence_ids.map((id) => `#${id}`).join(', ') || '—'}</div>
                        <div>Cl: {c.involved_claim_ids.map((id) => `#${id}`).join(', ') || '—'}</div>
                      </td>
                      <td className="px-4 py-3 align-top max-w-md space-y-1">
                        <p className="text-slate-200 leading-snug">{c.uncertainty_and_limitations}</p>
                        {c.suppression_reasons.length > 0 && (
                          <p className="text-[11px] text-sky-300 font-mono">
                            Suppressed: {c.suppression_reasons.join(', ')}
                          </p>
                        )}
                        <p className="text-[10px] font-mono text-slate-500">
                          Rule: {ruleName} &bull; {c.model_or_rule_version}
                        </p>
                      </td>
                      <td className="px-4 py-3 align-top space-y-1">
                        <span
                          className={`inline-block px-2 py-0.5 rounded border text-[10px] font-bold uppercase ${getReviewStatusBadge(
                            c.assessment_status
                          )}`}
                        >
                          {c.assessment_status}
                        </span>
                        {c.reviewer_notes && (
                          <p className="text-[11px] text-slate-400 max-w-[180px] truncate">
                            {c.reviewer_notes}
                          </p>
                        )}
                        <div className="text-[10px] text-slate-500 font-mono">
                          History: {c.review_history.length} entry(s)
                        </div>
                      </td>
                      <td className="px-4 py-3 align-top text-right">
                        <button
                          type="button"
                          onClick={() => void handleOpenDetail(c)}
                          className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-indigo-600 text-slate-200 hover:text-white border border-slate-700 text-xs font-semibold transition cursor-pointer"
                        >
                          Inspect &amp; Review
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Conflict Detail & Audited Review Modal (Phase 3C) */}
      {(detail !== null || detailLoading) && (
        <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-5xl max-h-[90vh] flex flex-col shadow-2xl">
            <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800">
              <div>
                <h2 className="text-lg font-bold text-slate-100">
                  {detailAssessment
                    ? `Conflict Assessment #${detailAssessment.id} — ${detailAssessment.conflict_category}`
                    : 'Loading Conflict Detail...'}
                </h2>
                <p className="text-xs text-slate-400">{EPISTEMIC_CAUTION_TEXT}</p>
              </div>
              <button
                type="button"
                onClick={() => setDetail(null)}
                className="text-slate-400 hover:text-slate-100 text-lg px-2 py-1 rounded cursor-pointer"
              >
                ✕
              </button>
            </div>

            {detailLoading || !detail || !detailAssessment ? (
              <div className="p-12 text-center text-xs text-slate-400">
                Loading claims, provenance, temporal observations, and review ledger...
              </div>
            ) : (
              <div className="p-6 overflow-y-auto space-y-6 text-xs">
                {/* 1. Finding */}
                <section className="bg-slate-950 border border-slate-800 rounded-xl p-4 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-bold text-indigo-300 uppercase tracking-wide">
                      1. Finding &amp; Detection Rule
                    </h3>
                    <div className="flex items-center gap-2">
                      <span
                        className={`px-2 py-0.5 rounded border text-[10px] font-bold uppercase ${
                          getDecisionBadge(detailAssessment.decision_state).className
                        }`}
                      >
                        {getDecisionBadge(detailAssessment.decision_state).label}
                      </span>
                      <span
                        className={`px-2 py-0.5 rounded border text-[10px] font-bold uppercase ${getSeverityBadge(
                          detailAssessment.severity
                        )}`}
                      >
                        Severity: {detailAssessment.severity}
                      </span>
                    </div>
                  </div>
                  <p className="text-slate-200 leading-relaxed">
                    {detailAssessment.uncertainty_and_limitations}
                  </p>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 pt-1 font-mono text-[11px] text-slate-400">
                    <div>Method: {detailAssessment.detection_method}</div>
                    <div>Version: {detailAssessment.model_or_rule_version}</div>
                    <div>
                      Rule: {String(detailAssessment.reasoning_trace?.rule || 'deterministic_rule')}
                    </div>
                  </div>
                </section>

                {/* 2. Evidence Comparison */}
                <section className="bg-slate-950 border border-slate-800 rounded-xl p-4 space-y-3">
                  <h3 className="text-sm font-bold text-indigo-300 uppercase tracking-wide">
                    2. Evidence &amp; Claim Comparison
                  </h3>
                  {detail.involved_claims.length > 0 && (
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      {detail.involved_claims.map((cl) => (
                        <div
                          key={String(cl.id)}
                          className="bg-slate-900 border border-slate-800 rounded-lg p-3 space-y-1"
                        >
                          <div className="flex items-center justify-between font-mono text-[11px]">
                            <span className="text-indigo-400 font-semibold">
                              Claim #{String(cl.id)} ({String(cl.modality)})
                            </span>
                            <span className="text-slate-400">{String(cl.verification_status)}</span>
                          </div>
                          <p className="text-slate-100 font-medium">{String(cl.claim_text)}</p>
                          <div className="text-[11px] font-mono text-slate-400">
                            Slot: {String(cl.subject || '—')} / {String(cl.predicate || '—')} /{' '}
                            {String(cl.object_value || '—')} [{String(cl.polarity)}]
                          </div>
                          <div className="text-[10px] font-mono text-slate-500">
                            Evidence #{String(cl.evidence_id)} ({String(cl.original_filename || '')}) &bull;{' '}
                            Origin: {String(cl.claim_origin)} &bull; ExtConf:{' '}
                            {cl.extraction_confidence !== null && cl.extraction_confidence !== undefined
                              ? Number(cl.extraction_confidence).toFixed(2)
                              : 'N/A'}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <div className="bg-slate-900/70 border border-slate-800 rounded-lg p-3">
                      <span className="text-[10px] uppercase font-bold text-slate-400 block mb-1">
                        Observed Values
                      </span>
                      <pre className="text-[11px] font-mono text-slate-300 whitespace-pre-wrap break-all">
                        {JSON.stringify(detailAssessment.observed_values, null, 2)}
                      </pre>
                    </div>
                    <div className="bg-slate-900/70 border border-slate-800 rounded-lg p-3">
                      <span className="text-[10px] uppercase font-bold text-slate-400 block mb-1">
                        Expected Compatibility Conditions
                      </span>
                      <pre className="text-[11px] font-mono text-slate-300 whitespace-pre-wrap break-all">
                        {JSON.stringify(detailAssessment.expected_conditions, null, 2)}
                      </pre>
                    </div>
                  </div>
                </section>

                {/* 3. Context: Provenance, Timestamps & Suppression Details */}
                <section className="bg-slate-950 border border-slate-800 rounded-xl p-4 space-y-3">
                  <h3 className="text-sm font-bold text-indigo-300 uppercase tracking-wide">
                    3. Provenance, Timestamps &amp; Suppression Context
                  </h3>
                  {detail.involved_evidence.length > 0 && (
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      {detail.involved_evidence.map((ev) => (
                        <div
                          key={ev.id}
                          className="bg-slate-900 border border-slate-800 rounded-lg p-3 space-y-1 font-mono text-[11px]"
                        >
                          <div className="text-slate-100 font-semibold">
                            Evidence #{ev.id}: {ev.original_filename} ({ev.file_type})
                          </div>
                          <div className="text-slate-400">
                            Device: {ev.source_device || 'Unknown'} &bull; Integrity:{' '}
                            <span className="text-emerald-300">
                              {ev.provenance?.integrity_status || 'unregistered'}
                            </span>
                          </div>
                          <div className="text-slate-500 break-all text-[10px]">
                            SHA-256: {ev.sha256_hash}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}

                  {detail.temporal_observations.length > 0 && (
                    <div className="bg-slate-900 border border-slate-800 rounded-lg p-3">
                      <span className="text-[10px] uppercase font-bold text-slate-400 block mb-1.5">
                        Relevant Temporal Observations
                      </span>
                      <div className="space-y-1 font-mono text-[11px] text-slate-300">
                        {detail.temporal_observations.map((obs) => (
                          <div key={String(obs.id)}>
                            Obs #{String(obs.id)} (Ev #{String(obs.evidence_id)}): raw=
                            {String(obs.timestamp_raw)} | type={String(obs.timestamp_type)} | tz=
                            {String(obs.timezone_status)} | align={String(obs.alignment_status)} |
                            aligned={String(obs.aligned_timestamp_utc || 'N/A')} (±
                            {String(obs.uncertainty_seconds ?? 'N/A')}s)
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {detailAssessment.suppression_reasons.length > 0 && (
                    <div className="bg-sky-950/30 border border-sky-800/60 rounded-lg p-3 text-sky-200">
                      <strong className="uppercase text-[10px] block mb-1">
                        Suppression Reasons (Not a Confirmed Conflict)
                      </strong>
                      {detailAssessment.suppression_reasons.join(', ')}
                    </div>
                  )}
                </section>

                {/* 4. Audited Analyst Review & Chronological History */}
                <section className="bg-slate-950 border border-slate-800 rounded-xl p-4 space-y-4">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-bold text-indigo-300 uppercase tracking-wide">
                      4. Audited Analyst Review &amp; History
                    </h3>
                    <span
                      className={`px-2.5 py-0.5 rounded border text-[10px] font-bold uppercase ${getReviewStatusBadge(
                        detailAssessment.assessment_status
                      )}`}
                    >
                      Current Status: {detailAssessment.assessment_status}
                    </span>
                  </div>

                  {detailAssessment.is_current ? (
                    <form onSubmit={handleSubmitReview} className="space-y-3 bg-slate-900 p-4 rounded-lg border border-slate-800">
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                        <div>
                          <label className="block text-[10px] uppercase text-slate-400 mb-1">
                            Review Decision
                          </label>
                          <select
                            aria-label="Analyst Review Decision"
                            value={reviewDecision}
                            onChange={(e) =>
                              setReviewDecision(e.target.value as ConflictReviewDecisionType)
                            }
                            className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-slate-200"
                          >
                            <option value="ACCEPTED" disabled={!canAcceptSelected}>
                              ACCEPTED {canAcceptSelected ? '' : '(Disabled for Suppressed/Insufficient)'}
                            </option>
                            <option value="REJECTED">REJECTED (Dismiss as non-conflict / artifact)</option>
                            <option value="DEFERRED">DEFERRED (Requires further evidence)</option>
                            <option value="INCONCLUSIVE">INCONCLUSIVE (Ambiguous forensic context)</option>
                          </select>
                        </div>
                        <div>
                          <label className="block text-[10px] uppercase text-slate-400 mb-1">
                            Reviewer Attribution (Local Demo, Unauthenticated)
                          </label>
                          <input
                            type="text"
                            required
                            value={reviewerAttr}
                            onChange={(e) => setReviewerAttr(e.target.value)}
                            className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-slate-200"
                            placeholder="Investigator name or badge ID"
                          />
                        </div>
                      </div>
                      <div>
                        <label className="block text-[10px] uppercase text-slate-400 mb-1">
                          Reviewer Notes &amp; Rationale (Required)
                        </label>
                        <textarea
                          required
                          rows={2}
                          value={reviewerNotes}
                          onChange={(e) => setReviewerNotes(e.target.value)}
                          className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-slate-200"
                          placeholder="Document investigative rationale, corroborating context, or why this assessment was accepted/rejected/deferred..."
                        />
                      </div>

                      {reviewError && (
                        <div className="text-xs text-rose-300 bg-rose-950/40 border border-rose-800 rounded px-3 py-2">
                          {reviewError}
                        </div>
                      )}
                      {reviewSuccess && (
                        <div className="text-xs text-emerald-300 bg-emerald-950/40 border border-emerald-800 rounded px-3 py-2">
                          {reviewSuccess}
                        </div>
                      )}

                      <div className="flex justify-end">
                        <button
                          type="submit"
                          disabled={reviewSubmitting}
                          className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold transition cursor-pointer disabled:opacity-50"
                        >
                          {reviewSubmitting ? 'Recording Decision...' : 'Submit Audited Review'}
                        </button>
                      </div>
                    </form>
                  ) : (
                    <div className="text-xs text-amber-300 bg-amber-950/30 border border-amber-800 rounded p-3">
                      This record is a superseded historical assessment and is read-only.
                    </div>
                  )}

                  <div>
                    <h4 className="text-xs font-semibold text-slate-300 mb-2">
                      Immutable Review History ({detailAssessment.review_history.length})
                    </h4>
                    {detailAssessment.review_history.length === 0 ? (
                      <p className="text-slate-500 text-[11px]">
                        No analyst review transitions recorded yet.
                      </p>
                    ) : (
                      <div className="space-y-2">
                        {detailAssessment.review_history.map((entry, idx) => (
                          <div
                            key={entry.review_id || idx}
                            className="bg-slate-900 border border-slate-800 rounded-lg p-3 space-y-1 font-mono text-[11px]"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2 text-indigo-300 font-semibold">
                              <span>
                                {entry.previous_assessment_status} &rarr;{' '}
                                {entry.new_assessment_status}
                              </span>
                              <span className="text-slate-500">{entry.reviewed_at}</span>
                            </div>
                            <div className="text-slate-300 font-sans">
                              {entry.reviewer_notes}
                            </div>
                            <div className="text-[10px] text-slate-500">
                              Reviewer: {entry.reviewer_attribution}
                              {entry.attribution_authenticated === false
                                ? ' (local unauthenticated attribution)'
                                : ''}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </section>
              </div>
            )}

            <div className="px-6 py-3.5 border-t border-slate-800 flex justify-end">
              <button
                type="button"
                onClick={() => setDetail(null)}
                className="px-4 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold cursor-pointer"
              >
                Close Conflict Detail
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
