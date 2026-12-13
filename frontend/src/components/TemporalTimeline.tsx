import React, { useCallback, useEffect, useState } from 'react'
import {
  alignCaseTemporalObservations,
  extractCaseTemporalObservations,
  fetchCaseClockAnalysis,
  fetchCaseTemporalTimeline,
} from '../services/api'
import type { ClockEstimate, TemporalObservation, TemporalTimelineResponse } from '../types'

interface TemporalTimelineProps {
  caseId: number
  caseNumber: string
}

const ALIGNMENT_STATUS_OPTIONS = [
  '',
  'ALIGNED',
  'NORMALIZED',
  'PARTIALLY_ALIGNED',
  'TIMEZONE_UNKNOWN',
  'INSUFFICIENT_ANCHORS',
  'INVALID_TIMESTAMP',
  'REVIEW_REQUIRED',
  'UNPROCESSED',
]

function getAlignmentBadgeClass(status: string): string {
  switch (status) {
    case 'ALIGNED':
      return 'bg-emerald-950/70 border-emerald-700 text-emerald-300'
    case 'NORMALIZED':
      return 'bg-indigo-950/70 border-indigo-700 text-indigo-300'
    case 'PARTIALLY_ALIGNED':
      return 'bg-amber-950/70 border-amber-700 text-amber-300'
    case 'TIMEZONE_UNKNOWN':
    case 'INSUFFICIENT_ANCHORS':
    case 'REVIEW_REQUIRED':
      return 'bg-orange-950/70 border-orange-700 text-orange-300'
    case 'INVALID_TIMESTAMP':
      return 'bg-rose-950/70 border-rose-700 text-rose-300'
    default:
      return 'bg-slate-800 border-slate-700 text-slate-300'
  }
}

function getTimezoneBadgeClass(tzStatus: string): string {
  switch (tzStatus) {
    case 'UTC':
    case 'KNOWN_OFFSET':
    case 'NAMED_ZONE':
      return 'bg-sky-950/60 border-sky-800 text-sky-300'
    case 'UNKNOWN':
    case 'AMBIGUOUS_LOCAL':
      return 'bg-amber-950/60 border-amber-800 text-amber-300'
    default:
      return 'bg-rose-950/60 border-rose-800 text-rose-300'
  }
}

function formatUtcTimestamp(iso?: string | null): string {
  if (!iso) return 'Unresolved'
  return iso.replace('+00:00', 'Z')
}

