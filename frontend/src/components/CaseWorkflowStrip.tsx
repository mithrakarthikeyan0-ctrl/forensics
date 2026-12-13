import React from 'react'
import type { CaseWorkflowSummary } from '../types'

export type CaseSectionTab = 'evidence' | 'temporal' | 'claims' | 'conflicts'

interface CaseWorkflowStripProps {
  summary: CaseWorkflowSummary | null
  activeSection: CaseSectionTab
  onNavigateSection: (section: CaseSectionTab) => void
  onRunNextAction?: () => void
  actionBusy?: boolean
}

interface StageItem {
  step: number
  label: string
  tab: CaseSectionTab
  done: boolean
  detail: string
}

export const CaseWorkflowStrip: React.FC<CaseWorkflowStripProps> = ({
  summary,
  activeSection,
  onNavigateSection,
  onRunNextAction,
  actionBusy = false,
}) => {
  if (!summary) return null

  const totalEmb = summary.text_embeddings_count + summary.image_embeddings_count
  const stages: StageItem[] = [
    { step: 1, label: 'Case Active', tab: 'evidence', done: true, detail: `ID #${summary.case_id}` },
    {
      step: 2,
      label: 'Evidence Uploaded',
      tab: 'evidence',
      done: summary.evidence_count > 0,
      detail: `${summary.evidence_count} files`,
    },
    {
      step: 3,
      label: 'Integrity & Provenance',
      tab: 'evidence',
      done: summary.evidence_count > 0 && summary.verified_provenance_count > 0,
      detail: `${summary.verified_provenance_count}/${summary.evidence_count} verified`,
    },
    {
      step: 4,
      label: 'Features Extracted',
      tab: 'evidence',
      done: summary.extracted_features_count > 0,
      detail: `${summary.extracted_features_count}/${summary.evidence_count}`,
    },
    {
      step: 5,
      label: 'Embeddings Indexed',
      tab: 'evidence',
      done: totalEmb > 0,
      detail: `${summary.text_embeddings_count} txt / ${summary.image_embeddings_count} img`,
    },
    {
      step: 6,
      label: 'Temporal Timeline',
      tab: 'temporal',
      done: summary.temporal_observations_count > 0,
      detail: `${summary.aligned_temporal_count}/${summary.temporal_observations_count} aligned`,
    },
    {
      step: 7,
      label: 'Claims Extracted',
      tab: 'claims',
      done: summary.claims_count > 0,
      detail: `${summary.claims_count} active`,
    },
    {
      step: 8,
      label: 'Candidates Screened',
      tab: 'claims',
      done: summary.candidates_count > 0,
      detail: `${summary.candidates_count} pairs`,
    },
    {
      step: 9,
      label: 'Relationships Verified',
      tab: 'claims',
      done: summary.verified_relationships_count > 0,
      detail: `${summary.verified_relationships_count} related`,
    },
    {
      step: 10,
      label: 'Conflict Analysis',
      tab: 'conflicts',
      done: summary.conflicts_total_count > 0,
      detail: `${summary.conflicts_detected_count + summary.conflicts_requires_review_count} flagged`,
    },
    {
      step: 11,
      label: 'Analyst Review',
      tab: 'conflicts',
      done: summary.conflicts_reviewed_count > 0,
      detail: `${summary.conflicts_reviewed_count}/${summary.conflicts_total_count} reviewed`,
    },
    {
      step: 12,
      label: 'Audit History',
      tab: 'conflicts',
      done: summary.conflicts_reviewed_count > 0,
      detail: summary.conflicts_reviewed_count > 0 ? 'Recorded' : 'Pending review',
    },
  ]

  let nextTitle = 'Review & Export Audit History'
  let nextDesc = 'Inspect conflict explanations, provenance context, and analyst decision history.'
  let nextTab: CaseSectionTab = 'conflicts'
  let nextButtonLabel = 'Open Conflict Dashboard'

  if (summary.evidence_count === 0) {
    nextTitle = 'Next Step: Upload Case Evidence'
    nextDesc = 'Ingest documents, logs, images, audio, or video into the cryptographic vault.'
    nextTab = 'evidence'
    nextButtonLabel = 'Go to Uploader'
  } else if (summary.extracted_features_count < summary.evidence_count) {
    nextTitle = 'Next Step: Extract Multimodal Features'
    nextDesc = 'Run feature extraction on uploaded assets before indexing embeddings and claims.'
    nextTab = 'evidence'
    nextButtonLabel = 'Go to Evidence Vault'
  } else if (summary.temporal_observations_count === 0) {
    nextTitle = 'Next Step: Extract & Align Temporal Observations'
    nextDesc = 'Extract EXIF, document, and log timestamps into the unified UTC timeline.'
    nextTab = 'temporal'
    nextButtonLabel = 'Open Temporal Timeline'
  } else if (summary.claims_count === 0) {
    nextTitle = 'Next Step: Generate Structured Claims'
    nextDesc = 'Extract provenance-preserving forensic claims across ingested evidence items.'
    nextTab = 'claims'
    nextButtonLabel = 'Go to Claims & Relationships'
  } else if (summary.candidates_count === 0) {
    nextTitle = 'Next Step: Screen Relationship Candidates'
    nextDesc = 'Generate case-isolated claim pair candidates across text, visual, entity, and temporal signals.'
    nextTab = 'claims'
    nextButtonLabel = 'Go to Claims & Relationships'
  } else if (summary.verified_relationships_count === 0) {
    nextTitle = 'Next Step: Verify Relationship Candidates'
    nextDesc = 'Run deterministic verification on screened candidates to confirm eligible links.'
    nextTab = 'claims'
    nextButtonLabel = 'Go to Claims & Relationships'
  } else if (summary.conflicts_total_count === 0) {
    nextTitle = 'Next Step: Analyze Verified Relationships for Conflicts'
    nextDesc = 'Run deterministic temporal, semantic, provenance, and cross-modal conflict checks.'
    nextTab = 'conflicts'
    nextButtonLabel = 'Go to Conflict Dashboard'
  } else if (
    summary.conflicts_detected_count + summary.conflicts_requires_review_count >
    summary.conflicts_reviewed_count
  ) {
    nextTitle = 'Next Step: Complete Audited Analyst Review'
    nextDesc = 'Inspect detected findings and record human assessment decisions (Accepted/Rejected/Deferred/Inconclusive).'
    nextTab = 'conflicts'
    nextButtonLabel = 'Review Findings'
  }

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 shadow-lg space-y-3">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
        <div>
          <span className="text-[10px] uppercase tracking-wider font-bold text-indigo-400">
            Investigation Workflow Readiness
          </span>
          <h3 className="text-sm font-semibold text-slate-100">{nextTitle}</h3>
          <p className="text-xs text-slate-400">{nextDesc}</p>
        </div>
        <button
          type="button"
          disabled={actionBusy}
          onClick={() => {
            if (activeSection === nextTab && onRunNextAction) {
              onRunNextAction()
            } else {
              onNavigateSection(nextTab)
            }
          }}
          className="px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold transition cursor-pointer disabled:opacity-50 whitespace-nowrap"
        >
          {nextButtonLabel}
        </button>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-2">
        {stages.map((st) => {
          const isCurrentTab = activeSection === st.tab
          return (
            <button
              key={st.step}
              type="button"
              onClick={() => onNavigateSection(st.tab)}
              className={`text-left px-2.5 py-2 rounded-lg border transition cursor-pointer ${
                st.done
                  ? 'bg-emerald-950/30 border-emerald-800/70 hover:border-emerald-700'
                  : isCurrentTab
                  ? 'bg-indigo-950/30 border-indigo-700'
                  : 'bg-slate-950/70 border-slate-800 hover:border-slate-700'
              }`}
            >
              <div className="flex items-center justify-between gap-1 text-[10px]">
                <span className="font-mono text-slate-400">Stage {st.step}</span>
                <span
                  className={`font-bold uppercase ${
                    st.done ? 'text-emerald-400' : 'text-slate-500'
                  }`}
                >
                  {st.done ? 'Ready' : 'Pending'}
                </span>
              </div>
              <div className="text-[11px] font-semibold text-slate-200 truncate mt-0.5">
                {st.label}
              </div>
              <div className="text-[10px] font-mono text-slate-400 truncate">{st.detail}</div>
            </button>
          )
        })}
      </div>
    </div>
  )
}
