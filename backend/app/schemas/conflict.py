"""Pydantic schemas for Milestone 2E claims, evidence relationships, and conflict assessments."""

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ClaimOriginType = Literal["machine_extracted", "investigator_entered"]
ClaimModalityType = Literal[
    "image_metadata",
    "image_visual",
    "document_metadata",
    "log_record",
    "provenance",
    "temporal_observation",
    "document",
    "log",
    "image",
    "manual",
]
ClaimCategoryType = Literal[
    "device_identity",
    "location_fix",
    "temporal_assertion",
    "document_attribute",
    "log_event",
    "provenance_record",
    "integrity_check",
    "entity_attribute",
    "event_assertion",
    "negation_assertion",
]
ClaimPolarityType = Literal["affirmative", "negative", "uncertain"]
ClaimVerificationType = Literal["UNVERIFIED", "VERIFIED_BY_ANALYST", "DISPUTED", "REJECTED"]

RelationshipTypeEnum = Literal[
    "SAME_EVENT",
    "SAME_ENTITY",
    "SAME_DEVICE",
    "CAUSAL_SEQUENCE",
    "CROSS_MODAL_REFERENCE",
]
LinkStatusType = Literal["RELATED", "POSSIBLY_RELATED", "INSUFFICIENT_CONTEXT"]
RelationshipReviewType = Literal["UNREVIEWED", "CONFIRMED", "REJECTED"]

CandidateCategoryType = Literal[
    "SAME_EVIDENCE",
    "SHARED_ENTITY",
    "TEXT_SIMILARITY",
    "VISUAL_SIMILARITY",
    "TEMPORAL_PROXIMITY",
    "MULTIPLE_SIGNALS",
]
CandidateStatusType = Literal[
    "PENDING_SCREENING",
    "SUPERSEDED_CLAIM_PAIR",
    "DISMISSED",
    "PROMOTED_TO_RELATIONSHIP",
]

CANDIDATE_SCREENING_DISCLAIMER = (
    "Forensic Notice: Relationship candidate screening identifies pairs warranting review based on "
    "contextual, geometric embedding, or temporal proximity signals. It never establishes a verified "
    "relationship, shared provenance, factual agreement, or contradiction."
)

VerificationDecisionType = Literal[
    "VERIFIED",
    "REJECTED",
    "REQUIRES_REVIEW",
    "INSUFFICIENT_INFORMATION",
]

VERIFICATION_DISCLAIMER = (
    "Forensic Notice: Relationship verification evaluates whether independent claim, temporal, entity, "
    "event, and provenance observations support linking two claims. A verified relationship does NOT prove "
    "that either underlying claim is factually true, nor does it establish tampering or contradiction."
)

ConflictCategoryType = Literal[
    "TEMPORAL_INCONSISTENCY",
    "SEMANTIC_CONTRADICTION",
    "PROVENANCE_INCONSISTENCY",
    "CROSS_MODAL_INCONSISTENCY",
    "INSUFFICIENT_CORROBORATION",
]
ConflictSeverityType = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"]
ConflictDecisionStateType = Literal[
    "DETECTED",
    "REQUIRES_REVIEW",
    "SUPPRESSED",
    "INSUFFICIENT_INFORMATION",
]
CONFLICT_ANALYSIS_DISCLAIMER = (
    "Conflict analysis identifies potential factual, temporal, provenance, or cross-modal "
    "incompatibilities for investigative review. A conflict assessment does not determine which "
    "claim is true or false, does not establish intent or authenticity tampering, and must not "
    "be used as standalone proof of guilt."
)
AssessmentStatusType = Literal[
    "OPEN",
    "SUPPRESSED_INSUFFICIENT_CONTEXT",
    "ACCEPTED",
    "REJECTED",
    "DEFERRED",
    "INCONCLUSIVE",
]
ConflictReviewDecisionType = Literal[
    "ACCEPTED",
    "REJECTED",
    "DEFERRED",
    "INCONCLUSIVE",
]


