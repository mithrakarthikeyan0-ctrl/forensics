/**
 * Centralized API client for the Forensic Intelligence Framework.
 */

import type {
  Case,
  CaseCreate,
  CaseDetail,
  EmbeddingSearchRequest,
  EmbeddingSearchResponse,
  Evidence,
  EvidenceVerifyResult,
  HealthResponse,
  ImageEmbeddingGenerateResponse,
  ImageEmbeddingStatusResponse,
  ImageSearchResponse,
  Provenance,
  TemporalAlignResponse,
  TemporalExtractResponse,
  TemporalTimelineResponse,
  ClockEstimate,
  TextToImageSearchRequest,
  VisualSearchRequest,
  ExtractedFeatureResponse,
  TextEmbeddingGenerateResponse,
  ClaimExtractResponse,
  ClaimListResponse,
  EvidenceClaimItem,
  RelationshipCandidateGenerateResponse,
  RelationshipCandidateListResponse,
  RelationshipVerifyRunResponse,
  RelationshipVerificationListResponse,
  ConflictAnalyzeResponse,
  ConflictListResponse,
  ConflictDetailResponse,
  ConflictReviewRequest,
  ConflictReviewResponse,
  CaseWorkflowSummary,
} from '../types'

export type { HealthResponse }

const API_BASE = import.meta.env.VITE_API_BASE_URL || ''

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let errMsg = `Server error ${res.status}: ${res.statusText}`
    try {
      const errJson = await res.json()
      if (errJson.detail) {
        errMsg = typeof errJson.detail === 'string' ? errJson.detail : JSON.stringify(errJson.detail)
      }
    } catch {
      // Ignore json parse error
    }
    throw new Error(errMsg)
  }
  return res.json()
}

export async function fetchHealthStatus(): Promise<HealthResponse> {
  const res = await fetch(`${API_BASE}/api/health`)
  return handleResponse<HealthResponse>(res)
}

export async function fetchCases(): Promise<Case[]> {
  const res = await fetch(`${API_BASE}/api/cases`)
  return handleResponse<Case[]>(res)
}

export async function createCase(data: CaseCreate): Promise<Case> {
  const res = await fetch(`${API_BASE}/api/cases`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
  return handleResponse<Case>(res)
}

export async function fetchCaseDetail(caseId: number): Promise<CaseDetail> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}`)
  return handleResponse<CaseDetail>(res)
}

export async function uploadEvidence(
  caseId: number,
  file: File,
  sourceDevice?: string,
  sourceDescription?: string
): Promise<Evidence> {
  const formData = new FormData()
  formData.append('file', file)
  if (sourceDevice) formData.append('source_device', sourceDevice)
  if (sourceDescription) formData.append('source_description', sourceDescription)

  const res = await fetch(`${API_BASE}/api/cases/${caseId}/evidence`, {
    method: 'POST',
    body: formData,
  })
  return handleResponse<Evidence>(res)
}

export async function verifyEvidenceIntegrity(evidenceId: number): Promise<EvidenceVerifyResult> {
  const res = await fetch(`${API_BASE}/api/evidence/${evidenceId}/verify`)
  return handleResponse<EvidenceVerifyResult>(res)
}

export async function fetchEvidenceMetadata(evidenceId: number): Promise<Record<string, unknown>> {
  const res = await fetch(`${API_BASE}/api/evidence/${evidenceId}/metadata`)
  return handleResponse<Record<string, unknown>>(res)
}

export async function fetchEvidenceProvenance(evidenceId: number): Promise<Provenance> {
  const res = await fetch(`${API_BASE}/api/evidence/${evidenceId}/provenance`)
  return handleResponse<Provenance>(res)
}

export function getEvidenceDownloadUrl(evidenceId: number): string {
  return `${API_BASE}/api/evidence/${evidenceId}/download`
}

export async function searchEvidenceEmbeddings(
  payload: EmbeddingSearchRequest
): Promise<EmbeddingSearchResponse> {
  const res = await fetch(`${API_BASE}/api/evidence/embeddings/search`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return handleResponse<EmbeddingSearchResponse>(res)
}

export async function generateImageEmbedding(
  evidenceId: number,
  reprocess = false
): Promise<ImageEmbeddingGenerateResponse> {
  const res = await fetch(`${API_BASE}/api/evidence/${evidenceId}/image-embeddings/generate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reprocess }),
  })
  return handleResponse<ImageEmbeddingGenerateResponse>(res)
}