export const TemporalTimeline: React.FC<TemporalTimelineProps> = ({ caseId, caseNumber }) => {
  const [timelineData, setTimelineData] = useState<TemporalTimelineResponse | null>(null)
  const [clockModels, setClockModels] = useState<ClockEstimate[]>([])
  const [loading, setLoading] = useState(true)
  const [actionBusy, setActionBusy] = useState<'extract' | 'align' | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [expandedIds, setExpandedIds] = useState<Record<number, boolean>>({})

  // Filters
  const [fileTypeFilter, setFileTypeFilter] = useState('')
  const [sourceFieldFilter, setSourceFieldFilter] = useState('')
  const [alignmentFilter, setAlignmentFilter] = useState('')
  const [startUtc, setStartUtc] = useState('')
  const [endUtc, setEndUtc] = useState('')
  const [knownSourceFields, setKnownSourceFields] = useState<string[]>([])

  const loadTemporalData = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [tlRes, clockRes] = await Promise.all([
        fetchCaseTemporalTimeline(caseId, {
          fileType: fileTypeFilter || undefined,
          sourceField: sourceFieldFilter || undefined,
          alignmentStatus: alignmentFilter || undefined,
          startUtc: startUtc ? new Date(startUtc).toISOString() : undefined,
          endUtc: endUtc ? new Date(endUtc).toISOString() : undefined,
        }),
        fetchCaseClockAnalysis(caseId, false),
      ])
      setTimelineData(tlRes)
      setClockModels(clockRes)
      const observedFields = Array.from(new Set(tlRes.timeline.map((item) => item.source_field)))
      setKnownSourceFields((prev) => Array.from(new Set([...prev, ...observedFields])))
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to load temporal timeline')
    } finally {
      setLoading(false)
    }
  }, [caseId, fileTypeFilter, sourceFieldFilter, alignmentFilter, startUtc, endUtc])

  useEffect(() => {
    let cancelled = false
    Promise.all([
      fetchCaseTemporalTimeline(caseId, {
        fileType: fileTypeFilter || undefined,
        sourceField: sourceFieldFilter || undefined,
        alignmentStatus: alignmentFilter || undefined,
        startUtc: startUtc ? new Date(startUtc).toISOString() : undefined,
        endUtc: endUtc ? new Date(endUtc).toISOString() : undefined,
      }),
      fetchCaseClockAnalysis(caseId, false),
    ])
      .then(([tlRes, clockRes]) => {
        if (!cancelled) {
          setTimelineData(tlRes)
          setClockModels(clockRes)
          const observedFields = Array.from(new Set(tlRes.timeline.map((item) => item.source_field)))
          setKnownSourceFields((prev) => Array.from(new Set([...prev, ...observedFields])))
          setError(null)
          setLoading(false)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Failed to load temporal timeline')
          setLoading(false)
        }
      })
    return () => {
      cancelled = true
    }
  }, [caseId, fileTypeFilter, sourceFieldFilter, alignmentFilter, startUtc, endUtc])

  const handleExtract = async () => {
    setActionBusy('extract')
    setError(null)
    setNotice(null)
    try {
      const res = await extractCaseTemporalObservations(caseId)
      setNotice(
        `Extracted ${res.newly_extracted_observations} new timestamp(s) across ` +
          `${res.processed_evidence_count} asset(s) (${res.preserved_existing_observations} preserved).`
      )
      await loadTemporalData()
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Temporal extraction failed')
    } finally {
      setActionBusy(null)
    }
  }

  const handleAlign = async () => {
    setActionBusy('align')
    setError(null)
    setNotice(null)
    try {
      const res = await alignCaseTemporalObservations(caseId)
      setNotice(
        `Evaluated ${res.total_observations_evaluated} observation(s) with ` +
          `${res.active_clock_models} active clock model(s).`
      )
      await loadTemporalData()
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Temporal alignment failed')
    } finally {
      setActionBusy(null)
    }
  }

  const toggleExpand = (id: number) => {
    setExpandedIds((prev) => ({ ...prev, [id]: !prev[id] }))
  }

  const availableSourceFields = knownSourceFields

  const activeClocks = clockModels.filter((c) => c.is_active)

  return (
    <div className="space-y-5">
      {/* Control Banner */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <h3 className="text-base font-bold text-slate-100">
            Provenance-Aware Temporal Alignment Timeline
          </h3>
          <p className="text-xs text-slate-400 mt-0.5">
            Case {caseNumber} • Preserves original timestamps separately from UTC normalizations and
            clock-corrected estimates.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={handleExtract}
            disabled={actionBusy !== null}
            className="px-3.5 py-2 bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-slate-100 border border-slate-700 text-xs font-semibold rounded-lg transition cursor-pointer"
          >
            {actionBusy === 'extract' ? 'Extracting...' : 'Extract Timestamps'}
          </button>
          <button
            type="button"
            onClick={handleAlign}
            disabled={actionBusy !== null}
            className="px-3.5 py-2 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-semibold rounded-lg shadow-md shadow-indigo-500/20 transition cursor-pointer"
          >
            {actionBusy === 'align' ? 'Aligning...' : 'Align & Calibrate Clocks'}
          </button>
        </div>
      </div>

      {/* Notices & Forensic Disclaimer */}
      {notice && (
        <div className="p-3.5 bg-emerald-950/40 border border-emerald-800 rounded-lg text-emerald-300 text-xs">
          {notice}
        </div>
      )}
      {error && (
        <div className="p-3.5 bg-rose-950/40 border border-rose-800 rounded-lg text-rose-300 text-xs">
          {error}
        </div>
      )}
      {timelineData?.disclaimer && (
        <div
          role="note"
          className="p-3.5 bg-amber-950/35 border border-amber-700/50 rounded-lg text-amber-200 text-xs leading-relaxed"
        >
          {timelineData.disclaimer}
        </div>
      )}

      {/* Clock Offset & Drift Diagnostics */}
      {activeClocks.length > 0 && (
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-3">
          <h4 className="text-xs font-bold uppercase tracking-wider text-slate-300">
            Active Clock Offset & Drift Models ({activeClocks.length})
          </h4>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {activeClocks.map((clk) => (
              <div
                key={clk.id}
                className="bg-slate-950/80 border border-slate-800 rounded-lg p-3.5 text-xs space-y-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-slate-100 truncate">
                    {clk.device_identifier}
                  </span>
                  <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-indigo-950 text-indigo-300 border border-indigo-800">
                    {clk.model_type} • {clk.measurement_kind}
                  </span>
                </div>
                <div className="font-mono text-[11px] text-slate-300 grid grid-cols-2 gap-2">
                  <span>
                    Offset:{' '}
                    <strong className="text-amber-300">
                      {clk.offset_seconds !== null && clk.offset_seconds !== undefined
                        ? `${clk.offset_seconds >= 0 ? '+' : ''}${clk.offset_seconds.toFixed(2)}s`
                        : 'N/A'}
                    </strong>
                  </span>
                  <span>
                    Drift:{' '}
                    <strong className="text-purple-300">
                      {clk.drift_rate_sec_per_day !== null &&
                      clk.drift_rate_sec_per_day !== undefined
                        ? `${clk.drift_rate_sec_per_day >= 0 ? '+' : ''}${clk.drift_rate_sec_per_day.toFixed(2)} s/day`
                        : 'None (Offset-only)'}
                    </strong>
                  </span>
                  <span>
                    Anchors: <span className="text-slate-200">{clk.anchor_count}</span> (RMSE:{' '}
                    {clk.residual_error_seconds !== null && clk.residual_error_seconds !== undefined
                      ? `${clk.residual_error_seconds.toFixed(2)}s`
                      : 'N/A'}
                    )
                  </span>
                  <span>
                    Uncertainty:{' '}
                    <span className="text-slate-200">
                      {clk.uncertainty_seconds !== null && clk.uncertainty_seconds !== undefined
                        ? `±${clk.uncertainty_seconds.toFixed(2)}s`
                        : 'N/A'}
                    </span>
                  </span>
                </div>
                <p className="text-[11px] text-slate-400">Ref: {clk.reference_source}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Multi-Facet Filters */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 text-xs">
        <div>
          <label className="block text-[10px] uppercase font-semibold text-slate-400 mb-1">
            Evidence Type
          </label>
          <select
            value={fileTypeFilter}
            onChange={(e) => setFileTypeFilter(e.target.value)}
            className="w-full bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200"
          >
            <option value="">All Modalities</option>
            <option value="IMAGE">IMAGE</option>
            <option value="DOCUMENT">DOCUMENT</option>
            <option value="LOG">LOG</option>
          </select>
        </div>

        <div>
          <label className="block text-[10px] uppercase font-semibold text-slate-400 mb-1">
            Timestamp Source
          </label>
          <select
            value={sourceFieldFilter}
            onChange={(e) => setSourceFieldFilter(e.target.value)}
            className="w-full bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200"
          >
            <option value="">All Sources</option>
            {availableSourceFields.map((sf) => (
              <option key={sf} value={sf}>
                {sf}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-[10px] uppercase font-semibold text-slate-400 mb-1">
            Alignment Status
          </label>
          <select
            value={alignmentFilter}
            onChange={(e) => setAlignmentFilter(e.target.value)}
            className="w-full bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200"
          >
            {ALIGNMENT_STATUS_OPTIONS.map((opt) => (
              <option key={opt || 'ALL'} value={opt}>
                {opt || 'All Statuses'}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-[10px] uppercase font-semibold text-slate-400 mb-1">
            Start UTC
          </label>
          <input
            type="datetime-local"
            value={startUtc}
            onChange={(e) => setStartUtc(e.target.value)}
            className="w-full bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200"
          />
        </div>

        <div>
          <label className="block text-[10px] uppercase font-semibold text-slate-400 mb-1">
            End UTC
          </label>
          <input
            type="datetime-local"
            value={endUtc}
            onChange={(e) => setEndUtc(e.target.value)}
            className="w-full bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-slate-200"
          />
        </div>
      </div>

      {/* Chronological Timeline Items */}
      {loading ? (
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-10 text-center text-slate-400 text-xs">
          Loading temporal observations...
        </div>
      ) : !timelineData || timelineData.timeline.length === 0 ? (
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-10 text-center text-slate-400 space-y-2">
          <p className="text-sm font-semibold text-slate-200">No temporal observations found</p>
          <p className="text-xs text-slate-500">
            Click &ldquo;Extract Timestamps&rdquo; above to scan uploaded evidence assets in Case{' '}
            {caseNumber}.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          <div className="flex items-center justify-between text-xs text-slate-400 px-1">
            <span>
              Showing <strong className="text-slate-200">{timelineData.total_observations}</strong>{' '}
              observation(s) • Resolved:{' '}
              <strong className="text-emerald-400">{timelineData.aligned_or_normalized_count}</strong>{' '}
              • Unresolved:{' '}
              <strong className="text-amber-400">{timelineData.unresolved_count}</strong>
            </span>
          </div>

          {timelineData.timeline.map((obs: TemporalObservation) => {
            const isExpanded = Boolean(expandedIds[obs.id])
            const isClockCorrected =
              obs.alignment_status === 'ALIGNED' || obs.alignment_status === 'PARTIALLY_ALIGNED'
            const explanation =
              typeof obs.reliability_metadata?.explanation === 'string'
                ? obs.reliability_metadata.explanation
                : 'No additional calculation notes.'

            return (
              <div
                key={obs.id}
                className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3 hover:border-slate-700 transition text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`px-2 py-0.5 rounded border text-[10px] font-bold uppercase ${getAlignmentBadgeClass(
                        obs.alignment_status
                      )}`}
                    >
                      {obs.alignment_status}
                    </span>
                    <span
                      className={`px-2 py-0.5 rounded border text-[10px] font-mono ${getTimezoneBadgeClass(
                        obs.timezone_status
                      )}`}
                    >
                      TZ: {obs.timezone_status}
                    </span>
                    <span className="px-2 py-0.5 rounded border border-slate-700 bg-slate-950 text-slate-300 font-mono text-[10px]">
                      Prec: {obs.timestamp_precision}
                    </span>
                    <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 font-mono text-[10px]">
                      {obs.source_field}
                    </span>
                    <span className="text-slate-200 font-semibold">
                      {obs.original_filename || `Evidence #${obs.evidence_id}`}
                    </span>
                    {obs.source_identifier && (
                      <span className="text-slate-400 font-mono text-[11px]">
                        ({obs.source_identifier})
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-2">
                    {obs.uncertainty_seconds !== null && obs.uncertainty_seconds !== undefined && (
                      <span
                        className="px-2 py-0.5 rounded bg-slate-950 border border-slate-800 font-mono text-[10px] text-slate-300"
                        title={
                          typeof obs.reliability_metadata?.uncertainty_definition === 'string'
                            ? obs.reliability_metadata.uncertainty_definition
                            : 'Timestamp uncertainty'
                        }
                      >
                        ±{obs.uncertainty_seconds.toFixed(2)}s{' '}
                        {obs.reliability_metadata?.uncertainty_definition ===
                        'combined_standard_uncertainty_1sigma'
                          ? '(1σ)'
                          : obs.reliability_metadata?.uncertainty_definition ===
                              'max_calendar_or_precision_half_bound'
                            ? '(bound)'
                            : '(quant.)'}
                      </span>
                    )}
                    <button
                      type="button"
                      onClick={() => toggleExpand(obs.id)}
                      className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-indigo-300 rounded text-[11px] font-medium cursor-pointer"
                    >
                      {isExpanded ? 'Hide Calculation' : 'Explain'}
                    </button>
                  </div>
                </div>

                {/* Distinct Visual Layers: Original vs Normalized vs Clock-Corrected Estimate */}
                <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 font-mono text-[11px]">
                  <div className="bg-slate-950/90 border border-slate-800 rounded-lg p-2.5">
                    <span className="block text-[10px] uppercase text-slate-500 mb-0.5">
                      Original Raw Value
                    </span>
                    <span className="text-slate-200 break-all">{obs.timestamp_raw}</span>
                    {obs.timezone_original && (
                      <span className="block text-[10px] text-slate-400 mt-0.5">
                        Orig TZ: {obs.timezone_original}
                      </span>
                    )}
                  </div>

                  <div className="bg-slate-950/90 border border-slate-800 rounded-lg p-2.5">
                    <span className="block text-[10px] uppercase text-sky-500 mb-0.5">
                      Normalized UTC
                    </span>
                    <span className={obs.timestamp_utc ? 'text-sky-300' : 'text-amber-400'}>
                      {formatUtcTimestamp(obs.timestamp_utc)}
                    </span>
                    <span className="block text-[10px] text-slate-500 mt-0.5">
                      Precision: {obs.timestamp_precision}
                    </span>
                  </div>

                  <div
                    className={`rounded-lg p-2.5 border ${
                      isClockCorrected
                        ? 'bg-emerald-950/25 border-emerald-800/70'
                        : 'bg-slate-950/90 border-slate-800'
                    }`}
                  >
                    <span className="block text-[10px] uppercase text-emerald-400 mb-0.5">
                      {isClockCorrected
                        ? 'Corrected UTC (Estimated)'
                        : 'Aligned Timeline UTC'}
                    </span>
                    <span
                      className={
                        obs.aligned_timestamp_utc ? 'text-emerald-300 font-semibold' : 'text-amber-400'
                      }
                    >
                      {formatUtcTimestamp(obs.aligned_timestamp_utc)}
                    </span>
                    {obs.clock_offset_seconds !== null && obs.clock_offset_seconds !== undefined && (
                      <span className="block text-[10px] text-amber-300 mt-0.5">
                        Clock adj: {obs.clock_offset_seconds >= 0 ? '+' : ''}
                        {obs.clock_offset_seconds.toFixed(2)}s
                        {obs.clock_drift_rate ? ` + drift` : ''}
                      </span>
                    )}
                  </div>
                </div>

                {obs.event_description && (
                  <p className="text-slate-400 text-[11px] truncate" title={obs.event_description}>
                    Context: {obs.event_description}
                  </p>
                )}

                {/* Expandable Provenance & Calculation Explanation */}
                {isExpanded && (
                  <div className="bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-2 text-[11px]">
                    <div className="text-slate-200">
                      <strong className="text-indigo-400">Explanation:</strong> {explanation}
                    </div>
                    <div className="text-slate-400 font-mono">
                      Method: {obs.extraction_method} • Type: {obs.timestamp_type} • Confidence:{' '}
                      {(obs.confidence_score * 100).toFixed(0)}% • Prior Alignments:{' '}
                      {obs.alignment_history.length}
                    </div>
                    <pre className="text-[10px] text-slate-400 overflow-x-auto bg-slate-900/70 p-2 rounded border border-slate-800">
                      {JSON.stringify(obs.reliability_metadata, null, 2)}
                    </pre>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
