import React, { useCallback, useEffect, useState } from 'react'
import {
  analyzeCaseConflicts,
  extractCaseClaims,
  fetchCaseClaims,
  fetchRelationshipCandidates,
  fetchRelationshipVerifications,
  generateRelationshipCandidates,
  verifyCaseClaim,
  verifyCaseRelationships,
} from '../services/api'
import type {
  EvidenceClaimItem,
  RelationshipCandidateItem,
  RelationshipVerificationItem,
} from '../types'

interface ClaimsAndRelationshipsPanelProps {
  caseId: number
  onWorkflowChanged: () => void
  onOpenConflicts: () => void
}

function formatFloat(val?: number | null): string {
  if (val === null || val === undefined) return 'N/A'
  return val.toFixed(2)
}

export const ClaimsAndRelationshipsPanel: React.FC<ClaimsAndRelationshipsPanelProps> = ({
  caseId,
  onWorkflowChanged,
  onOpenConflicts,
}) => {
  const [claims, setClaims] = useState<EvidenceClaimItem[]>([])
  const [candidates, setCandidates] = useState<RelationshipCandidateItem[]>([])
  const [verifications, setVerifications] = useState<RelationshipVerificationItem[]>([])
  const [loading, setLoading] = useState(true)
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const loadData = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [cRes, candRes, verRes] = await Promise.all([
        fetchCaseClaims(caseId, 100),
        fetchRelationshipCandidates(caseId, 100),
        fetchRelationshipVerifications(caseId, 100),
      ])
      setClaims(cRes.items)
      setCandidates(candRes.items)
      setVerifications(verRes.items)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to load claims and relationships')
    } finally {
      setLoading(false)
    }
  }, [caseId])

  useEffect(() => {
    let cancelled = false
    Promise.all([
      fetchCaseClaims(caseId, 100),
      fetchRelationshipCandidates(caseId, 100),
      fetchRelationshipVerifications(caseId, 100),
    ])
      .then(([cRes, candRes, verRes]) => {
        if (!cancelled) {
          setClaims(cRes.items)
          setCandidates(candRes.items)
          setVerifications(verRes.items)
          setError(null)
          setLoading(false)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Failed to load claims and relationships')
          setLoading(false)
        }
      })
    return () => {
      cancelled = true
    }
  }, [caseId])

  const handleExtractClaims = async () => {
    setBusyAction('claims')
    setError(null)
    setNotice(null)
    try {
      const res = await extractCaseClaims(caseId)
      setNotice(
        `Extracted ${res.newly_extracted_claims} new claims (${res.preserved_existing_machine_claims} machine / ${res.preserved_manual_claims} manual preserved).`
      )
      await loadData()
      onWorkflowChanged()
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Claim extraction failed')
    } finally {
      setBusyAction(null)
    }
  }

  const handleGenerateCandidates = async () => {
    setBusyAction('candidates')
    setError(null)
    setNotice(null)
    try {
      const res = await generateRelationshipCandidates(caseId)
      setNotice(
        `Screened ${res.evaluated_claims_count} claims -> ${res.total_selected_candidates} candidate pairs selected (${res.newly_created_candidates} new).`
      )
      await loadData()
      onWorkflowChanged()
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Candidate generation failed')
    } finally {
      setBusyAction(null)
    }
  }

  const handleVerifyCandidates = async () => {
    setBusyAction('verify')
    setError(null)
    setNotice(null)
    try {
      const res = await verifyCaseRelationships(caseId)
      setNotice(
        `Verified ${res.evaluated_candidates_count} candidates: ${res.verified_count} VERIFIED, ${res.requires_review_count} REQUIRES_REVIEW, ${res.rejected_count} REJECTED, ${res.insufficient_information_count} INSUFFICIENT.`
      )
      await loadData()
      onWorkflowChanged()
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Relationship verification failed')
    } finally {
      setBusyAction(null)
    }
  }

  const handleAnalyzeConflicts = async () => {
    setBusyAction('conflicts')
    setError(null)
    setNotice(null)
    try {
      const res = await analyzeCaseConflicts(caseId)
      setNotice(
        `Analyzed ${res.evaluated_relationships_count} eligible relationships: ${res.detected_count} DETECTED, ${res.requires_review_count} REQUIRES_REVIEW, ${res.suppressed_count} SUPPRESSED, ${res.insufficient_information_count} INSUFFICIENT_INFORMATION.`
      )
      onWorkflowChanged()
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Conflict analysis failed')
    } finally {
      setBusyAction(null)
    }
  }

  const handleQuickVerifyClaim = async (claim: EvidenceClaimItem) => {
    setBusyAction(`verify-claim-${claim.id}`)
    setError(null)
    try {
      await verifyCaseClaim(caseId, claim.id, {
        verification_status: 'VERIFIED_BY_ANALYST',
        reviewer_attribution: 'Case Investigator (Demo)',
        verification_notes: 'Verified via Claims & Relationships panel.',
      })
      setNotice(`Claim #${claim.id} marked VERIFIED_BY_ANALYST.`)
      await loadData()
      onWorkflowChanged()
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to update claim verification')
    } finally {
      setBusyAction(null)
    }
  }

  return (
    <div className="space-y-6">
      {/* Pipeline Action Header */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <h3 className="text-base font-bold text-slate-100">
            Evidence Claims, Candidate Screening & Relationship Verification
          </h3>
          <p className="text-xs text-slate-400 mt-0.5">
            Stage 7–10: Claims never mutate evidence; similarity candidates never equate to verified links.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={handleExtractClaims}
            className="px-3 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold transition cursor-pointer disabled:opacity-50"
          >
            {busyAction === 'claims' ? 'Extracting...' : '1. Extract Claims'}
          </button>
          <button
            type="button"
            disabled={busyAction !== null || claims.length < 2}
            onClick={handleGenerateCandidates}
            className="px-3 py-2 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-xs font-semibold transition cursor-pointer disabled:opacity-50"
          >
            {busyAction === 'candidates' ? 'Screening...' : '2. Screen Candidates'}
          </button>
          <button
            type="button"
            disabled={busyAction !== null || candidates.length === 0}
            onClick={handleVerifyCandidates}
            className="px-3 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold transition cursor-pointer disabled:opacity-50"
          >
            {busyAction === 'verify' ? 'Verifying...' : '3. Verify Relationships'}
          </button>
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={handleAnalyzeConflicts}
            className="px-3 py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-white text-xs font-semibold transition cursor-pointer disabled:opacity-50"
          >
            {busyAction === 'conflicts' ? 'Analyzing...' : '4. Run Conflict Analysis'}
          </button>
          <button
            type="button"
            onClick={onOpenConflicts}
            className="px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-xs font-semibold transition cursor-pointer"
          >
            View Conflict Dashboard →
          </button>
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

      {loading ? (
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-10 text-center text-xs text-slate-400">
          Loading claims, candidates, and verified relationships...
        </div>
      ) : (
        <div className="space-y-6">
          {/* Claims Table */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-lg">
            <div className="px-5 py-3.5 border-b border-slate-800 flex items-center justify-between">
              <h4 className="text-sm font-semibold text-slate-100">
                Active Case Claims ({claims.length})
              </h4>
              <span className="text-[11px] text-slate-400">
                Extraction confidence &bull; Analyst verification separated
              </span>
            </div>
            {claims.length === 0 ? (
              <div className="p-8 text-center text-xs text-slate-400">
                No claims extracted yet. Extract features first, then click <strong className="text-slate-200">1. Extract Claims</strong>.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-950/70 text-slate-400 uppercase text-[10px]">
                    <tr>
                      <th className="px-4 py-2.5">Claim</th>
                      <th className="px-4 py-2.5">Evidence</th>
                      <th className="px-4 py-2.5">Structured Assertion</th>
                      <th className="px-4 py-2.5">Confidence</th>
                      <th className="px-4 py-2.5">Verification</th>
                      <th className="px-4 py-2.5 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {claims.map((cl) => (
                      <tr key={cl.id} className="hover:bg-slate-800/30">
                        <td className="px-4 py-3">
                          <div className="font-mono text-[11px] text-indigo-400">
                            Claim #{cl.id} &bull; {cl.modality}
                          </div>
                          <div className="text-slate-200 max-w-md">{cl.claim_text}</div>
                        </td>
                        <td className="px-4 py-3 text-slate-300 font-mono text-[11px]">
                          #{cl.evidence_id} {cl.original_filename ? `(${cl.original_filename})` : ''}
                        </td>
                        <td className="px-4 py-3 font-mono text-[11px] text-slate-300">
                          {cl.subject || '—'} / {cl.predicate || '—'} / {cl.object_value || '—'}{' '}
                          <span className="text-slate-500">[{cl.polarity}]</span>
                        </td>
                        <td className="px-4 py-3 font-mono text-[11px] text-slate-300">
                          Ext: {formatFloat(cl.extraction_confidence)}
                          <br />
                          Analyst: {formatFloat(cl.analyst_assessed_reliability)}
                        </td>
                        <td className="px-4 py-3">
                          <span
                            className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase border ${
                              cl.verification_status === 'VERIFIED_BY_ANALYST'
                                ? 'bg-emerald-950/60 border-emerald-800 text-emerald-300'
                                : cl.verification_status === 'DISPUTED'
                                ? 'bg-amber-950/60 border-amber-800 text-amber-300'
                                : 'bg-slate-800 border-slate-700 text-slate-300'
                            }`}
                          >
                            {cl.verification_status}
                          </span>
                        </td>
                        <td className="px-4 py-3 text-right">
                          {cl.verification_status === 'UNVERIFIED' && (
                            <button
                              type="button"
                              disabled={busyAction !== null}
                              onClick={() => handleQuickVerifyClaim(cl)}
                              className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-emerald-300 border border-slate-700 rounded text-[11px] font-medium cursor-pointer disabled:opacity-50"
                            >
                              Verify Claim
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* Candidates & Verifications Split */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-lg">
              <div className="px-5 py-3.5 border-b border-slate-800 flex items-center justify-between">
                <h4 className="text-sm font-semibold text-slate-100">
                  Relationship Candidates ({candidates.length})
                </h4>
                <span className="text-[11px] text-slate-400">Screening signals only</span>
              </div>
              {candidates.length === 0 ? (
                <div className="p-6 text-center text-xs text-slate-400">
                  No candidate pairs screened yet. Click <strong className="text-slate-200">2. Screen Candidates</strong>.
                </div>
              ) : (
                <div className="divide-y divide-slate-800/70 max-h-96 overflow-y-auto">
                  {candidates.map((cand) => (
                    <div key={cand.id} className="p-4 text-xs space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-sky-400 font-semibold">
                          Cand #{cand.id}: Claims #{cand.source_claim_id} ↔ #{cand.target_claim_id}
                        </span>
                        <span className="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-[10px] font-bold text-slate-300">
                          {cand.candidate_category}
                        </span>
                      </div>
                      <p className="text-slate-300">{cand.selection_explanation}</p>
                      <div className="flex flex-wrap gap-1.5 text-[10px] font-mono text-slate-400">
                        <span>Status: {cand.candidate_status}</span>
                        <span>&bull; Signals: {cand.retrieval_signals.join(', ') || 'none'}</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden shadow-lg">
              <div className="px-5 py-3.5 border-b border-slate-800 flex items-center justify-between">
                <h4 className="text-sm font-semibold text-slate-100">
                  Relationship Verifications ({verifications.length})
                </h4>
                <span className="text-[11px] text-slate-400">Deterministic corroboration checks</span>
              </div>
              {verifications.length === 0 ? (
                <div className="p-6 text-center text-xs text-slate-400">
                  No candidate verifications recorded yet. Click <strong className="text-slate-200">3. Verify Relationships</strong>.
                </div>
              ) : (
                <div className="divide-y divide-slate-800/70 max-h-96 overflow-y-auto">
                  {verifications.map((ver) => (
                    <div key={ver.id} className="p-4 text-xs space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-slate-200 font-semibold">
                          {ver.relationship_id ? `Rel #${ver.relationship_id}` : `Ver #${ver.id}`} &bull;{' '}
                          {ver.relationship_type || ver.proposed_relationship_type || 'UNESTABLISHED'}
                        </span>
                        <span
                          className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase border ${
                            ver.decision_status === 'VERIFIED'
                              ? 'bg-emerald-950/70 border-emerald-700 text-emerald-300'
                              : ver.decision_status === 'REQUIRES_REVIEW'
                              ? 'bg-amber-950/70 border-amber-700 text-amber-300'
                              : ver.decision_status === 'REJECTED'
                              ? 'bg-rose-950/70 border-rose-700 text-rose-300'
                              : 'bg-slate-800 border-slate-700 text-slate-300'
                          }`}
                        >
                          {ver.decision_status}
                        </span>
                      </div>
                      <p className="text-slate-300">{ver.decision_rationale}</p>
                      <p className="text-[11px] text-slate-500">{ver.uncertainty_and_limitations}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