export async function fetchImageEmbeddingStatus(
  evidenceId: number
): Promise<ImageEmbeddingStatusResponse> {
  const res = await fetch(`${API_BASE}/api/evidence/${evidenceId}/image-embeddings/status`)
  return handleResponse<ImageEmbeddingStatusResponse>(res)
}

export async function searchVisualSimilarity(
  payload: VisualSearchRequest
): Promise<ImageSearchResponse> {
  const res = await fetch(`${API_BASE}/api/image-search/visual`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return handleResponse<ImageSearchResponse>(res)
}

export async function searchTextToImage(
  payload: TextToImageSearchRequest
): Promise<ImageSearchResponse> {
  const res = await fetch(`${API_BASE}/api/image-search/text`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return handleResponse<ImageSearchResponse>(res)
}

export async function extractCaseTemporalObservations(
  caseId: number
): Promise<TemporalExtractResponse> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/temporal/extract`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
  })
  return handleResponse<TemporalExtractResponse>(res)
}

export async function alignCaseTemporalObservations(
  caseId: number
): Promise<TemporalAlignResponse> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/temporal/align`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ auto_detect_gps_anchors: true }),
  })
  return handleResponse<TemporalAlignResponse>(res)
}

export async function fetchCaseTemporalTimeline(
  caseId: number,
  filters?: {
    fileType?: string
    sourceField?: string
    alignmentStatus?: string
    startUtc?: string
    endUtc?: string
  }
): Promise<TemporalTimelineResponse> {
  const params = new URLSearchParams()
  if (filters?.fileType) params.set('file_type', filters.fileType)
  if (filters?.sourceField) params.set('source_field', filters.sourceField)
  if (filters?.alignmentStatus) params.set('alignment_status', filters.alignmentStatus)
  if (filters?.startUtc) params.set('start_utc', filters.startUtc)
  if (filters?.endUtc) params.set('end_utc', filters.endUtc)

  const qs = params.toString()
  const url = `${API_BASE}/api/cases/${caseId}/temporal/timeline${qs ? `?${qs}` : ''}`
  const res = await fetch(url)
  return handleResponse<TemporalTimelineResponse>(res)
}

export async function fetchCaseClockAnalysis(
  caseId: number,
  activeOnly = false
): Promise<ClockEstimate[]> {
  const res = await fetch(
    `${API_BASE}/api/cases/${caseId}/temporal/clock-analysis?active_only=${activeOnly}`
  )
  return handleResponse<ClockEstimate[]>(res)
}

export async function triggerFeatureExtraction(
  evidenceId: number,
  reextract = false
): Promise<ExtractedFeatureResponse> {
  const res = await fetch(`${API_BASE}/api/evidence/${evidenceId}/extract`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reextract }),
  })
  return handleResponse<ExtractedFeatureResponse>(res)
}

export async function generateTextEmbeddings(
  evidenceId: number,
  reprocess = false
): Promise<TextEmbeddingGenerateResponse> {
  const res = await fetch(`${API_BASE}/api/evidence/${evidenceId}/embeddings/generate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reprocess }),
  })
  return handleResponse<TextEmbeddingGenerateResponse>(res)
}

export async function extractCaseClaims(caseId: number): Promise<ClaimExtractResponse> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/claims/extract`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
  })
  return handleResponse<ClaimExtractResponse>(res)
}

