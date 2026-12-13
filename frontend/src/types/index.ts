/**
 * Forensic Framework TypeScript Interfaces
 */

export interface HealthResponse {
  status: string
  app_name: string
  version: string
  database: string
  timestamp: string
}

export interface Case {
  id: number
  case_number: string
  case_name: string
  description?: string
  status: string
  created_at: string
  updated_at: string
  evidence_count: number
}

export interface CaseDetail extends Case {
  evidence_items: Evidence[]
}

export interface CaseCreate {
  case_name: string
  case_number?: string
  description?: string
  status?: string
}

export interface Evidence {
  id: number
  case_id: number
  original_filename: string
  stored_filename: string
  file_type: 'IMAGE' | 'VIDEO' | 'AUDIO' | 'DOCUMENT' | 'LOG' | string
  file_size: number
  mime_type: string
  sha256_hash: string
  source_device?: string
  original_timestamp?: string
  extracted_metadata?: Record<string, unknown>
  processing_status: string
  uploaded_at: string
}

export interface EvidenceVerifyResult {
  evidence_id: number
  original_filename: string
  stored_filename: string
  original_sha256: string
  recalculated_sha256: string
  integrity_status: string
  matches: boolean
  verified_at: string
  message: string
}

export interface Provenance {
  id: number
  evidence_id: number
  acquisition_method: string
  acquisition_timestamp: string
  source_description?: string
  transformation_history: Array<Record<string, unknown>>
  integrity_status: string
}

export interface EmbeddingSearchRequest {
  query: string
  case_id: number
  evidence_id?: number
  top_k?: number
  min_score?: number
  model_name?: string
}

export interface EmbeddingSearchResultItem {
  evidence_id: number
  original_filename: string
  case_id: number
  chunk_index: number
  chunk_text: string
  similarity_score: number
  model_name: string
  model_version: string
}

export interface EmbeddingSearchResponse {
  query: string
  total_matches: number
  model_name: string
  model_version: string
  results: EmbeddingSearchResultItem[]
  disclaimer?: string | null
}

export interface ImageEmbeddingGenerateResponse {
  evidence_id: number
  chunk_index: number
  modality: string
  model_name: string
  model_version: string
  embedding_dimension: number
  status: string
  message: string
}

export interface ImageEmbeddingStatusResponse {
  evidence_id: number
  has_embedding: boolean
  modality: string
  model_name?: string | null
  model_version?: string | null
  embedding_dimension?: number | null
  processing_status?: string | null
  created_at?: string | null
}

export interface VisualSearchRequest {
  evidence_id: number
  case_id: number
  top_k?: number
  min_score?: number
  include_self?: boolean
  model_name?: string
}

export interface TextToImageSearchRequest {
  query: string
  case_id: number
  top_k?: number
  min_score?: number
  model_name?: string
}

export interface ImageSearchResultItem {
  evidence_id: number
  original_filename: string
  case_id: number
  file_type: string
  modality: string
  similarity_score: number
  model_name: string
  model_version: string
}

export interface ImageSearchResponse {
  search_mode: 'visual' | 'text_to_image' | string
  case_id: number
  query?: string | null
  source_evidence_id?: number | null
  total_matches: number
  model_name: string
  model_version: string
  results: ImageSearchResultItem[]
  disclaimer?: string | null
}

export interface TemporalExtractResponse {
  case_id: number
  processed_evidence_count: number
  newly_extracted_observations: number
  preserved_existing_observations: number
}

export interface TemporalAlignResponse {
  case_id: number
  total_observations_evaluated: number
  active_clock_models: number
  status_breakdown: Record<string, number>
  clock_estimate_ids: number[]
  disclaimer?: string | null
}

export interface TemporalObservation {
  id: number
  evidence_id: number
  case_id: number
  original_filename?: string | null
  file_type?: string | null
  record_index: number
  timestamp_raw: string
  timestamp_type: string
  source_field: string
  source_identifier?: string | null
  event_description?: string | null
  timezone_original?: string | null
  timezone_status: string
  timestamp_utc?: string | null
  timestamp_precision: string
  clock_estimate_id?: number | null
  clock_offset_seconds?: number | null
  clock_drift_rate?: number | null
  uncertainty_seconds?: number | null
  aligned_timestamp_utc?: string | null
  alignment_status: string
  extraction_method: string
  confidence_score: number
  reliability_metadata: Record<string, unknown>
  alignment_history: Array<Record<string, unknown>>
  created_at: string
}

export interface ClockEstimate {
  id: number
  case_id: number
  device_identifier: string
  reference_source: string
  model_type: string
  measurement_kind: string
  estimation_method: string
  offset_seconds?: number | null
  drift_rate_sps?: number | null
  drift_rate_sec_per_day?: number | null
  reference_epoch_utc?: string | null
  anchor_count: number
  supporting_anchors: Array<Record<string, unknown>>
  residual_error_seconds?: number | null
  uncertainty_seconds?: number | null
  is_active: boolean
  notes?: string | null
  created_at: string
}