class ClaimExtractRequest(BaseModel):
    """Optional payload scoping deterministic claim extraction to specific case evidence IDs."""

    evidence_ids: Optional[List[int]] = Field(
        default=None,
        description="Optional evidence IDs within the case. Defaults to all evidence in the case.",
    )


class ClaimExtractResponse(BaseModel):
    """Summary returned after deterministic case-level claim extraction."""

    case_id: int
    processed_evidence_count: int
    newly_extracted_claims: int
    preserved_existing_machine_claims: int
    recorded_reproduction_observations: int = 0
    superseded_historical_claims: int = 0
    preserved_manual_claims: int
    extractor_version: str


class ClaimExtractionObservationResponse(BaseModel):
    """Provenance record of an extractor version/run generating or reproducing a claim."""

    id: int
    extractor_version: str
    extraction_method: str
    extraction_confidence: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Automated extraction process certainty in [0.0, 1.0] recorded during this run.",
    )
    source_field: str
    source_location: Dict[str, Any] = Field(default_factory=dict)
    observed_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ManualClaimCreate(BaseModel):
    """Payload to create an investigator-entered EvidenceClaim anchored to a case evidence asset."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: int = Field(..., description="Target evidence ID within the requested case.")
    claim_text: str = Field(..., min_length=1, max_length=4000, description="Explicit claim statement.")
    modality: ClaimModalityType = Field(default="manual", description="Evidence modality or source type.")
    claim_type: ClaimCategoryType = Field(default="event_assertion")
    subject: Optional[str] = Field(default=None, max_length=255)
    predicate: Optional[str] = Field(default=None, max_length=128)
    object_value: Optional[str] = Field(default=None, max_length=2000)
    polarity: ClaimPolarityType = Field(default="affirmative")
    event_reference: Optional[str] = Field(default=None, max_length=255)
    entities_json: List[str] = Field(default_factory=list)
    temporal_observation_id: Optional[int] = Field(
        default=None,
        description="Optional linked TemporalObservation belonging to the same evidence and case.",
    )
    temporal_start_utc: Optional[datetime] = None
    temporal_end_utc: Optional[datetime] = None
    temporal_uncertainty_seconds: Optional[float] = Field(default=None, ge=0.0)
    source_field: str = Field(default="MANUAL:investigator_note", min_length=1, max_length=128)
    source_location: Dict[str, Any] = Field(default_factory=dict)
    investigator_attribution: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description=(
            "Mandatory self-reported investigator attribution text. "
            "Unauthenticated user-supplied string, NOT a verified login identity."
        ),
    )
    analyst_assessed_reliability: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Optional investigator-assessed reliability weight in [0.0, 1.0]. "
            "Represents subjective reliability assessment, NOT automated extraction confidence, "
            "proof, or verification status. Remains null if not explicitly provided."
        ),
    )

    @field_validator("claim_text", "investigator_attribution", "source_field")
    @classmethod
    def must_not_be_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("Field cannot be empty or whitespace-only.")
        return value.strip()


class ClaimVerificationUpdate(BaseModel):
    """Explicit analyst verification action updating a claim's verification_status."""

    model_config = ConfigDict(extra="forbid")

    verification_status: ClaimVerificationType = Field(
        ...,
        description="Target verification status. Only this explicit action may assign VERIFIED_BY_ANALYST.",
    )
    reviewer_attribution: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Self-reported (unauthenticated) reviewer attribution performing the verification step.",
    )
    verification_notes: Optional[str] = Field(default=None, max_length=2000)
    analyst_assessed_reliability: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Optional analyst-assessed reliability weight in [0.0, 1.0]; "
            "independent of verification_status and does not modify extraction_confidence."
        ),
    )

    @field_validator("reviewer_attribution")
    @classmethod
    def reviewer_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("reviewer_attribution cannot be empty or whitespace-only.")
        return value.strip()