export async function fetchCaseClaims(
  caseId: number,
  limit = 100
): Promise<ClaimListResponse> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/claims?limit=${limit}`)
  return handleResponse<ClaimListResponse>(res)
}

export async function verifyCaseClaim(
  caseId: number,
  claimId: number,
  payload: {
    verification_status: 'VERIFIED_BY_ANALYST' | 'DISPUTED' | 'REJECTED'
    reviewer_attribution: string
    verification_notes?: string
  }
): Promise<EvidenceClaimItem> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/claims/${claimId}/verification`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return handleResponse<EvidenceClaimItem>(res)
}

export async function generateRelationshipCandidates(
  caseId: number
): Promise<RelationshipCandidateGenerateResponse> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/relationships/candidates/generate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
  })
  return handleResponse<RelationshipCandidateGenerateResponse>(res)
}

export async function fetchRelationshipCandidates(
  caseId: number,
  limit = 100
): Promise<RelationshipCandidateListResponse> {
  const res = await fetch(
    `${API_BASE}/api/cases/${caseId}/relationships/candidates?limit=${limit}`
  )
  return handleResponse<RelationshipCandidateListResponse>(res)
}

export async function verifyCaseRelationships(
  caseId: number
): Promise<RelationshipVerifyRunResponse> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/relationships/verify`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
  })
  return handleResponse<RelationshipVerifyRunResponse>(res)
}

export async function fetchRelationshipVerifications(
  caseId: number,
  limit = 100
): Promise<RelationshipVerificationListResponse> {
  const res = await fetch(
    `${API_BASE}/api/cases/${caseId}/relationships/verification?limit=${limit}`
  )
  return handleResponse<RelationshipVerificationListResponse>(res)
}

export async function analyzeCaseConflicts(caseId: number): Promise<ConflictAnalyzeResponse> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/conflicts/analyze`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
  })
  return handleResponse<ConflictAnalyzeResponse>(res)
}

export async function fetchCaseConflicts(
  caseId: number,
  filters?: {
    conflictCategory?: string
    decisionState?: string
    severity?: string
    assessmentStatus?: string
    includeSuppressed?: boolean
    includeHistorical?: boolean
    skip?: number
    limit?: number
  }
): Promise<ConflictListResponse> {
  const params = new URLSearchParams()
  if (filters?.conflictCategory) params.set('conflict_category', filters.conflictCategory)
  if (filters?.decisionState) params.set('decision_state', filters.decisionState)
  if (filters?.severity) params.set('severity', filters.severity)
  if (filters?.assessmentStatus) params.set('assessment_status', filters.assessmentStatus)
  if (filters?.includeSuppressed !== undefined) {
    params.set('include_suppressed', String(filters.includeSuppressed))
  }
  if (filters?.includeHistorical !== undefined) {
    params.set('include_historical', String(filters.includeHistorical))
  }
  if (filters?.skip !== undefined) params.set('skip', String(filters.skip))
  if (filters?.limit !== undefined) params.set('limit', String(filters.limit))

  const qs = params.toString()
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/conflicts${qs ? `?${qs}` : ''}`)
  return handleResponse<ConflictListResponse>(res)
}

export async function fetchCaseConflictDetail(
  caseId: number,
  conflictId: number
): Promise<ConflictDetailResponse> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/conflicts/${conflictId}`)
  return handleResponse<ConflictDetailResponse>(res)
}

export async function submitConflictReview(
  caseId: number,
  conflictId: number,
  payload: ConflictReviewRequest
): Promise<ConflictReviewResponse> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/conflicts/${conflictId}/review`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return handleResponse<ConflictReviewResponse>(res)
}

export async function fetchCaseWorkflowSummary(caseId: number): Promise<CaseWorkflowSummary> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}/workflow-summary`)
  return handleResponse<CaseWorkflowSummary>(res)
}