export interface TemporalTimelineResponse {
  case_id: number
  total_observations: number
  aligned_or_normalized_count: number
  unresolved_count: number
  timeline: TemporalObservation[]
  disclaimer?: string | null
}

// =============================================================================
// Milestone 2A/2B Feature Extraction & Text Embedding Types
// =============================================================================

export interface ExtractedFeatureResponse {
  id: number
  evidence_id: number
  modality: string
  extracted_features: Record<string, unknown>
  extraction_status: string
  extraction_timestamp: string
  errors?: string[]
  extractor_service: string
}

export interface ExtractionStatusResponse {
  evidence_id: number
  modality: string
  extraction_status: string
  extraction_timestamp?: string | null
  errors: string[]
  extractor_service?: string | null
}

export interface TextEmbeddingGenerateResponse {
  evidence_id: number
  status: string
  total_chunks: number
  embedded_chunks: number
  model_name: string
  model_version: string
  embedding_dimension: number
  message: string
}

// =============================================================================
// Milestone 2E Claims, Relationships & Conflict Review Types
// =============================================================================

export interface EvidenceClaimItem {
  id: number
  case_id: number
  evidence_id: number
  original_filename?: string | null
  temporal_observation_id?: number | null
  claim_origin: 'machine_extracted' | 'investigator_entered' | string
  modality: string
  claim_type: string
  claim_text: string
  subject?: string | null
  predicate?: string | null
  object_value?: string | null
  polarity: 'affirmative' | 'negative' | 'uncertain' | string
  event_reference?: string | null
  extraction_method: string
  extractor_version: string
  extraction_confidence?: number | null
  analyst_assessed_reliability?: number | null
  verification_status: 'UNVERIFIED' | 'VERIFIED_BY_ANALYST' | 'DISPUTED' | 'REJECTED' | string
  investigator_attribution?: string | null
  is_superseded: boolean
  created_at: string
  updated_at: string
}

export interface ClaimExtractResponse {
  case_id: number
  processed_evidence_count: number
  newly_extracted_claims: number
  preserved_existing_machine_claims: number
  superseded_historical_claims: number
  preserved_manual_claims: number
}

export interface ClaimListResponse {
  case_id: number
  total: number
  skip: number
  limit: number
  items: EvidenceClaimItem[]
}

export interface RelationshipCandidateItem {
  id: number
  case_id: number
  source_claim_id: number
  target_claim_id: number
  source_evidence_id: number
  target_evidence_id: number
  candidate_category: string
  candidate_status: string
  retrieval_signals: string[]
  similarity_scores: Record<string, unknown>
  temporal_compatibility: Record<string, unknown>
  priority_score: number
  generation_method: string
  generator_version: string
  generated_at: string
  selection_explanation: string
  limitations_and_gaps: string[]
}

export interface RelationshipCandidateGenerateResponse {
  case_id: number
  evaluated_claims_count: number
  newly_created_candidates: number
  updated_existing_candidates: number
  preserved_existing_candidates: number
  total_selected_candidates: number
  candidates: RelationshipCandidateItem[]
}

export interface RelationshipCandidateListResponse {
  case_id: number
  total: number
  skip: number
  limit: number
  items: RelationshipCandidateItem[]
}

export interface EvidenceRelationshipItem {
  id: number
  case_id: number
  source_claim_id: number
  target_claim_id: number
  canonical_claim_a_id: number
  canonical_claim_b_id: number
  evidence_a_id: number
  evidence_b_id: number
  relationship_type: string
  link_status: string
  matching_rationale: string
  supporting_signals: Record<string, unknown>
  relationship_confidence: number
  review_status: string
  created_at: string
}

export interface RelationshipVerificationItem {
  id: number
  case_id: number
  candidate_id?: number | null
  relationship_id?: number | null
  source_claim_id: number
  target_claim_id: number
  decision_status: string
  relationship_type?: string | null
  proposed_relationship_type?: string | null
  decision_rationale: string
  uncertainty_and_limitations: string
  verification_method: string
  verification_version: string
  decided_at: string
}

export interface RelationshipVerifyRunResponse {
  case_id: number
  evaluated_candidates_count: number
  verified_count: number
  rejected_count: number
  requires_review_count: number
  insufficient_information_count: number
  newly_created_relationships: number
  verifications: RelationshipVerificationItem[]
}

export interface RelationshipVerificationListResponse {
  case_id: number
  total: number
  skip: number
  limit: number
  items: RelationshipVerificationItem[]
}

export type ConflictCategoryType =
  | 'TEMPORAL_INCONSISTENCY'
  | 'SEMANTIC_CONTRADICTION'
  | 'PROVENANCE_INCONSISTENCY'
  | 'CROSS_MODAL_INCONSISTENCY'
  | 'INSUFFICIENT_CORROBORATION'