class EvidenceClaimResponse(BaseModel):
    """Serialized EvidenceClaim with separated confidence dimensions, verification status, and provenance observations."""

    id: int
    case_id: int
    evidence_id: int
    original_filename: Optional[str] = None
    temporal_observation_id: Optional[int] = None
    claim_origin: ClaimOriginType
    modality: ClaimModalityType
    claim_type: ClaimCategoryType
    claim_text: str
    subject: Optional[str] = None
    predicate: Optional[str] = None
    object_value: Optional[str] = None
    polarity: ClaimPolarityType
    event_reference: Optional[str] = None
    entities_json: List[str] = Field(default_factory=list)
    temporal_start_utc: Optional[datetime] = None
    temporal_end_utc: Optional[datetime] = None
    temporal_uncertainty_seconds: Optional[float] = None
    source_field: str
    source_location_key: str
    source_location: Dict[str, Any] = Field(default_factory=dict)
    extraction_method: str
    extractor_version: str
    extraction_confidence: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Automated extraction/parser certainty in [0.0, 1.0] (machine claims only; null for manual claims).",
    )
    analyst_assessed_reliability: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Optional investigator-entered reliability weight in [0.0, 1.0]; independent of verification_status.",
    )
    confidence_score: Optional[float] = Field(
        default=None,
        deprecated=True,
        description=(
            "DEPRECATED legacy compatibility field retained only for pre-2E.1.2 rows. "
            "Use extraction_confidence or analyst_assessed_reliability instead."
        ),
    )
    verification_status: ClaimVerificationType
    investigator_attribution: Optional[str] = Field(
        default=None,
        description="Self-reported attribution string when manually entered; unauthenticated unless attribution_authenticated is True.",
    )
    attribution_authenticated: bool = Field(
        default=False,
        description="False when no cryptographic/login identity provider verified investigator_attribution.",
    )
    is_superseded: bool = False
    superseded_by_claim_id: Optional[int] = None
    extraction_observations: List[ClaimExtractionObservationResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ClaimListResponse(BaseModel):
    """Paginated list wrapper for case-isolated EvidenceClaim queries."""

    case_id: int
    total: int
    skip: int
    limit: int
    items: List[EvidenceClaimResponse]


class EvidenceRelationshipResponse(BaseModel):
    """Serialized EvidenceRelationship linking two claims in the same case."""

    id: int
    case_id: int
    source_claim_id: int
    target_claim_id: int
    canonical_claim_a_id: int
    canonical_claim_b_id: int
    evidence_a_id: int
    evidence_b_id: int
    relationship_type: RelationshipTypeEnum
    link_status: LinkStatusType
    matching_rationale: str
    supporting_signals: Dict[str, Any] = Field(default_factory=dict)
    relationship_confidence: float = Field(ge=0.0, le=1.0)
    review_status: RelationshipReviewType
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ConflictAssessmentResponse(BaseModel):
    """Serialized ConflictAssessment foundation schema."""

    id: int
    case_id: int
    relationship_id: Optional[int] = None
    conflict_category: ConflictCategoryType
    is_conflict: bool
    severity: ConflictSeverityType
    involved_evidence_ids: List[int] = Field(default_factory=list)
    involved_claim_ids: List[int] = Field(default_factory=list)
    detection_method: str
    model_or_rule_version: str
    supporting_observations: List[Dict[str, Any]] = Field(default_factory=list)
    contradicting_observations: List[Dict[str, Any]] = Field(default_factory=list)
    decision_state: Optional[ConflictDecisionStateType] = None
    suppression_reasons: List[str] = Field(default_factory=list)
    observed_values: Dict[str, Any] = Field(default_factory=dict)
    expected_conditions: Dict[str, Any] = Field(default_factory=dict)
    supporting_claim_ids: List[int] = Field(default_factory=list)
    contradicting_claim_ids: List[int] = Field(default_factory=list)
    human_review_required: bool = True
    is_current: bool = True
    superseded_by_assessment_id: Optional[int] = None
    evaluation_history: List[Dict[str, Any]] = Field(default_factory=list)
    temporal_delta_seconds: Optional[float] = None
    combined_uncertainty_seconds: Optional[float] = None
    semantic_contradiction_score: Optional[float] = None
    retrieval_similarity_score: Optional[float] = None
    uncertainty_and_limitations: str
    reasoning_trace: Dict[str, Any] = Field(default_factory=dict)
    assessment_status: AssessmentStatusType
    reviewer_decision: Optional[str] = None
    reviewer_notes: Optional[str] = None
    review_history: List[Dict[str, Any]] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def verify_is_conflict_consistency(self) -> "ConflictAssessmentResponse":
        if self.decision_state is None:
            self.decision_state = (
                "INSUFFICIENT_INFORMATION"
                if self.conflict_category == "INSUFFICIENT_CORROBORATION"
                else "DETECTED"
            )
        if self.conflict_category == "INSUFFICIENT_CORROBORATION" and self.is_conflict:
            raise ValueError("INSUFFICIENT_CORROBORATION cannot set is_conflict=True.")
        if (
            self.conflict_category != "INSUFFICIENT_CORROBORATION"
            and self.decision_state in ("SUPPRESSED", "INSUFFICIENT_INFORMATION")
            and self.is_conflict
        ):
            raise ValueError(f"decision_state='{self.decision_state}' cannot set is_conflict=True.")
        if (
            self.conflict_category != "INSUFFICIENT_CORROBORATION"
            and self.decision_state in ("DETECTED", "REQUIRES_REVIEW")
            and not self.is_conflict
        ):
            raise ValueError(f"{self.conflict_category} with decision_state='{self.decision_state}' must set is_conflict=True.")
        return self


class RelationshipCandidateGenerateRequest(BaseModel):
    """Configurable parameters for case-isolated relationship candidate screening."""

    model_config = ConfigDict(extra="forbid")

    include_superseded: bool = False
    include_same_evidence: bool = True
    include_shared_entity: bool = True
    include_text_similarity: bool = True
    include_visual_similarity: bool = True
    include_temporal_proximity: bool = True
    text_similarity_threshold: float = Field(default=0.55, ge=0.0, le=1.0)
    visual_similarity_threshold: float = Field(default=0.65, ge=0.0, le=1.0)
    temporal_window_seconds: float = Field(default=3600.0, ge=0.0, le=31536000.0)
    text_model_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    text_model_version: Optional[str] = Field(default=None, min_length=1, max_length=64)
    visual_model_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    visual_model_version: Optional[str] = Field(default=None, min_length=1, max_length=64)
    top_k_per_signal: int = Field(default=50, ge=1, le=500)
    max_candidates: int = Field(default=200, ge=1, le=2000)


class RelationshipCandidateResponse(BaseModel):
    """Serialized RelationshipCandidate screening record (never an unverified relationship assertion)."""

    id: int
    case_id: int
    source_claim_id: int
    target_claim_id: int
    canonical_claim_a_id: int
    canonical_claim_b_id: int
    source_evidence_id: int
    target_evidence_id: int
    evidence_a_id: int
    evidence_b_id: int
    candidate_category: CandidateCategoryType
    candidate_status: CandidateStatusType
    retrieval_signals: List[str] = Field(default_factory=list)
    similarity_scores: Dict[str, Any] = Field(default_factory=dict)
    temporal_compatibility: Dict[str, Any] = Field(default_factory=dict)
    priority_score: float = Field(ge=0.0, le=1.0)
    generation_method: str
    generator_version: str
    generated_at: datetime
    updated_at: datetime
    selection_explanation: str
    limitations_and_gaps: List[str] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class RelationshipCandidateGenerateResponse(BaseModel):
    """Summary and screened candidates returned after a case candidate-generation run."""

    case_id: int
    evaluated_claims_count: int
    superseded_claims_skipped: int = 0
    superseded_candidates_marked: int = 0
    newly_created_candidates: int
    updated_existing_candidates: int
    preserved_existing_candidates: int
    total_selected_candidates: int
    generation_method: str
    generator_version: str
    telemetry: Dict[str, Any] = Field(default_factory=dict)
    limitations: List[str] = Field(default_factory=list)
    disclaimer: str = Field(default=CANDIDATE_SCREENING_DISCLAIMER)
    candidates: List[RelationshipCandidateResponse] = Field(default_factory=list)


class RelationshipCandidateListResponse(BaseModel):
    """Paginated list wrapper for case-isolated RelationshipCandidate queries."""

    case_id: int
    total: int
    skip: int
    limit: int
    disclaimer: str = Field(default=CANDIDATE_SCREENING_DISCLAIMER)
    items: List[RelationshipCandidateResponse] = Field(default_factory=list)


class RelationshipVerifyRequest(BaseModel):
    """Payload to verify all or selected RelationshipCandidate rows in a single case."""

    model_config = ConfigDict(extra="forbid")

    candidate_ids: Optional[List[int]] = Field(
        default=None,
        description="Optional candidate IDs within the case. Defaults to all eligible candidates in the case.",
    )
    proposed_relationship_type: Optional[RelationshipTypeEnum] = Field(
        default=None,
        description="Optional explicit hypothesis to test against the pair (e.g. SAME_EVENT, SAME_DEVICE).",
    )
    same_event_temporal_tolerance_seconds: float = Field(default=60.0, ge=0.0, le=86400.0)
    causal_max_gap_seconds: float = Field(default=7200.0, ge=1.0, le=604800.0)
    include_superseded: bool = False


class RelationshipVerificationResponse(BaseModel):
    """Serialized RelationshipVerification audit record."""

    id: int
    case_id: int
    candidate_id: Optional[int] = None
    relationship_id: Optional[int] = None
    source_claim_id: int
    target_claim_id: int
    canonical_claim_a_id: int
    canonical_claim_b_id: int
    source_evidence_id: int
    target_evidence_id: int
    evidence_a_id: int
    evidence_b_id: int
    decision_status: VerificationDecisionType
    relationship_type: Optional[RelationshipTypeEnum] = None
    proposed_relationship_type: Optional[RelationshipTypeEnum] = None
    verification_signals: Dict[str, Any] = Field(default_factory=dict)
    supporting_observations: List[Dict[str, Any]] = Field(default_factory=list)
    contradictory_observations: List[Dict[str, Any]] = Field(default_factory=list)
    missing_information: List[str] = Field(default_factory=list)
    decision_rationale: str
    uncertainty_and_limitations: str
    verification_method: str
    verification_version: str
    is_current: bool = True
    superseded_by_verification_id: Optional[int] = None
    analyst_decision_preserved: bool = False
    decided_at: datetime

    model_config = ConfigDict(from_attributes=True)


class RelationshipVerifyRunResponse(BaseModel):
    """Summary returned after running case-isolated relationship verification."""

    case_id: int
    evaluated_candidates_count: int
    verified_count: int
    rejected_count: int
    requires_review_count: int
    insufficient_information_count: int
    preserved_existing_decisions: int
    preserved_analyst_decisions: int
    newly_created_relationships: int
    verification_method: str
    verification_version: str
    disclaimer: str = Field(default=VERIFICATION_DISCLAIMER)
    verifications: List[RelationshipVerificationResponse] = Field(default_factory=list)


class RelationshipVerificationListResponse(BaseModel):
    """Paginated list wrapper for RelationshipVerification records scoped to one case."""

    case_id: int
    total: int
    skip: int
    limit: int
    disclaimer: str = Field(default=VERIFICATION_DISCLAIMER)
    items: List[RelationshipVerificationResponse] = Field(default_factory=list)


class VerifiedRelationshipDetailResponse(BaseModel):
    """Serialized EvidenceRelationship enriched with its verification provenance."""

    relationship: EvidenceRelationshipResponse
    current_verification: Optional[RelationshipVerificationResponse] = None
    disclaimer: str = Field(default=VERIFICATION_DISCLAIMER)


class ConflictAnalyzeRequest(BaseModel):
    """Optional parameters controlling deterministic cross-modal conflict analysis."""

    relationship_ids: Optional[List[int]] = None
    include_corroboration_checks: bool = True
    ocr_confidence_threshold: float = Field(default=0.60, ge=0.0, le=1.0)
    temporal_margin_seconds: float = Field(default=0.0, ge=0.0)
    detector_version: str = Field(default="conflict_detector_v1.0.0", min_length=1, max_length=100)


class ConflictAnalyzeResponse(BaseModel):
    """Summary returned after running deterministic cross-modal conflict analysis for one case."""

    case_id: int
    evaluated_relationships_count: int
    skipped_ineligible_relationships_count: int
    detected_count: int
    requires_review_count: int
    suppressed_count: int
    insufficient_information_count: int
    preserved_existing_decisions: int
    preserved_analyst_decisions: int
    superseded_historical_assessments: int
    detection_method: str
    detector_version: str
    disclaimer: str = Field(default=CONFLICT_ANALYSIS_DISCLAIMER)
    assessments: List[ConflictAssessmentResponse] = Field(default_factory=list)


class ConflictOverviewSummary(BaseModel):
    """Case-wide active conflict assessment breakdown for investigator dashboard overview."""

    total_current: int = 0
    detected_count: int = 0
    requires_review_count: int = 0
    suppressed_count: int = 0
    insufficient_information_count: int = 0
    open_count: int = 0
    accepted_count: int = 0
    rejected_count: int = 0
    deferred_count: int = 0
    inconclusive_count: int = 0


class ConflictListResponse(BaseModel):
    """Paginated list wrapper for ConflictAssessment records scoped to one case."""

    case_id: int
    total: int
    skip: int
    limit: int
    disclaimer: str = Field(default=CONFLICT_ANALYSIS_DISCLAIMER)
    summary: Optional[ConflictOverviewSummary] = None
    items: List[ConflictAssessmentResponse] = Field(default_factory=list)


class ConflictDetailResponse(BaseModel):
    """Detailed serialized conflict assessment with linked verified relationship and context."""

    assessment: ConflictAssessmentResponse
    relationship: Optional[EvidenceRelationshipResponse] = None
    involved_claims: List[Dict[str, Any]] = Field(default_factory=list)
    involved_evidence: List[Dict[str, Any]] = Field(default_factory=list)
    temporal_observations: List[Dict[str, Any]] = Field(default_factory=list)
    disclaimer: str = Field(default=CONFLICT_ANALYSIS_DISCLAIMER)


class ConflictReviewRequest(BaseModel):
    """Audited analyst review payload for transitioning a conflict assessment decision."""

    model_config = ConfigDict(extra="forbid")

    review_decision: ConflictReviewDecisionType
    reviewer_attribution: str = Field(..., min_length=2, max_length=255)
    reviewer_notes: str = Field(..., min_length=1, max_length=4000)

    @field_validator("reviewer_attribution", "reviewer_notes")
    @classmethod
    def _reject_blank(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("Field must contain non-whitespace characters.")
        return stripped


class ConflictReviewResponse(BaseModel):
    """Result of an audited analyst review decision with full transition record."""

    assessment: ConflictAssessmentResponse
    previous_assessment_status: AssessmentStatusType
    new_assessment_status: AssessmentStatusType
    review_entry: Dict[str, Any]
    attribution_authenticated: bool = False
    disclaimer: str = Field(default=CONFLICT_ANALYSIS_DISCLAIMER)


class CaseWorkflowSummaryResponse(BaseModel):
    """Persisted counts across all 12 forensic investigation workflow stages for one case."""

    case_id: int
    evidence_count: int = 0
    verified_provenance_count: int = 0
    extracted_features_count: int = 0
    text_embeddings_count: int = 0
    image_embeddings_count: int = 0
    temporal_observations_count: int = 0
    aligned_temporal_count: int = 0
    claims_count: int = 0
    candidates_count: int = 0
    verified_relationships_count: int = 0
    conflicts_total_count: int = 0
    conflicts_detected_count: int = 0
    conflicts_requires_review_count: int = 0
    conflicts_suppressed_count: int = 0
    conflicts_insufficient_count: int = 0
    conflicts_reviewed_count: int = 0