export type ConflictDecisionStateType =
  | 'DETECTED'
  | 'REQUIRES_REVIEW'
  | 'SUPPRESSED'
  | 'INSUFFICIENT_INFORMATION'

export type ConflictSeverityType = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW' | 'INFO'

export type ConflictAssessmentStatusType =
  | 'OPEN'
  | 'SUPPRESSED_INSUFFICIENT_CONTEXT'
  | 'ACCEPTED'
  | 'REJECTED'
  | 'DEFERRED'
  | 'INCONCLUSIVE'

export type ConflictReviewDecisionType = 'ACCEPTED' | 'REJECTED' | 'DEFERRED' | 'INCONCLUSIVE'

export interface ConflictReviewEntry {
  review_id?: string
  decision: string
  reviewer_attribution: string
  attribution_authenticated?: boolean
  previous_assessment_status: string
  new_assessment_status: string
  reviewer_notes: string
  reviewed_at: string
}

export interface ConflictAssessment {
  id: number
  case_id: number
  relationship_id?: number | null
  conflict_category: ConflictCategoryType
  is_conflict: boolean
  severity: ConflictSeverityType
  involved_evidence_ids: number[]
  involved_claim_ids: number[]
  detection_method: string
  model_or_rule_version: string
  supporting_observations: Array<Record<string, unknown>>
  contradicting_observations: Array<Record<string, unknown>>
  decision_state: ConflictDecisionStateType
  suppression_reasons: string[]
  observed_values: Record<string, unknown>
  expected_conditions: Record<string, unknown>
  supporting_claim_ids: number[]
  contradicting_claim_ids: number[]
  human_review_required: boolean
  is_current: boolean
  superseded_by_assessment_id?: number | null
  evaluation_history: Array<Record<string, unknown>>
  temporal_delta_seconds?: number | null
  combined_uncertainty_seconds?: number | null
  semantic_contradiction_score?: number | null
  retrieval_similarity_score?: number | null
  uncertainty_and_limitations: string
  reasoning_trace: Record<string, unknown>
  assessment_status: ConflictAssessmentStatusType
  reviewer_decision?: string | null
  reviewer_notes?: string | null
  review_history: ConflictReviewEntry[]
  created_at: string
  updated_at: string
}

export interface ConflictOverviewSummary {
  total_current: number
  detected_count: number
  requires_review_count: number
  suppressed_count: number
  insufficient_information_count: number
  open_count: number
  accepted_count: number
  rejected_count: number
  deferred_count: number
  inconclusive_count: number
}

export interface ConflictAnalyzeResponse {
  case_id: number
  evaluated_relationships_count: number
  skipped_ineligible_relationships_count: number
  detected_count: number
  requires_review_count: number
  suppressed_count: number
  insufficient_information_count: number
  preserved_existing_decisions: number
  preserved_analyst_decisions: number
  superseded_historical_assessments: number
  detection_method: string
  detector_version: string
  disclaimer: string
  assessments: ConflictAssessment[]
}

export interface ConflictListResponse {
  case_id: number
  total: number
  skip: number
  limit: number
  disclaimer: string
  summary?: ConflictOverviewSummary | null
  items: ConflictAssessment[]
}

export interface ConflictInvolvedEvidenceItem {
  id: number
  original_filename: string
  file_type: string
  source_device?: string | null
  sha256_hash: string
  uploaded_at?: string | null
  provenance?: {
    acquisition_method: string
    acquisition_timestamp?: string | null
    integrity_status: string
    source_description?: string | null
    transformation_history: Array<Record<string, unknown>>
  } | null
}

export interface ConflictDetailResponse {
  assessment: ConflictAssessment
  relationship?: EvidenceRelationshipItem | null
  involved_claims: Array<Record<string, unknown>>
  involved_evidence: ConflictInvolvedEvidenceItem[]
  temporal_observations: Array<Record<string, unknown>>
  disclaimer: string
}

export interface ConflictReviewRequest {
  review_decision: ConflictReviewDecisionType
  reviewer_attribution: string
  reviewer_notes: string
}

export interface ConflictReviewResponse {
  assessment: ConflictAssessment
  previous_assessment_status: ConflictAssessmentStatusType
  new_assessment_status: ConflictAssessmentStatusType
  review_entry: ConflictReviewEntry
  attribution_authenticated: boolean
  disclaimer: string
}

export interface CaseWorkflowSummary {
  case_id: number
  evidence_count: number
  verified_provenance_count: number
  extracted_features_count: number
  text_embeddings_count: number
  image_embeddings_count: number
  temporal_observations_count: number
  aligned_temporal_count: number
  claims_count: number
  candidates_count: number
  verified_relationships_count: number
  conflicts_total_count: number
  conflicts_detected_count: number
  conflicts_requires_review_count: number
  conflicts_suppressed_count: number
  conflicts_insufficient_count: number
  conflicts_reviewed_count: number
}
