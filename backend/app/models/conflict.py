"""SQLAlchemy models for Milestone 2E cross-modal claims, relationships, and conflict assessments."""

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.ext.mutable import MutableDict
from sqlalchemy.orm import relationship, validates

from app.core.database import Base

CLAIM_ORIGINS = ("machine_extracted", "investigator_entered")
CLAIM_MODALITIES = (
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
)
CLAIM_TYPES = (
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
)
CLAIM_POLARITIES = ("affirmative", "negative", "uncertain")
CLAIM_VERIFICATION_STATUSES = ("UNVERIFIED", "VERIFIED_BY_ANALYST", "DISPUTED", "REJECTED")

RELATIONSHIP_TYPES = (
    "SAME_EVENT",
    "SAME_ENTITY",
    "SAME_DEVICE",
    "CAUSAL_SEQUENCE",
    "CROSS_MODAL_REFERENCE",
)
LINK_STATUSES = ("RELATED", "POSSIBLY_RELATED", "INSUFFICIENT_CONTEXT")
RELATIONSHIP_REVIEW_STATUSES = ("UNREVIEWED", "CONFIRMED", "REJECTED")

CONFLICT_CATEGORIES = (
    "TEMPORAL_INCONSISTENCY",
    "SEMANTIC_CONTRADICTION",
    "PROVENANCE_INCONSISTENCY",
    "CROSS_MODAL_INCONSISTENCY",
    "INSUFFICIENT_CORROBORATION",
)
CONFLICT_SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")
CONFLICT_DECISION_STATES = (
    "DETECTED",
    "REQUIRES_REVIEW",
    "SUPPRESSED",
    "INSUFFICIENT_INFORMATION",
)
ASSESSMENT_STATUSES = (
    "OPEN",
    "SUPPRESSED_INSUFFICIENT_CONTEXT",
    "ACCEPTED",
    "REJECTED",
    "DEFERRED",
    "INCONCLUSIVE",
)

CANDIDATE_CATEGORIES = (
    "SAME_EVIDENCE",
    "SHARED_ENTITY",
    "TEXT_SIMILARITY",
    "VISUAL_SIMILARITY",
    "TEMPORAL_PROXIMITY",
    "MULTIPLE_SIGNALS",
)
CANDIDATE_STATUSES = (
    "PENDING_SCREENING",
    "SUPERSEDED_CLAIM_PAIR",
    "DISMISSED",
    "PROMOTED_TO_RELATIONSHIP",
)
VERIFICATION_DECISION_STATUSES = (
    "VERIFIED",
    "REJECTED",
    "REQUIRES_REVIEW",
    "INSUFFICIENT_INFORMATION",
)


def utc_now():
    return datetime.now(timezone.utc)


class EvidenceClaim(Base):
    """Structured or manually entered forensic assertion tied to source evidence and case."""

    __tablename__ = "evidence_claims"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    case_id = Column(
        Integer,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    evidence_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    temporal_observation_id = Column(
        Integer,
        ForeignKey("temporal_observations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    claim_origin = Column(String(32), nullable=False, index=True)
    modality = Column(String(50), nullable=False, index=True)
    claim_type = Column(String(64), nullable=False, index=True)
    claim_text = Column(Text, nullable=False)

    subject = Column(String(255), nullable=True, index=True)
    predicate = Column(String(128), nullable=True)
    object_value = Column(Text, nullable=True)
    polarity = Column(String(32), nullable=False, default="affirmative")

    event_reference = Column(String(255), nullable=True, index=True)
    entities_json = Column(JSON, nullable=False, default=list)

    temporal_start_utc = Column(DateTime(timezone=True), nullable=True)
    temporal_end_utc = Column(DateTime(timezone=True), nullable=True)
    temporal_uncertainty_seconds = Column(Float, nullable=True)

    source_field = Column(String(128), nullable=False, index=True)
    source_location_key = Column(String(128), nullable=False, default="0")
    source_location = Column(MutableDict.as_mutable(JSON), nullable=False, default=dict)

    extraction_method = Column(String(128), nullable=False)
    extractor_version = Column(String(64), nullable=False)
    # Separated confidence dimensions (Milestone 2E.1.2):
    # - extraction_confidence: automated parser/extractor certainty in [0.0, 1.0] (machine claims only; None on manual).
    # - analyst_assessed_reliability: optional human-assigned reliability prior in [0.0, 1.0] (independent of verification_status).
    # - confidence_score: DEPRECATED legacy column retained nullable for historical DB compatibility; do not silently reinterpret.
    extraction_confidence = Column(Float, nullable=True)
    analyst_assessed_reliability = Column(Float, nullable=True)
    confidence_score = Column(Float, nullable=True)
    verification_status = Column(String(32), nullable=False, default="UNVERIFIED", index=True)
    # Unauthenticated self-reported investigator text (not verified login identity).
    investigator_attribution = Column(String(255), nullable=True)

    # Historical preservation / supersession lifecycle for newer extractor versions
    is_superseded = Column(Boolean, nullable=False, default=False, index=True)
    superseded_by_claim_id = Column(
        Integer,
        ForeignKey("evidence_claims.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    # Relationships
    case = relationship(
        "Case",
        back_populates="evidence_claims",
        primaryjoin="Case.id == EvidenceClaim.case_id",
        foreign_keys=[case_id],
    )
    evidence = relationship(
        "Evidence",
        back_populates="claims",
        primaryjoin="Evidence.id == EvidenceClaim.evidence_id",
        foreign_keys=[evidence_id],
    )
    temporal_observation = relationship(
        "TemporalObservation",
        primaryjoin="TemporalObservation.id == EvidenceClaim.temporal_observation_id",
        foreign_keys=[temporal_observation_id],
    )
    superseded_by = relationship(
        "EvidenceClaim",
        remote_side=[id],
        primaryjoin="EvidenceClaim.id == EvidenceClaim.superseded_by_claim_id",
        foreign_keys=[superseded_by_claim_id],
    )
    extraction_observations = relationship(
        "ClaimExtractionObservation",
        back_populates="claim",
        primaryjoin="EvidenceClaim.id == ClaimExtractionObservation.claim_id",
        foreign_keys="ClaimExtractionObservation.claim_id",
        cascade="all, delete-orphan",
        order_by="ClaimExtractionObservation.observed_at.asc(), ClaimExtractionObservation.id.asc()",
    )

    __table_args__ = (
        CheckConstraint(
            "extraction_confidence IS NULL OR (extraction_confidence >= 0.0 AND extraction_confidence <= 1.0)",
            name="ck_claim_extraction_conf_bounds",
        ),
        CheckConstraint(
            "analyst_assessed_reliability IS NULL OR (analyst_assessed_reliability >= 0.0 AND analyst_assessed_reliability <= 1.0)",
            name="ck_claim_analyst_rel_bounds",
        ),
        CheckConstraint(
            "confidence_score IS NULL OR (confidence_score >= 0.0 AND confidence_score <= 1.0)",
            name="ck_claim_confidence_bounds",
        ),
        CheckConstraint(f"claim_origin IN {CLAIM_ORIGINS}", name="ck_claim_origin_enum"),
        CheckConstraint(f"polarity IN {CLAIM_POLARITIES}", name="ck_claim_polarity_enum"),
        CheckConstraint(f"verification_status IN {CLAIM_VERIFICATION_STATUSES}", name="ck_claim_verification_enum"),
        CheckConstraint(
            "superseded_by_claim_id IS NULL OR superseded_by_claim_id != id",
            name="ck_claim_no_self_supersede",
        ),
        UniqueConstraint("id", "case_id", name="uq_claim_id_case"),
        UniqueConstraint("id", "case_id", "evidence_id", name="uq_claim_id_case_ev"),
        ForeignKeyConstraint(
            ["evidence_id", "case_id"],
            ["evidence.id", "evidence.case_id"],
            ondelete="CASCADE",
            name="fk_claim_evidence_same_case",
        ),
        ForeignKeyConstraint(
            ["temporal_observation_id", "case_id", "evidence_id"],
            ["temporal_observations.id", "temporal_observations.case_id", "temporal_observations.evidence_id"],
            name="fk_claim_temporal_same_case_ev",
        ),
        ForeignKeyConstraint(
            ["superseded_by_claim_id", "case_id", "evidence_id"],
            ["evidence_claims.id", "evidence_claims.case_id", "evidence_claims.evidence_id"],
            name="fk_claim_superseded_same_case_ev",
        ),
        UniqueConstraint(
            "evidence_id",
            "claim_origin",
            "source_field",
            "source_location_key",
            "claim_type",
            "claim_text",
            name="uq_evidence_claim_idempotent",
        ),
    )

    @validates("claim_origin")
    def _val_origin(self, key, value):
        if value not in CLAIM_ORIGINS:
            raise ValueError(f"Invalid claim_origin '{value}'. Allowed: {CLAIM_ORIGINS}")
        return value

    @validates("modality")
    def _val_modality(self, key, value):
        if value not in CLAIM_MODALITIES:
            raise ValueError(f"Invalid modality '{value}'. Allowed: {CLAIM_MODALITIES}")
        return value

    @validates("claim_type")
    def _val_claim_type(self, key, value):
        if value not in CLAIM_TYPES:
            raise ValueError(f"Invalid claim_type '{value}'. Allowed: {CLAIM_TYPES}")
        return value

    @validates("polarity")
    def _val_polarity(self, key, value):
        if value not in CLAIM_POLARITIES:
            raise ValueError(f"Invalid polarity '{value}'. Allowed: {CLAIM_POLARITIES}")
        return value

    @validates("verification_status")
    def _val_verification_status(self, key, value):
        if value not in CLAIM_VERIFICATION_STATUSES:
            raise ValueError(
                f"Invalid verification_status '{value}'. Allowed: {CLAIM_VERIFICATION_STATUSES}"
            )
        return value

    @validates("extraction_confidence", "analyst_assessed_reliability", "confidence_score")
    def _val_confidence(self, key, value):
        if value is None:
            return None
        fval = float(value)
        if not (0.0 <= fval <= 1.0):
            raise ValueError(f"{key} must be in [0.0, 1.0], got {value}")
        return fval

    @validates("claim_text", "source_field")
    def _val_non_empty(self, key, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key} must be a non-empty string.")
        return value.strip()


class ClaimExtractionObservation(Base):
    """Records every deterministic extractor version/run observation that produced or reproduced a claim."""

    __tablename__ = "claim_extraction_observations"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    case_id = Column(
        Integer,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    evidence_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    claim_id = Column(
        Integer,
        ForeignKey("evidence_claims.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    extractor_version = Column(String(64), nullable=False, index=True)
    extraction_method = Column(String(128), nullable=False)
    extraction_confidence = Column(Float, nullable=True)
    source_field = Column(String(128), nullable=False)
    source_location = Column(MutableDict.as_mutable(JSON), nullable=False, default=dict)
    observed_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    # Relationships
    claim = relationship(
        "EvidenceClaim",
        back_populates="extraction_observations",
        primaryjoin="EvidenceClaim.id == ClaimExtractionObservation.claim_id",
        foreign_keys=[claim_id],
    )

    __table_args__ = (
        CheckConstraint(
            "extraction_confidence IS NULL OR (extraction_confidence >= 0.0 AND extraction_confidence <= 1.0)",
            name="ck_obs_extraction_conf_bounds",
        ),
        ForeignKeyConstraint(
            ["claim_id", "case_id", "evidence_id"],
            ["evidence_claims.id", "evidence_claims.case_id", "evidence_claims.evidence_id"],
            ondelete="CASCADE",
            name="fk_obs_claim_same_case_ev",
        ),
        UniqueConstraint(
            "claim_id",
            "extractor_version",
            "extraction_method",
            name="uq_claim_obs_claim_version_method",
        ),
    )

    @validates("extraction_confidence")
    def _val_obs_conf(self, key, value):
        if value is None:
            return None
        fval = float(value)
        if not (0.0 <= fval <= 1.0):
            raise ValueError(f"extraction_confidence must be in [0.0, 1.0], got {value}")
        return fval


class EvidenceRelationship(Base):
    """Explicitly verified or candidate relationship linking two distinct EvidenceClaim items."""

    __tablename__ = "evidence_relationships"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    case_id = Column(
        Integer,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_claim_id = Column(
        Integer,
        ForeignKey("evidence_claims.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_claim_id = Column(
        Integer,
        ForeignKey("evidence_claims.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    canonical_claim_a_id = Column(Integer, nullable=False, index=True)
    canonical_claim_b_id = Column(Integer, nullable=False, index=True)

    # Justified denormalization for fast per-evidence relational indexing & case verification
    evidence_a_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    evidence_b_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    relationship_type = Column(String(64), nullable=False, index=True)
    link_status = Column(String(32), nullable=False, index=True)
    matching_rationale = Column(Text, nullable=False)
    supporting_signals = Column(JSON, nullable=False, default=dict)
    relationship_confidence = Column(Float, nullable=False, default=0.0)
    review_status = Column(String(32), nullable=False, default="UNREVIEWED", index=True)

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    # Relationships
    case = relationship(
        "Case",
        back_populates="evidence_relationships",
        primaryjoin="Case.id == EvidenceRelationship.case_id",
        foreign_keys=[case_id],
    )
    source_claim = relationship(
        "EvidenceClaim",
        primaryjoin="EvidenceClaim.id == EvidenceRelationship.source_claim_id",
        foreign_keys=[source_claim_id],
    )
    target_claim = relationship(
        "EvidenceClaim",
        primaryjoin="EvidenceClaim.id == EvidenceRelationship.target_claim_id",
        foreign_keys=[target_claim_id],
    )

    __table_args__ = (
        CheckConstraint("source_claim_id != target_claim_id", name="ck_rel_no_self_link"),
        CheckConstraint("canonical_claim_a_id < canonical_claim_b_id", name="ck_rel_canonical_order"),
        CheckConstraint(
            "canonical_claim_a_id = min(source_claim_id, target_claim_id) AND "
            "canonical_claim_b_id = max(source_claim_id, target_claim_id)",
            name="ck_rel_canonical_pair_matches_endpoints",
        ),
        CheckConstraint(
            "relationship_confidence >= 0.0 AND relationship_confidence <= 1.0",
            name="ck_rel_confidence_bounds",
        ),
        CheckConstraint(f"relationship_type IN {RELATIONSHIP_TYPES}", name="ck_rel_type_enum"),
        CheckConstraint(f"link_status IN {LINK_STATUSES}", name="ck_rel_link_status_enum"),
        CheckConstraint(f"review_status IN {RELATIONSHIP_REVIEW_STATUSES}", name="ck_rel_review_status_enum"),
        UniqueConstraint("id", "case_id", name="uq_rel_id_case"),
        ForeignKeyConstraint(
            ["source_claim_id", "case_id"],
            ["evidence_claims.id", "evidence_claims.case_id"],
            ondelete="CASCADE",
            name="fk_rel_source_claim_same_case",
        ),
        ForeignKeyConstraint(
            ["target_claim_id", "case_id"],
            ["evidence_claims.id", "evidence_claims.case_id"],
            ondelete="CASCADE",
            name="fk_rel_target_claim_same_case",
        ),
        ForeignKeyConstraint(
            ["canonical_claim_a_id", "case_id", "evidence_a_id"],
            ["evidence_claims.id", "evidence_claims.case_id", "evidence_claims.evidence_id"],
            ondelete="CASCADE",
            name="fk_rel_canon_a_same_case_ev",
        ),
        ForeignKeyConstraint(
            ["canonical_claim_b_id", "case_id", "evidence_b_id"],
            ["evidence_claims.id", "evidence_claims.case_id", "evidence_claims.evidence_id"],
            ondelete="CASCADE",
            name="fk_rel_canon_b_same_case_ev",
        ),
        UniqueConstraint(
            "case_id",
            "canonical_claim_a_id",
            "canonical_claim_b_id",
            "relationship_type",
            name="uq_relationship_unordered_pair",
        ),
    )

    @validates("relationship_type")
    def _val_rel_type(self, key, value):
        if value not in RELATIONSHIP_TYPES:
            raise ValueError(f"Invalid relationship_type '{value}'. Allowed: {RELATIONSHIP_TYPES}")
        return value

    @validates("link_status")
    def _val_link_status(self, key, value):
        if value not in LINK_STATUSES:
            raise ValueError(f"Invalid link_status '{value}'. Allowed: {LINK_STATUSES}")
        return value

    @validates("review_status")
    def _val_review_status(self, key, value):
        if value not in RELATIONSHIP_REVIEW_STATUSES:
            raise ValueError(f"Invalid review_status '{value}'. Allowed: {RELATIONSHIP_REVIEW_STATUSES}")
        return value

    @validates("relationship_confidence")
    def _val_rel_conf(self, key, value):
        if value is None or not (0.0 <= float(value) <= 1.0):
            raise ValueError(f"relationship_confidence must be in [0.0, 1.0], got {value}")
        return float(value)


class ConflictAssessment(Base):
    """Provenance-aware cross-modal conflict assessment (schema foundation for 2E.2+)."""

    __tablename__ = "conflict_assessments"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    case_id = Column(
        Integer,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    relationship_id = Column(
        Integer,
        ForeignKey("evidence_relationships.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    conflict_category = Column(String(64), nullable=False, index=True)
    is_conflict = Column(Boolean, nullable=False, default=True, index=True)
    severity = Column(String(16), nullable=False, default="MEDIUM", index=True)

    involved_evidence_ids = Column(JSON, nullable=False, default=list)
    involved_claim_ids = Column(JSON, nullable=False, default=list)

    detection_method = Column(String(128), nullable=False)
    model_or_rule_version = Column(String(100), nullable=False)

    supporting_observations = Column(JSON, nullable=False, default=list)
    contradicting_observations = Column(JSON, nullable=False, default=list)

    # Milestone 2E.2.3 structured conflict detection, suppression & versioning fields
    decision_state = Column(
        String(32),
        nullable=False,
        default="DETECTED",
        server_default="DETECTED",
        index=True,
    )
    suppression_reasons = Column(JSON, nullable=False, default=list, server_default="[]")
    observed_values = Column(JSON, nullable=False, default=dict, server_default="{}")
    expected_conditions = Column(JSON, nullable=False, default=dict, server_default="{}")
    supporting_claim_ids = Column(JSON, nullable=False, default=list, server_default="[]")
    contradicting_claim_ids = Column(JSON, nullable=False, default=list, server_default="[]")
    human_review_required = Column(Boolean, nullable=False, default=True, server_default=text("1"))
    is_current = Column(Boolean, nullable=False, default=True, server_default=text("1"), index=True)
    superseded_by_assessment_id = Column(
        Integer,
        ForeignKey("conflict_assessments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    evaluation_history = Column(JSON, nullable=False, default=list, server_default="[]")

    temporal_delta_seconds = Column(Float, nullable=True)
    combined_uncertainty_seconds = Column(Float, nullable=True)
    semantic_contradiction_score = Column(Float, nullable=True)
    retrieval_similarity_score = Column(Float, nullable=True)

    uncertainty_and_limitations = Column(Text, nullable=False)
    reasoning_trace = Column(JSON, nullable=False, default=dict)

    assessment_status = Column(String(48), nullable=False, default="OPEN", index=True)
    reviewer_decision = Column(String(48), nullable=True)
    reviewer_notes = Column(Text, nullable=True)
    review_history = Column(JSON, nullable=False, default=list)

    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    # Relationships
    case = relationship(
        "Case",
        back_populates="conflict_assessments",
        primaryjoin="Case.id == ConflictAssessment.case_id",
        foreign_keys=[case_id],
    )
    relationship = relationship(
        "EvidenceRelationship",
        primaryjoin="EvidenceRelationship.id == ConflictAssessment.relationship_id",
        foreign_keys=[relationship_id],
    )

    __table_args__ = (
        CheckConstraint(f"conflict_category IN {CONFLICT_CATEGORIES}", name="ck_conflict_cat_enum"),
        CheckConstraint(f"severity IN {CONFLICT_SEVERITIES}", name="ck_conflict_sev_enum"),
        CheckConstraint(f"decision_state IN {CONFLICT_DECISION_STATES}", name="ck_conflict_decision_enum"),
        CheckConstraint(f"assessment_status IN {ASSESSMENT_STATUSES}", name="ck_conflict_status_enum"),
        CheckConstraint(
            "(conflict_category = 'INSUFFICIENT_CORROBORATION' AND is_conflict = 0) OR "
            "(conflict_category != 'INSUFFICIENT_CORROBORATION' AND decision_state IN ('SUPPRESSED', 'INSUFFICIENT_INFORMATION') AND is_conflict = 0) OR "
            "(conflict_category != 'INSUFFICIENT_CORROBORATION' AND decision_state IN ('DETECTED', 'REQUIRES_REVIEW') AND is_conflict = 1)",
            name="ck_conflict_insufficient_not_counted",
        ),
        CheckConstraint(
            "superseded_by_assessment_id IS NULL OR superseded_by_assessment_id != id",
            name="ck_conflict_no_self_supersede",
        ),
        UniqueConstraint("id", "case_id", name="uq_conflict_id_case"),
        ForeignKeyConstraint(
            ["relationship_id", "case_id"],
            ["evidence_relationships.id", "evidence_relationships.case_id"],
            name="fk_conflict_rel_same_case",
        ),
        ForeignKeyConstraint(
            ["superseded_by_assessment_id", "case_id"],
            ["conflict_assessments.id", "conflict_assessments.case_id"],
            name="fk_conflict_superseded_same_case",
        ),
        Index(
            "ix_conflict_case_current_state_sev",
            "case_id",
            "is_current",
            "decision_state",
            "severity",
        ),
    )

    @validates("conflict_category")
    def _val_cat(self, key, value):
        if value not in CONFLICT_CATEGORIES:
            raise ValueError(f"Invalid conflict_category '{value}'. Allowed: {CONFLICT_CATEGORIES}")
        return value

    @validates("decision_state")
    def _val_decision_state(self, key, value):
        if value not in CONFLICT_DECISION_STATES:
            raise ValueError(
                f"Invalid decision_state '{value}'. Allowed: {CONFLICT_DECISION_STATES}"
            )
        return value

    @validates("severity")
    def _val_sev(self, key, value):
        if value not in CONFLICT_SEVERITIES:
            raise ValueError(f"Invalid severity '{value}'. Allowed: {CONFLICT_SEVERITIES}")
        return value

    @validates("assessment_status")
    def _val_status(self, key, value):
        if value not in ASSESSMENT_STATUSES:
            raise ValueError(f"Invalid assessment_status '{value}'. Allowed: {ASSESSMENT_STATUSES}")
        return value


class RelationshipCandidate(Base):
    """Screened candidate pair of EvidenceClaim records warranting relationship verification (Milestone 2E.2.1).

    This table strictly represents retrieval/screening signals only. It does NOT equate similarity
    or temporal proximity with a verified EvidenceRelationship or ConflictAssessment.
    """

    __tablename__ = "relationship_candidates"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    case_id = Column(
        Integer,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_claim_id = Column(
        Integer,
        ForeignKey("evidence_claims.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_claim_id = Column(
        Integer,
        ForeignKey("evidence_claims.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    canonical_claim_a_id = Column(Integer, nullable=False, index=True)
    canonical_claim_b_id = Column(Integer, nullable=False, index=True)

    evidence_a_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    evidence_b_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    candidate_category = Column(String(64), nullable=False, index=True)
    candidate_status = Column(String(32), nullable=False, default="PENDING_SCREENING", index=True)

    retrieval_signals = Column(JSON, nullable=False, default=list)
    similarity_scores = Column(JSON, nullable=False, default=dict)
    temporal_compatibility = Column(JSON, nullable=False, default=dict)
    priority_score = Column(Float, nullable=False, default=0.0)

    generation_method = Column(String(128), nullable=False)
    generator_version = Column(String(64), nullable=False)
    generated_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)

    selection_explanation = Column(Text, nullable=False)
    limitations_and_gaps = Column(JSON, nullable=False, default=list)

    case = relationship(
        "Case",
        back_populates="relationship_candidates",
        primaryjoin="Case.id == RelationshipCandidate.case_id",
        foreign_keys=[case_id],
    )
    source_claim = relationship(
        "EvidenceClaim",
        primaryjoin="EvidenceClaim.id == RelationshipCandidate.source_claim_id",
        foreign_keys=[source_claim_id],
    )
    target_claim = relationship(
        "EvidenceClaim",
        primaryjoin="EvidenceClaim.id == RelationshipCandidate.target_claim_id",
        foreign_keys=[target_claim_id],
    )

    __table_args__ = (
        CheckConstraint("source_claim_id != target_claim_id", name="ck_cand_no_self_pair"),
        CheckConstraint("canonical_claim_a_id < canonical_claim_b_id", name="ck_cand_canonical_order"),
        CheckConstraint(
            "canonical_claim_a_id = min(source_claim_id, target_claim_id) AND "
            "canonical_claim_b_id = max(source_claim_id, target_claim_id)",
            name="ck_cand_canonical_pair_matches_endpoints",
        ),
        CheckConstraint(
            "priority_score >= 0.0 AND priority_score <= 1.0",
            name="ck_cand_priority_bounds",
        ),
        CheckConstraint(f"candidate_category IN {CANDIDATE_CATEGORIES}", name="ck_cand_category_enum"),
        CheckConstraint(f"candidate_status IN {CANDIDATE_STATUSES}", name="ck_cand_status_enum"),
        UniqueConstraint("id", "case_id", name="uq_cand_id_case"),
        ForeignKeyConstraint(
            ["source_claim_id", "case_id"],
            ["evidence_claims.id", "evidence_claims.case_id"],
            ondelete="CASCADE",
            name="fk_cand_source_claim_same_case",
        ),
        ForeignKeyConstraint(
            ["target_claim_id", "case_id"],
            ["evidence_claims.id", "evidence_claims.case_id"],
            ondelete="CASCADE",
            name="fk_cand_target_claim_same_case",
        ),
        ForeignKeyConstraint(
            ["canonical_claim_a_id", "case_id", "evidence_a_id"],
            ["evidence_claims.id", "evidence_claims.case_id", "evidence_claims.evidence_id"],
            ondelete="CASCADE",
            name="fk_cand_canon_a_same_case_ev",
        ),
        ForeignKeyConstraint(
            ["canonical_claim_b_id", "case_id", "evidence_b_id"],
            ["evidence_claims.id", "evidence_claims.case_id", "evidence_claims.evidence_id"],
            ondelete="CASCADE",
            name="fk_cand_canon_b_same_case_ev",
        ),
        UniqueConstraint(
            "case_id",
            "canonical_claim_a_id",
            "canonical_claim_b_id",
            name="uq_rel_candidate_pair",
        ),
        Index(
            "ix_cand_case_status_priority",
            "case_id",
            "candidate_status",
            "priority_score",
        ),
    )

    @validates("candidate_category")
    def _val_cand_cat(self, key, value):
        if value not in CANDIDATE_CATEGORIES:
            raise ValueError(f"Invalid candidate_category '{value}'. Allowed: {CANDIDATE_CATEGORIES}")
        return value

    @validates("candidate_status")
    def _val_cand_status(self, key, value):
        if value not in CANDIDATE_STATUSES:
            raise ValueError(f"Invalid candidate_status '{value}'. Allowed: {CANDIDATE_STATUSES}")
        return value

    @validates("priority_score")
    def _val_cand_priority(self, key, value):
        if value is None or not (0.0 <= float(value) <= 1.0):
            raise ValueError(f"priority_score must be in [0.0, 1.0], got {value}")
        return float(value)


class RelationshipVerification(Base):
    """Immutable-history verification record for a candidate or claim pair (Milestone 2E.2.2).

    Records every deterministic verification evaluation (`VERIFIED`, `REJECTED`, `REQUIRES_REVIEW`,
    `INSUFFICIENT_INFORMATION`). Only `VERIFIED` outcomes create or link an `EvidenceRelationship`;
    non-verified evaluations preserve history and candidate records without polluting verified links.
    """

    __tablename__ = "relationship_verifications"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    case_id = Column(
        Integer,
        ForeignKey("cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    candidate_id = Column(
        Integer,
        ForeignKey("relationship_candidates.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    relationship_id = Column(
        Integer,
        ForeignKey("evidence_relationships.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_claim_id = Column(
        Integer,
        ForeignKey("evidence_claims.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_claim_id = Column(
        Integer,
        ForeignKey("evidence_claims.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    canonical_claim_a_id = Column(Integer, nullable=False, index=True)
    canonical_claim_b_id = Column(Integer, nullable=False, index=True)

    evidence_a_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    evidence_b_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    decision_status = Column(String(32), nullable=False, index=True)
    relationship_type = Column(String(64), nullable=True, index=True)
    proposed_relationship_type = Column(String(64), nullable=True)

    verification_signals = Column(JSON, nullable=False, default=dict)
    supporting_observations = Column(JSON, nullable=False, default=list)
    contradictory_observations = Column(JSON, nullable=False, default=list)
    missing_information = Column(JSON, nullable=False, default=list)

    decision_rationale = Column(Text, nullable=False)
    uncertainty_and_limitations = Column(Text, nullable=False)
    verification_method = Column(String(128), nullable=False)
    verification_version = Column(String(64), nullable=False)

    is_current = Column(Boolean, nullable=False, default=True, index=True)
    superseded_by_verification_id = Column(
        Integer,
        ForeignKey("relationship_verifications.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    analyst_decision_preserved = Column(Boolean, nullable=False, default=False)
    decided_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    case = relationship(
        "Case",
        back_populates="relationship_verifications",
        primaryjoin="Case.id == RelationshipVerification.case_id",
        foreign_keys=[case_id],
    )
    candidate = relationship(
        "RelationshipCandidate",
        primaryjoin="RelationshipCandidate.id == RelationshipVerification.candidate_id",
        foreign_keys=[candidate_id],
    )
    verified_relationship = relationship(
        "EvidenceRelationship",
        primaryjoin="EvidenceRelationship.id == RelationshipVerification.relationship_id",
        foreign_keys=[relationship_id],
    )
    source_claim = relationship(
        "EvidenceClaim",
        primaryjoin="EvidenceClaim.id == RelationshipVerification.source_claim_id",
        foreign_keys=[source_claim_id],
    )
    target_claim = relationship(
        "EvidenceClaim",
        primaryjoin="EvidenceClaim.id == RelationshipVerification.target_claim_id",
        foreign_keys=[target_claim_id],
    )

    __table_args__ = (
        CheckConstraint("source_claim_id != target_claim_id", name="ck_ver_no_self_pair"),
        CheckConstraint("canonical_claim_a_id < canonical_claim_b_id", name="ck_ver_canonical_order"),
        CheckConstraint(
            "canonical_claim_a_id = min(source_claim_id, target_claim_id) AND "
            "canonical_claim_b_id = max(source_claim_id, target_claim_id)",
            name="ck_ver_canonical_pair_matches_endpoints",
        ),
        CheckConstraint(f"decision_status IN {VERIFICATION_DECISION_STATUSES}", name="ck_ver_decision_enum"),
        CheckConstraint(
            f"relationship_type IS NULL OR relationship_type IN {RELATIONSHIP_TYPES}",
            name="ck_ver_rel_type_enum",
        ),
        CheckConstraint(
            f"proposed_relationship_type IS NULL OR proposed_relationship_type IN {RELATIONSHIP_TYPES}",
            name="ck_ver_prop_rel_type_enum",
        ),
        CheckConstraint(
            "(decision_status = 'VERIFIED' AND relationship_type IS NOT NULL) OR "
            "(decision_status != 'VERIFIED' AND relationship_type IS NULL)",
            name="ck_ver_verified_requires_type",
        ),
        CheckConstraint(
            "superseded_by_verification_id IS NULL OR superseded_by_verification_id != id",
            name="ck_ver_no_self_supersede",
        ),
        UniqueConstraint("id", "case_id", name="uq_ver_id_case"),
        ForeignKeyConstraint(
            ["source_claim_id", "case_id"],
            ["evidence_claims.id", "evidence_claims.case_id"],
            ondelete="CASCADE",
            name="fk_ver_source_claim_same_case",
        ),
        ForeignKeyConstraint(
            ["target_claim_id", "case_id"],
            ["evidence_claims.id", "evidence_claims.case_id"],
            ondelete="CASCADE",
            name="fk_ver_target_claim_same_case",
        ),
        ForeignKeyConstraint(
            ["canonical_claim_a_id", "case_id", "evidence_a_id"],
            ["evidence_claims.id", "evidence_claims.case_id", "evidence_claims.evidence_id"],
            ondelete="CASCADE",
            name="fk_ver_canon_a_same_case_ev",
        ),
        ForeignKeyConstraint(
            ["canonical_claim_b_id", "case_id", "evidence_b_id"],
            ["evidence_claims.id", "evidence_claims.case_id", "evidence_claims.evidence_id"],
            ondelete="CASCADE",
            name="fk_ver_canon_b_same_case_ev",
        ),
        ForeignKeyConstraint(
            ["candidate_id", "case_id"],
            ["relationship_candidates.id", "relationship_candidates.case_id"],
            name="fk_ver_cand_same_case",
        ),
        ForeignKeyConstraint(
            ["relationship_id", "case_id"],
            ["evidence_relationships.id", "evidence_relationships.case_id"],
            name="fk_ver_rel_same_case",
        ),
        ForeignKeyConstraint(
            ["superseded_by_verification_id", "case_id"],
            ["relationship_verifications.id", "relationship_verifications.case_id"],
            name="fk_ver_superseded_same_case",
        ),
        Index(
            "ix_ver_case_current_decision",
            "case_id",
            "is_current",
            "decision_status",
        ),
        Index(
            "ix_ver_case_pair_current",
            "case_id",
            "canonical_claim_a_id",
            "canonical_claim_b_id",
            "is_current",
        ),
    )

    @validates("decision_status")
    def _val_ver_decision(self, key, value):
        if value not in VERIFICATION_DECISION_STATUSES:
            raise ValueError(
                f"Invalid decision_status '{value}'. Allowed: {VERIFICATION_DECISION_STATUSES}"
            )
        return value

    @validates("relationship_type", "proposed_relationship_type")
    def _val_ver_rel_type(self, key, value):
        if value is None:
            return None
        if value not in RELATIONSHIP_TYPES:
            raise ValueError(f"Invalid {key} '{value}'. Allowed: {RELATIONSHIP_TYPES}")
        return value


# =============================================================================
# SQLAlchemy Before-Flush Referential & Case-Isolation Guards
# =============================================================================

@event.listens_for(EvidenceClaim, "before_insert")
@event.listens_for(EvidenceClaim, "before_update")
def _validate_claim_case_consistency(mapper, connection, target: EvidenceClaim) -> None:
    """Enforce that evidence_id and optional temporal_observation_id belong strictly to target.case_id."""
    from app.models.evidence import Evidence
    from app.models.temporal import TemporalObservation

    ev_table = Evidence.__table__
    ev_row = connection.execute(
        ev_table.select().with_only_columns(ev_table.c.case_id).where(ev_table.c.id == target.evidence_id)
    ).first()
    if not ev_row:
        raise ValueError(f"Evidence ID {target.evidence_id} does not exist.")
    if ev_row.case_id != target.case_id:
        raise ValueError(
            f"Case consistency violation: Evidence {target.evidence_id} belongs to case {ev_row.case_id}, "
            f"not case {target.case_id}."
        )

    if target.temporal_observation_id is not None:
        to_table = TemporalObservation.__table__
        to_row = connection.execute(
            to_table.select()
            .with_only_columns(to_table.c.case_id, to_table.c.evidence_id)
            .where(to_table.c.id == target.temporal_observation_id)
        ).first()
        if not to_row:
            raise ValueError(f"TemporalObservation ID {target.temporal_observation_id} does not exist.")
        if to_row.case_id != target.case_id or to_row.evidence_id != target.evidence_id:
            raise ValueError(
                f"TemporalObservation {target.temporal_observation_id} does not match "
                f"(case_id={target.case_id}, evidence_id={target.evidence_id})."
            )

    if target.superseded_by_claim_id is not None:
        if target.id is not None and target.superseded_by_claim_id == target.id:
            raise ValueError("A claim cannot supersede itself.")
        claim_table = EvidenceClaim.__table__
        sup_row = connection.execute(
            claim_table.select()
            .with_only_columns(claim_table.c.case_id, claim_table.c.evidence_id)
            .where(claim_table.c.id == target.superseded_by_claim_id)
        ).first()
        if (
            not sup_row
            or sup_row.case_id != target.case_id
            or sup_row.evidence_id != target.evidence_id
        ):
            raise ValueError(
                f"superseded_by_claim_id {target.superseded_by_claim_id} must belong to "
                f"(case_id={target.case_id}, evidence_id={target.evidence_id})."
            )


@event.listens_for(EvidenceRelationship, "before_insert")
@event.listens_for(EvidenceRelationship, "before_update")
def _validate_relationship_consistency(mapper, connection, target: EvidenceRelationship) -> None:
    """Enforce same-case claims, no self-links, and canonical unordered pair ordering."""
    if target.source_claim_id == target.target_claim_id:
        raise ValueError("Self-relationships are forbidden (source_claim_id == target_claim_id).")

    claim_table = EvidenceClaim.__table__
    rows = connection.execute(
        claim_table.select()
        .with_only_columns(claim_table.c.id, claim_table.c.case_id, claim_table.c.evidence_id)
        .where(claim_table.c.id.in_([target.source_claim_id, target.target_claim_id]))
    ).fetchall()
    by_id = {r.id: r for r in rows}

    src = by_id.get(target.source_claim_id)
    tgt = by_id.get(target.target_claim_id)
    if not src or not tgt:
        raise ValueError("Both source_claim_id and target_claim_id must reference existing EvidenceClaim rows.")
    if src.case_id != target.case_id or tgt.case_id != target.case_id:
        raise ValueError(
            f"Cross-case relationship forbidden: claims ({src.case_id}, {tgt.case_id}) != case {target.case_id}."
        )

    a_id = min(target.source_claim_id, target.target_claim_id)
    b_id = max(target.source_claim_id, target.target_claim_id)
    target.canonical_claim_a_id = a_id
    target.canonical_claim_b_id = b_id
    target.evidence_a_id = by_id[a_id].evidence_id
    target.evidence_b_id = by_id[b_id].evidence_id


@event.listens_for(RelationshipCandidate, "before_insert")
@event.listens_for(RelationshipCandidate, "before_update")
def _validate_candidate_consistency(mapper, connection, target: RelationshipCandidate) -> None:
    """Enforce same-case claims, no self-pairs, and canonical unordered pair ordering on candidates."""
    if target.source_claim_id == target.target_claim_id:
        raise ValueError("Self-candidates are forbidden (source_claim_id == target_claim_id).")

    claim_table = EvidenceClaim.__table__
    rows = connection.execute(
        claim_table.select()
        .with_only_columns(claim_table.c.id, claim_table.c.case_id, claim_table.c.evidence_id)
        .where(claim_table.c.id.in_([target.source_claim_id, target.target_claim_id]))
    ).fetchall()
    by_id = {r.id: r for r in rows}

    src = by_id.get(target.source_claim_id)
    tgt = by_id.get(target.target_claim_id)
    if not src or not tgt:
        raise ValueError("Both source_claim_id and target_claim_id must reference existing EvidenceClaim rows.")
    if src.case_id != target.case_id or tgt.case_id != target.case_id:
        raise ValueError(
            f"Cross-case candidate forbidden: claims ({src.case_id}, {tgt.case_id}) != case {target.case_id}."
        )

    a_id = min(target.source_claim_id, target.target_claim_id)
    b_id = max(target.source_claim_id, target.target_claim_id)
    target.canonical_claim_a_id = a_id
    target.canonical_claim_b_id = b_id
    target.evidence_a_id = by_id[a_id].evidence_id
    target.evidence_b_id = by_id[b_id].evidence_id


@event.listens_for(RelationshipVerification, "before_insert")
@event.listens_for(RelationshipVerification, "before_update")
def _validate_verification_consistency(mapper, connection, target: RelationshipVerification) -> None:
    """Enforce case isolation, canonical pair endpoints, and decision/type consistency."""
    if target.source_claim_id == target.target_claim_id:
        raise ValueError("Self-verifications are forbidden (source_claim_id == target_claim_id).")

    if target.decision_status == "VERIFIED" and not target.relationship_type:
        raise ValueError("VERIFIED decision must specify a valid relationship_type.")
    if target.decision_status != "VERIFIED" and target.relationship_type is not None:
        raise ValueError(
            f"Non-verified decision '{target.decision_status}' must leave relationship_type NULL."
        )

    claim_table = EvidenceClaim.__table__
    rows = connection.execute(
        claim_table.select()
        .with_only_columns(claim_table.c.id, claim_table.c.case_id, claim_table.c.evidence_id)
        .where(claim_table.c.id.in_([target.source_claim_id, target.target_claim_id]))
    ).fetchall()
    by_id = {r.id: r for r in rows}
    src = by_id.get(target.source_claim_id)
    tgt = by_id.get(target.target_claim_id)
    if not src or not tgt:
        raise ValueError("Both source_claim_id and target_claim_id must reference existing EvidenceClaim rows.")
    if src.case_id != target.case_id or tgt.case_id != target.case_id:
        raise ValueError(
            f"Cross-case verification forbidden: claims ({src.case_id}, {tgt.case_id}) != case {target.case_id}."
        )

    a_id = min(target.source_claim_id, target.target_claim_id)
    b_id = max(target.source_claim_id, target.target_claim_id)
    target.canonical_claim_a_id = a_id
    target.canonical_claim_b_id = b_id
    target.evidence_a_id = by_id[a_id].evidence_id
    target.evidence_b_id = by_id[b_id].evidence_id

    if target.candidate_id is not None:
        cand_table = RelationshipCandidate.__table__
        cand_row = connection.execute(
            cand_table.select()
            .with_only_columns(cand_table.c.case_id, cand_table.c.canonical_claim_a_id, cand_table.c.canonical_claim_b_id)
            .where(cand_table.c.id == target.candidate_id)
        ).first()
        if (
            not cand_row
            or cand_row.case_id != target.case_id
            or (cand_row.canonical_claim_a_id, cand_row.canonical_claim_b_id) != (a_id, b_id)
        ):
            raise ValueError(
                f"Candidate ID {target.candidate_id} does not match case {target.case_id} and pair ({a_id}, {b_id})."
            )

    if target.relationship_id is not None:
        rel_table = EvidenceRelationship.__table__
        rel_row = connection.execute(
            rel_table.select()
            .with_only_columns(rel_table.c.case_id, rel_table.c.canonical_claim_a_id, rel_table.c.canonical_claim_b_id)
            .where(rel_table.c.id == target.relationship_id)
        ).first()
        if (
            not rel_row
            or rel_row.case_id != target.case_id
            or (rel_row.canonical_claim_a_id, rel_row.canonical_claim_b_id) != (a_id, b_id)
        ):
            raise ValueError(
                f"Relationship ID {target.relationship_id} does not match case {target.case_id} and pair ({a_id}, {b_id})."
            )

    if target.superseded_by_verification_id is not None:
        if target.id is not None and target.superseded_by_verification_id == target.id:
            raise ValueError("A verification record cannot supersede itself.")
        ver_table = RelationshipVerification.__table__
        sup_row = connection.execute(
            ver_table.select().with_only_columns(ver_table.c.case_id).where(ver_table.c.id == target.superseded_by_verification_id)
        ).first()
        if not sup_row or sup_row.case_id != target.case_id:
            raise ValueError(
                f"superseded_by_verification_id {target.superseded_by_verification_id} does not belong to case {target.case_id}."
            )


@event.listens_for(ConflictAssessment, "before_insert")
@event.listens_for(ConflictAssessment, "before_update")
def _validate_conflict_assessment_consistency(mapper, connection, target: ConflictAssessment) -> None:
    """Enforce is_conflict consistency and case isolation on linked relationships/evidence/claims."""
    from app.models.evidence import Evidence

    if target.decision_state is None:
        target.decision_state = (
            "INSUFFICIENT_INFORMATION"
            if target.conflict_category == "INSUFFICIENT_CORROBORATION"
            else "DETECTED"
        )
    if target.decision_state not in CONFLICT_DECISION_STATES:
        raise ValueError(f"Invalid decision_state '{target.decision_state}'.")

    if target.conflict_category == "INSUFFICIENT_CORROBORATION":
        if target.is_conflict:
            raise ValueError("INSUFFICIENT_CORROBORATION must have is_conflict=False.")
    elif target.decision_state in ("SUPPRESSED", "INSUFFICIENT_INFORMATION"):
        if target.is_conflict:
            raise ValueError(f"decision_state='{target.decision_state}' must have is_conflict=False.")
    elif not target.is_conflict:
        raise ValueError(f"{target.conflict_category} must have is_conflict=True.")

    if target.superseded_by_assessment_id is not None:
        if target.id is not None and target.superseded_by_assessment_id == target.id:
            raise ValueError("A conflict assessment cannot supersede itself.")
        ca_table = ConflictAssessment.__table__
        sup_row = connection.execute(
            ca_table.select().with_only_columns(ca_table.c.case_id).where(ca_table.c.id == target.superseded_by_assessment_id)
        ).first()
        if not sup_row or sup_row.case_id != target.case_id:
            raise ValueError(
                f"superseded_by_assessment_id {target.superseded_by_assessment_id} does not belong to case {target.case_id}."
            )

    if target.relationship_id is not None:
        rel_table = EvidenceRelationship.__table__
        rel_row = connection.execute(
            rel_table.select().with_only_columns(rel_table.c.case_id).where(rel_table.c.id == target.relationship_id)
        ).first()
        if not rel_row or rel_row.case_id != target.case_id:
            raise ValueError(f"Relationship ID {target.relationship_id} not found in case {target.case_id}.")

    if target.involved_evidence_ids:
        ev_ids = list({int(eid) for eid in target.involved_evidence_ids})
        ev_table = Evidence.__table__
        matched = connection.execute(
            ev_table.select()
            .with_only_columns(ev_table.c.id)
            .where(ev_table.c.id.in_(ev_ids), ev_table.c.case_id == target.case_id)
        ).fetchall()
        if len(matched) != len(ev_ids):
            raise ValueError(f"involved_evidence_ids contains evidence outside case {target.case_id}.")

    if target.involved_claim_ids:
        c_ids = list({int(cid) for cid in target.involved_claim_ids})
        claim_table = EvidenceClaim.__table__
        matched = connection.execute(
            claim_table.select()
            .with_only_columns(claim_table.c.id)
            .where(claim_table.c.id.in_(c_ids), claim_table.c.case_id == target.case_id)
        ).fetchall()
        if len(matched) != len(c_ids):
            raise ValueError(f"involved_claim_ids contains claims outside case {target.case_id}.")


# =============================================================================
# SQLite Database-Level Hardening (Composite Indexes & BEFORE Triggers)
# =============================================================================

_SQLITE_GUARD_STATEMENTS = (
    # Composite unique indexes so existing SQLite tables match ORM composite FKs
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_evidence_id_case ON evidence(id, case_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_temporal_obs_id_case_ev ON temporal_observations(id, case_id, evidence_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_claim_id_case ON evidence_claims(id, case_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_claim_id_case_ev ON evidence_claims(id, case_id, evidence_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_rel_id_case ON evidence_relationships(id, case_id)",
    # EvidenceClaim DB-level case isolation on direct SQL INSERT/UPDATE
    """
    CREATE TRIGGER IF NOT EXISTS trg_claims_case_isolation_ins
    BEFORE INSERT ON evidence_claims
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: evidence_id does not belong to claim case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence WHERE id = NEW.evidence_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: temporal_observation_id does not belong to claim (case_id, evidence_id)')
        WHERE NEW.temporal_observation_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM temporal_observations
            WHERE id = NEW.temporal_observation_id
              AND case_id = NEW.case_id
              AND evidence_id = NEW.evidence_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: superseded_by_claim_id invalid, self-referential, cross-case, or different evidence')
        WHERE NEW.superseded_by_claim_id IS NOT NULL AND (
            NEW.superseded_by_claim_id = NEW.id OR NOT EXISTS (
                SELECT 1 FROM evidence_claims
                WHERE id = NEW.superseded_by_claim_id
                  AND case_id = NEW.case_id
                  AND evidence_id = NEW.evidence_id
            )
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_claims_case_isolation_upd
    BEFORE UPDATE ON evidence_claims
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: evidence_id does not belong to claim case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence WHERE id = NEW.evidence_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: temporal_observation_id does not belong to claim (case_id, evidence_id)')
        WHERE NEW.temporal_observation_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM temporal_observations
            WHERE id = NEW.temporal_observation_id
              AND case_id = NEW.case_id
              AND evidence_id = NEW.evidence_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: superseded_by_claim_id invalid, self-referential, cross-case, or different evidence')
        WHERE NEW.superseded_by_claim_id IS NOT NULL AND (
            NEW.superseded_by_claim_id = NEW.id OR NOT EXISTS (
                SELECT 1 FROM evidence_claims
                WHERE id = NEW.superseded_by_claim_id
                  AND case_id = NEW.case_id
                  AND evidence_id = NEW.evidence_id
            )
        );
    END
    """,
    # EvidenceRelationship DB-level canonical pair & same-case/same-evidence triggers
    """
    CREATE TRIGGER IF NOT EXISTS trg_rel_integrity_ins
    BEFORE INSERT ON evidence_relationships
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: Self-relationship forbidden')
        WHERE NEW.source_claim_id = NEW.target_claim_id;
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: Canonical pair mismatch with source/target claim IDs')
        WHERE NEW.canonical_claim_a_id != min(NEW.source_claim_id, NEW.target_claim_id)
           OR NEW.canonical_claim_b_id != max(NEW.source_claim_id, NEW.target_claim_id)
           OR NEW.canonical_claim_a_id >= NEW.canonical_claim_b_id;
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: source_claim_id does not belong to relationship case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims WHERE id = NEW.source_claim_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: target_claim_id does not belong to relationship case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims WHERE id = NEW.target_claim_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: canonical_claim_a_id/evidence_a_id mismatch or cross-case')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.canonical_claim_a_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_a_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: canonical_claim_b_id/evidence_b_id mismatch or cross-case')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.canonical_claim_b_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_b_id
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_rel_integrity_upd
    BEFORE UPDATE ON evidence_relationships
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: Self-relationship forbidden')
        WHERE NEW.source_claim_id = NEW.target_claim_id;
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: Canonical pair mismatch with source/target claim IDs')
        WHERE NEW.canonical_claim_a_id != min(NEW.source_claim_id, NEW.target_claim_id)
           OR NEW.canonical_claim_b_id != max(NEW.source_claim_id, NEW.target_claim_id)
           OR NEW.canonical_claim_a_id >= NEW.canonical_claim_b_id;
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: source_claim_id does not belong to relationship case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims WHERE id = NEW.source_claim_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: target_claim_id does not belong to relationship case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims WHERE id = NEW.target_claim_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: canonical_claim_a_id/evidence_a_id mismatch or cross-case')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.canonical_claim_a_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_a_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: canonical_claim_b_id/evidence_b_id mismatch or cross-case')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.canonical_claim_b_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_b_id
        );
    END
    """,
    # ConflictAssessment DB-level case isolation & is_conflict consistency
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_conflict_id_case ON conflict_assessments(id, case_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_conflict_active_rel_cat_rule ON conflict_assessments(case_id, relationship_id, conflict_category, detection_method, model_or_rule_version) WHERE relationship_id IS NOT NULL AND is_current = 1",
    """
    CREATE TRIGGER IF NOT EXISTS trg_conflict_integrity_ins
    BEFORE INSERT ON conflict_assessments
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: relationship_id does not belong to conflict case_id')
        WHERE NEW.relationship_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM evidence_relationships WHERE id = NEW.relationship_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: superseded_by_assessment_id does not belong to conflict case_id')
        WHERE NEW.superseded_by_assessment_id IS NOT NULL AND (
            NEW.superseded_by_assessment_id = NEW.id OR NOT EXISTS (
                SELECT 1 FROM conflict_assessments WHERE id = NEW.superseded_by_assessment_id AND case_id = NEW.case_id
            )
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: is_conflict inconsistent with conflict_category')
        WHERE (NEW.conflict_category = 'INSUFFICIENT_CORROBORATION' AND NEW.is_conflict != 0)
           OR (NEW.conflict_category != 'INSUFFICIENT_CORROBORATION' AND NEW.decision_state IN ('SUPPRESSED', 'INSUFFICIENT_INFORMATION') AND NEW.is_conflict != 0)
           OR (NEW.conflict_category != 'INSUFFICIENT_CORROBORATION' AND NEW.decision_state IN ('DETECTED', 'REQUIRES_REVIEW') AND NEW.is_conflict != 1);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_conflict_integrity_upd
    BEFORE UPDATE ON conflict_assessments
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: relationship_id does not belong to conflict case_id')
        WHERE NEW.relationship_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM evidence_relationships WHERE id = NEW.relationship_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: superseded_by_assessment_id does not belong to conflict case_id')
        WHERE NEW.superseded_by_assessment_id IS NOT NULL AND (
            NEW.superseded_by_assessment_id = NEW.id OR NOT EXISTS (
                SELECT 1 FROM conflict_assessments WHERE id = NEW.superseded_by_assessment_id AND case_id = NEW.case_id
            )
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: is_conflict inconsistent with conflict_category')
        WHERE (NEW.conflict_category = 'INSUFFICIENT_CORROBORATION' AND NEW.is_conflict != 0)
           OR (NEW.conflict_category != 'INSUFFICIENT_CORROBORATION' AND NEW.decision_state IN ('SUPPRESSED', 'INSUFFICIENT_INFORMATION') AND NEW.is_conflict != 0)
           OR (NEW.conflict_category != 'INSUFFICIENT_CORROBORATION' AND NEW.decision_state IN ('DETECTED', 'REQUIRES_REVIEW') AND NEW.is_conflict != 1);
    END
    """,
    # ClaimExtractionObservation DB-level case/evidence/claim isolation triggers
    """
    CREATE TRIGGER IF NOT EXISTS trg_obs_integrity_ins
    BEFORE INSERT ON claim_extraction_observations
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: claim_id does not match (case_id, evidence_id)')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.claim_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_id
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_obs_integrity_upd
    BEFORE UPDATE ON claim_extraction_observations
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: claim_id does not match (case_id, evidence_id)')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.claim_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_id
        );
    END
    """,
)


def migrate_legacy_evidence_claims_sqlite(engine) -> None:
    """Non-destructively migrate legacy pre-2E.1.2 evidence_claims tables on SQLite.

    Preserves all historical rows, primary keys, timestamps, and foreign-key links while:
    - Adding nullable extraction_confidence and analyst_assessed_reliability columns.
    - Converting deprecated confidence_score to nullable.
    - Preserving deprecated confidence_score verbatim while leaving BOTH extraction_confidence
      and analyst_assessed_reliability NULL (because historical 2E.1/2E.1.1 rows mixed defaults,
      heuristic literals, and human ratings without provenance distinguishing them).
    """
    if engine.dialect.name != "sqlite":
        return

    raw_conn = engine.raw_connection()
    try:
        cur = raw_conn.cursor()
        tbl = cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='evidence_claims'"
        ).fetchone()
        if not tbl:
            return

        cols_info = {
            row[1]: {"type": row[2], "notnull": row[3], "default": row[4]}
            for row in cur.execute("PRAGMA table_info(evidence_claims)").fetchall()
        }
        needs_migration = (
            "extraction_confidence" not in cols_info
            or "analyst_assessed_reliability" not in cols_info
            or cols_info.get("confidence_score", {}).get("notnull", 0) == 1
        )
        if not needs_migration:
            return

        has_is_sup = "is_superseded" in cols_info
        has_sup_id = "superseded_by_claim_id" in cols_info
        sup_expr = "COALESCE(is_superseded, 0)" if has_is_sup else "0"
        sup_id_expr = "superseded_by_claim_id" if has_sup_id else "NULL"

        cur.execute("PRAGMA foreign_keys=OFF")
        cur.execute("BEGIN")
        try:
            for trig in (
                "trg_claims_case_isolation_ins",
                "trg_claims_case_isolation_upd",
                "trg_rel_integrity_ins",
                "trg_rel_integrity_upd",
                "trg_obs_integrity_ins",
                "trg_obs_integrity_upd",
            ):
                cur.execute(f"DROP TRIGGER IF EXISTS {trig}")
            cur.execute(
                """
                CREATE TABLE evidence_claims_migrated (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
                    evidence_id INTEGER NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
                    temporal_observation_id INTEGER REFERENCES temporal_observations(id) ON DELETE SET NULL,
                    claim_origin VARCHAR(32) NOT NULL,
                    modality VARCHAR(50) NOT NULL,
                    claim_type VARCHAR(64) NOT NULL,
                    claim_text TEXT NOT NULL,
                    subject VARCHAR(255),
                    predicate VARCHAR(128),
                    object_value TEXT,
                    polarity VARCHAR(32) NOT NULL,
                    event_reference VARCHAR(255),
                    entities_json JSON NOT NULL,
                    temporal_start_utc DATETIME,
                    temporal_end_utc DATETIME,
                    temporal_uncertainty_seconds FLOAT,
                    source_field VARCHAR(128) NOT NULL,
                    source_location_key VARCHAR(128) NOT NULL,
                    source_location JSON NOT NULL,
                    extraction_method VARCHAR(128) NOT NULL,
                    extractor_version VARCHAR(64) NOT NULL,
                    extraction_confidence FLOAT,
                    analyst_assessed_reliability FLOAT,
                    confidence_score FLOAT,
                    verification_status VARCHAR(32) NOT NULL,
                    investigator_attribution VARCHAR(255),
                    is_superseded BOOLEAN NOT NULL DEFAULT 0,
                    superseded_by_claim_id INTEGER REFERENCES evidence_claims_migrated(id) ON DELETE SET NULL,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL,
                    CONSTRAINT ck_claim_extraction_conf_bounds CHECK (
                        extraction_confidence IS NULL OR (extraction_confidence >= 0.0 AND extraction_confidence <= 1.0)
                    ),
                    CONSTRAINT ck_claim_analyst_rel_bounds CHECK (
                        analyst_assessed_reliability IS NULL OR (analyst_assessed_reliability >= 0.0 AND analyst_assessed_reliability <= 1.0)
                    ),
                    CONSTRAINT ck_claim_confidence_bounds CHECK (
                        confidence_score IS NULL OR (confidence_score >= 0.0 AND confidence_score <= 1.0)
                    ),
                    CONSTRAINT ck_claim_origin_enum CHECK (claim_origin IN ('machine_extracted', 'investigator_entered')),
                    CONSTRAINT ck_claim_polarity_enum CHECK (polarity IN ('affirmative', 'negative', 'uncertain')),
                    CONSTRAINT ck_claim_verification_enum CHECK (
                        verification_status IN ('UNVERIFIED', 'VERIFIED_BY_ANALYST', 'DISPUTED', 'REJECTED')
                    ),
                    CONSTRAINT ck_claim_no_self_supersede CHECK (
                        superseded_by_claim_id IS NULL OR superseded_by_claim_id != id
                    ),
                    CONSTRAINT uq_claim_id_case UNIQUE (id, case_id),
                    CONSTRAINT uq_claim_id_case_ev UNIQUE (id, case_id, evidence_id),
                    CONSTRAINT fk_claim_evidence_same_case FOREIGN KEY (evidence_id, case_id)
                        REFERENCES evidence(id, case_id) ON DELETE CASCADE,
                    CONSTRAINT fk_claim_temporal_same_case_ev FOREIGN KEY (temporal_observation_id, case_id, evidence_id)
                        REFERENCES temporal_observations(id, case_id, evidence_id),
                    CONSTRAINT fk_claim_superseded_same_case_ev FOREIGN KEY (superseded_by_claim_id, case_id, evidence_id)
                        REFERENCES evidence_claims_migrated(id, case_id, evidence_id),
                    CONSTRAINT uq_evidence_claim_idempotent UNIQUE (
                        evidence_id, claim_origin, source_field, source_location_key, claim_type, claim_text
                    )
                )
                """
            )
            cur.execute(
                f"""
                INSERT INTO evidence_claims_migrated (
                    id, case_id, evidence_id, temporal_observation_id,
                    claim_origin, modality, claim_type, claim_text,
                    subject, predicate, object_value, polarity,
                    event_reference, entities_json,
                    temporal_start_utc, temporal_end_utc, temporal_uncertainty_seconds,
                    source_field, source_location_key, source_location,
                    extraction_method, extractor_version,
                    extraction_confidence, analyst_assessed_reliability, confidence_score,
                    verification_status, investigator_attribution,
                    is_superseded, superseded_by_claim_id,
                    created_at, updated_at
                )
                SELECT
                    id, case_id, evidence_id, temporal_observation_id,
                    claim_origin, modality, claim_type, claim_text,
                    subject, predicate, object_value, polarity,
                    event_reference, entities_json,
                    temporal_start_utc, temporal_end_utc, temporal_uncertainty_seconds,
                    source_field, source_location_key, source_location,
                    extraction_method, extractor_version,
                    NULL,
                    NULL,
                    confidence_score,
                    verification_status, investigator_attribution,
                    {sup_expr}, {sup_id_expr},
                    created_at, updated_at
                FROM evidence_claims
                """
            )
            cur.execute("DROP TABLE evidence_claims")
            cur.execute("ALTER TABLE evidence_claims_migrated RENAME TO evidence_claims")
            for idx_sql in (
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_evidence_id_case ON evidence(id, case_id)",
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_temporal_obs_id_case_ev ON temporal_observations(id, case_id, evidence_id)",
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_claim_id_case ON evidence_claims(id, case_id)",
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_claim_id_case_ev ON evidence_claims(id, case_id, evidence_id)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_id ON evidence_claims(id)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_case_id ON evidence_claims(case_id)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_evidence_id ON evidence_claims(evidence_id)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_temporal_observation_id ON evidence_claims(temporal_observation_id)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_claim_origin ON evidence_claims(claim_origin)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_modality ON evidence_claims(modality)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_claim_type ON evidence_claims(claim_type)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_subject ON evidence_claims(subject)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_event_reference ON evidence_claims(event_reference)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_source_field ON evidence_claims(source_field)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_verification_status ON evidence_claims(verification_status)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_is_superseded ON evidence_claims(is_superseded)",
                "CREATE INDEX IF NOT EXISTS ix_evidence_claims_superseded_by_claim_id ON evidence_claims(superseded_by_claim_id)",
            ):
                cur.execute(idx_sql)
            fk_issues = cur.execute("PRAGMA foreign_key_check").fetchall()
            if fk_issues:
                raise RuntimeError(f"Foreign key check failed during evidence_claims migration: {fk_issues}")
            raw_conn.commit()
        except Exception:
            raw_conn.rollback()
            raise
        finally:
            cur.execute("PRAGMA foreign_keys=ON")
    finally:
        raw_conn.close()


def migrate_legacy_conflict_assessments_sqlite(engine) -> None:
    """Safely migrate legacy SQLite conflict_assessments tables to the 2E.2.3 schema without data loss."""
    if engine.dialect.name != "sqlite":
        return

    raw_conn = engine.raw_connection()
    try:
        cur = raw_conn.cursor()
        tables = {
            row[0]
            for row in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "conflict_assessments" not in tables:
            return

        cols = {
            row[1]
            for row in cur.execute("PRAGMA table_info(conflict_assessments)").fetchall()
        }
        ddl_row = cur.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='conflict_assessments'"
        ).fetchone()
        table_sql = str(ddl_row[0] or "") if ddl_row else ""

        required_new_cols = {
            "decision_state",
            "suppression_reasons",
            "observed_values",
            "expected_conditions",
            "supporting_claim_ids",
            "contradicting_claim_ids",
            "human_review_required",
            "is_current",
            "superseded_by_assessment_id",
            "evaluation_history",
        }
        if required_new_cols.issubset(cols) and "'CRITICAL'" in table_sql and "SUPPRESSED" in table_sql:
            return

        cur.execute("PRAGMA foreign_keys=OFF")
        raw_conn.commit()
        cur.execute("BEGIN")
        try:
            for trig in ("trg_conflict_integrity_ins", "trg_conflict_integrity_upd"):
                cur.execute(f"DROP TRIGGER IF EXISTS {trig}")

            cur.execute("DROP TABLE IF EXISTS conflict_assessments_migrated")
            cur.execute(
                """
                CREATE TABLE conflict_assessments_migrated (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
                    relationship_id INTEGER REFERENCES evidence_relationships(id) ON DELETE SET NULL,
                    conflict_category VARCHAR(64) NOT NULL,
                    is_conflict BOOLEAN NOT NULL,
                    severity VARCHAR(16) NOT NULL,
                    involved_evidence_ids JSON NOT NULL,
                    involved_claim_ids JSON NOT NULL,
                    detection_method VARCHAR(128) NOT NULL,
                    model_or_rule_version VARCHAR(100) NOT NULL,
                    supporting_observations JSON NOT NULL,
                    contradicting_observations JSON NOT NULL,
                    decision_state VARCHAR(32) NOT NULL DEFAULT 'DETECTED',
                    suppression_reasons JSON NOT NULL DEFAULT '[]',
                    observed_values JSON NOT NULL DEFAULT '{}',
                    expected_conditions JSON NOT NULL DEFAULT '{}',
                    supporting_claim_ids JSON NOT NULL DEFAULT '[]',
                    contradicting_claim_ids JSON NOT NULL DEFAULT '[]',
                    human_review_required BOOLEAN NOT NULL DEFAULT 1,
                    is_current BOOLEAN NOT NULL DEFAULT 1,
                    superseded_by_assessment_id INTEGER REFERENCES conflict_assessments_migrated(id) ON DELETE SET NULL,
                    evaluation_history JSON NOT NULL DEFAULT '[]',
                    temporal_delta_seconds FLOAT,
                    combined_uncertainty_seconds FLOAT,
                    semantic_contradiction_score FLOAT,
                    retrieval_similarity_score FLOAT,
                    uncertainty_and_limitations TEXT NOT NULL,
                    reasoning_trace JSON NOT NULL,
                    assessment_status VARCHAR(48) NOT NULL,
                    reviewer_decision VARCHAR(48),
                    reviewer_notes TEXT,
                    review_history JSON NOT NULL,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL,
                    CONSTRAINT ck_conflict_cat_enum CHECK (
                        conflict_category IN ('TEMPORAL_INCONSISTENCY', 'SEMANTIC_CONTRADICTION', 'PROVENANCE_INCONSISTENCY', 'CROSS_MODAL_INCONSISTENCY', 'INSUFFICIENT_CORROBORATION')
                    ),
                    CONSTRAINT ck_conflict_sev_enum CHECK (
                        severity IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW', 'INFO')
                    ),
                    CONSTRAINT ck_conflict_decision_enum CHECK (
                        decision_state IN ('DETECTED', 'REQUIRES_REVIEW', 'SUPPRESSED', 'INSUFFICIENT_INFORMATION')
                    ),
                    CONSTRAINT ck_conflict_status_enum CHECK (
                        assessment_status IN ('OPEN', 'SUPPRESSED_INSUFFICIENT_CONTEXT', 'ACCEPTED', 'REJECTED', 'DEFERRED', 'INCONCLUSIVE')
                    ),
                    CONSTRAINT ck_conflict_insufficient_not_counted CHECK (
                        (conflict_category = 'INSUFFICIENT_CORROBORATION' AND is_conflict = 0) OR
                        (conflict_category != 'INSUFFICIENT_CORROBORATION' AND decision_state IN ('SUPPRESSED', 'INSUFFICIENT_INFORMATION') AND is_conflict = 0) OR
                        (conflict_category != 'INSUFFICIENT_CORROBORATION' AND decision_state IN ('DETECTED', 'REQUIRES_REVIEW') AND is_conflict = 1)
                    ),
                    CONSTRAINT ck_conflict_no_self_supersede CHECK (
                        superseded_by_assessment_id IS NULL OR superseded_by_assessment_id != id
                    ),
                    CONSTRAINT uq_conflict_id_case UNIQUE (id, case_id),
                    CONSTRAINT fk_conflict_rel_same_case FOREIGN KEY (relationship_id, case_id)
                        REFERENCES evidence_relationships(id, case_id),
                    CONSTRAINT fk_conflict_superseded_same_case FOREIGN KEY (superseded_by_assessment_id, case_id)
                        REFERENCES conflict_assessments_migrated(id, case_id)
                )
                """
            )

            decision_expr = (
                "decision_state"
                if "decision_state" in cols
                else (
                    "CASE "
                    "WHEN conflict_category = 'INSUFFICIENT_CORROBORATION' "
                    "OR assessment_status = 'SUPPRESSED_INSUFFICIENT_CONTEXT' THEN 'INSUFFICIENT_INFORMATION' "
                    "WHEN is_conflict = 0 THEN 'SUPPRESSED' "
                    "ELSE 'DETECTED' END"
                )
            )
            suppression_expr = "COALESCE(suppression_reasons, '[]')" if "suppression_reasons" in cols else "'[]'"
            observed_expr = "COALESCE(observed_values, '{}')" if "observed_values" in cols else "'{}'"
            expected_expr = "COALESCE(expected_conditions, '{}')" if "expected_conditions" in cols else "'{}'"
            supporting_claims_expr = "COALESCE(supporting_claim_ids, '[]')" if "supporting_claim_ids" in cols else "'[]'"
            contradicting_claims_expr = "COALESCE(contradicting_claim_ids, '[]')" if "contradicting_claim_ids" in cols else "'[]'"
            review_req_expr = (
                "COALESCE(human_review_required, 1)"
                if "human_review_required" in cols
                else "CASE WHEN assessment_status IN ('ACCEPTED', 'REJECTED', 'DEFERRED') THEN 0 ELSE 1 END"
            )
            is_current_expr = "COALESCE(is_current, 1)" if "is_current" in cols else "1"
            superseded_expr = "superseded_by_assessment_id" if "superseded_by_assessment_id" in cols else "NULL"
            eval_hist_expr = "COALESCE(evaluation_history, '[]')" if "evaluation_history" in cols else "'[]'"

            cur.execute(
                f"""
                INSERT INTO conflict_assessments_migrated (
                    id, case_id, relationship_id,
                    conflict_category, is_conflict, severity,
                    involved_evidence_ids, involved_claim_ids,
                    detection_method, model_or_rule_version,
                    supporting_observations, contradicting_observations,
                    decision_state, suppression_reasons, observed_values, expected_conditions,
                    supporting_claim_ids, contradicting_claim_ids,
                    human_review_required, is_current, superseded_by_assessment_id, evaluation_history,
                    temporal_delta_seconds, combined_uncertainty_seconds,
                    semantic_contradiction_score, retrieval_similarity_score,
                    uncertainty_and_limitations, reasoning_trace,
                    assessment_status, reviewer_decision, reviewer_notes, review_history,
                    created_at, updated_at
                )
                SELECT
                    id, case_id, relationship_id,
                    conflict_category, is_conflict, severity,
                    involved_evidence_ids, involved_claim_ids,
                    detection_method, model_or_rule_version,
                    supporting_observations, contradicting_observations,
                    {decision_expr}, {suppression_expr}, {observed_expr}, {expected_expr},
                    {supporting_claims_expr}, {contradicting_claims_expr},
                    {review_req_expr}, {is_current_expr}, {superseded_expr}, {eval_hist_expr},
                    temporal_delta_seconds, combined_uncertainty_seconds,
                    semantic_contradiction_score, retrieval_similarity_score,
                    uncertainty_and_limitations, reasoning_trace,
                    assessment_status, reviewer_decision, reviewer_notes, review_history,
                    created_at, updated_at
                FROM conflict_assessments
                """
            )
            cur.execute("DROP TABLE conflict_assessments")
            cur.execute("ALTER TABLE conflict_assessments_migrated RENAME TO conflict_assessments")
            for idx_sql in (
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_rel_id_case ON evidence_relationships(id, case_id)",
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_conflict_id_case ON conflict_assessments(id, case_id)",
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_conflict_active_rel_cat_rule ON conflict_assessments(case_id, relationship_id, conflict_category, detection_method, model_or_rule_version) WHERE relationship_id IS NOT NULL AND is_current = 1",
                "CREATE INDEX IF NOT EXISTS ix_conflict_assessments_id ON conflict_assessments(id)",
                "CREATE INDEX IF NOT EXISTS ix_conflict_assessments_case_id ON conflict_assessments(case_id)",
                "CREATE INDEX IF NOT EXISTS ix_conflict_assessments_relationship_id ON conflict_assessments(relationship_id)",
                "CREATE INDEX IF NOT EXISTS ix_conflict_assessments_conflict_category ON conflict_assessments(conflict_category)",
                "CREATE INDEX IF NOT EXISTS ix_conflict_assessments_is_conflict ON conflict_assessments(is_conflict)",
                "CREATE INDEX IF NOT EXISTS ix_conflict_assessments_severity ON conflict_assessments(severity)",
                "CREATE INDEX IF NOT EXISTS ix_conflict_assessments_decision_state ON conflict_assessments(decision_state)",
                "CREATE INDEX IF NOT EXISTS ix_conflict_assessments_is_current ON conflict_assessments(is_current)",
                "CREATE INDEX IF NOT EXISTS ix_conflict_assessments_superseded_by_assessment_id ON conflict_assessments(superseded_by_assessment_id)",
                "CREATE INDEX IF NOT EXISTS ix_conflict_assessments_assessment_status ON conflict_assessments(assessment_status)",
                "CREATE INDEX IF NOT EXISTS ix_conflict_case_current_state_sev ON conflict_assessments(case_id, is_current, decision_state, severity)",
            ):
                cur.execute(idx_sql)
            fk_issues = cur.execute("PRAGMA foreign_key_check").fetchall()
            if fk_issues:
                raise RuntimeError(f"Foreign key check failed during conflict_assessments migration: {fk_issues}")
            raw_conn.commit()
        except Exception:
            raw_conn.rollback()
            raise
        finally:
            cur.execute("PRAGMA foreign_keys=ON")
    finally:
        raw_conn.close()


_CANDIDATE_SQLITE_GUARD_STATEMENTS = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_cand_id_case ON relationship_candidates(id, case_id)",
    """
    CREATE TRIGGER IF NOT EXISTS trg_cand_integrity_ins
    BEFORE INSERT ON relationship_candidates
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: Self-candidate forbidden')
        WHERE NEW.source_claim_id = NEW.target_claim_id;
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: Candidate canonical pair mismatch with source/target claim IDs')
        WHERE NEW.canonical_claim_a_id != min(NEW.source_claim_id, NEW.target_claim_id)
           OR NEW.canonical_claim_b_id != max(NEW.source_claim_id, NEW.target_claim_id)
           OR NEW.canonical_claim_a_id >= NEW.canonical_claim_b_id;
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: candidate source_claim_id does not belong to case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims WHERE id = NEW.source_claim_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: candidate target_claim_id does not belong to case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims WHERE id = NEW.target_claim_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: candidate canonical_claim_a_id/evidence_a_id mismatch or cross-case')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.canonical_claim_a_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_a_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: candidate canonical_claim_b_id/evidence_b_id mismatch or cross-case')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.canonical_claim_b_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_b_id
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_cand_integrity_upd
    BEFORE UPDATE ON relationship_candidates
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: Self-candidate forbidden')
        WHERE NEW.source_claim_id = NEW.target_claim_id;
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: Candidate canonical pair mismatch with source/target claim IDs')
        WHERE NEW.canonical_claim_a_id != min(NEW.source_claim_id, NEW.target_claim_id)
           OR NEW.canonical_claim_b_id != max(NEW.source_claim_id, NEW.target_claim_id)
           OR NEW.canonical_claim_a_id >= NEW.canonical_claim_b_id;
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: candidate source_claim_id does not belong to case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims WHERE id = NEW.source_claim_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: candidate target_claim_id does not belong to case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims WHERE id = NEW.target_claim_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: candidate canonical_claim_a_id/evidence_a_id mismatch or cross-case')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.canonical_claim_a_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_a_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: candidate canonical_claim_b_id/evidence_b_id mismatch or cross-case')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.canonical_claim_b_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_b_id
        );
    END
    """,
)


_VERIFICATION_SQLITE_GUARD_STATEMENTS = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_ver_id_case ON relationship_verifications(id, case_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_ver_one_current_per_pair ON relationship_verifications(case_id, canonical_claim_a_id, canonical_claim_b_id) WHERE is_current = 1",
    """
    CREATE TRIGGER IF NOT EXISTS trg_ver_integrity_ins
    BEFORE INSERT ON relationship_verifications
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: Self-verification forbidden')
        WHERE NEW.source_claim_id = NEW.target_claim_id;
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: Verification canonical pair mismatch with source/target claim IDs')
        WHERE NEW.canonical_claim_a_id != min(NEW.source_claim_id, NEW.target_claim_id)
           OR NEW.canonical_claim_b_id != max(NEW.source_claim_id, NEW.target_claim_id)
           OR NEW.canonical_claim_a_id >= NEW.canonical_claim_b_id;
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: decision_status/relationship_type invariant violated')
        WHERE (NEW.decision_status = 'VERIFIED' AND NEW.relationship_type IS NULL)
           OR (NEW.decision_status != 'VERIFIED' AND NEW.relationship_type IS NOT NULL);
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: verification source_claim_id does not belong to case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims WHERE id = NEW.source_claim_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: verification target_claim_id does not belong to case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims WHERE id = NEW.target_claim_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: verification canonical_claim_a_id/evidence_a_id mismatch or cross-case')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.canonical_claim_a_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_a_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: verification canonical_claim_b_id/evidence_b_id mismatch or cross-case')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.canonical_claim_b_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_b_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: verification candidate_id mismatch or cross-case')
        WHERE NEW.candidate_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM relationship_candidates
            WHERE id = NEW.candidate_id
              AND case_id = NEW.case_id
              AND canonical_claim_a_id = NEW.canonical_claim_a_id
              AND canonical_claim_b_id = NEW.canonical_claim_b_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: verification relationship_id mismatch or cross-case')
        WHERE NEW.relationship_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM evidence_relationships
            WHERE id = NEW.relationship_id
              AND case_id = NEW.case_id
              AND canonical_claim_a_id = NEW.canonical_claim_a_id
              AND canonical_claim_b_id = NEW.canonical_claim_b_id
        );
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_ver_integrity_upd
    BEFORE UPDATE ON relationship_verifications
    FOR EACH ROW
    BEGIN
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: Self-verification forbidden')
        WHERE NEW.source_claim_id = NEW.target_claim_id;
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: Verification canonical pair mismatch with source/target claim IDs')
        WHERE NEW.canonical_claim_a_id != min(NEW.source_claim_id, NEW.target_claim_id)
           OR NEW.canonical_claim_b_id != max(NEW.source_claim_id, NEW.target_claim_id)
           OR NEW.canonical_claim_a_id >= NEW.canonical_claim_b_id;
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: decision_status/relationship_type invariant violated')
        WHERE (NEW.decision_status = 'VERIFIED' AND NEW.relationship_type IS NULL)
           OR (NEW.decision_status != 'VERIFIED' AND NEW.relationship_type IS NOT NULL);
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: verification source_claim_id does not belong to case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims WHERE id = NEW.source_claim_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: verification target_claim_id does not belong to case_id')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims WHERE id = NEW.target_claim_id AND case_id = NEW.case_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: verification canonical_claim_a_id/evidence_a_id mismatch or cross-case')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.canonical_claim_a_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_a_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: verification canonical_claim_b_id/evidence_b_id mismatch or cross-case')
        WHERE NOT EXISTS (
            SELECT 1 FROM evidence_claims
            WHERE id = NEW.canonical_claim_b_id AND case_id = NEW.case_id AND evidence_id = NEW.evidence_b_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: verification candidate_id mismatch or cross-case')
        WHERE NEW.candidate_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM relationship_candidates
            WHERE id = NEW.candidate_id
              AND case_id = NEW.case_id
              AND canonical_claim_a_id = NEW.canonical_claim_a_id
              AND canonical_claim_b_id = NEW.canonical_claim_b_id
        );
        SELECT RAISE(ABORT, 'DB_CONSTRAINT: verification relationship_id mismatch or cross-case')
        WHERE NEW.relationship_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM evidence_relationships
            WHERE id = NEW.relationship_id
              AND case_id = NEW.case_id
              AND canonical_claim_a_id = NEW.canonical_claim_a_id
              AND canonical_claim_b_id = NEW.canonical_claim_b_id
        );
    END
    """,
)


def install_sqlite_conflict_guards(connection) -> None:
    """Idempotently apply SQLite composite indexes and DB-level triggers when all conflict tables exist."""
    if connection.dialect.name != "sqlite":
        return

    existing_tables = {
        row[0]
        for row in connection.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'")
        ).fetchall()
    }
    required = {
        "evidence",
        "temporal_observations",
        "evidence_claims",
        "claim_extraction_observations",
        "evidence_relationships",
        "conflict_assessments",
    }
    if not required.issubset(existing_tables):
        return

    # Refresh triggers cleanly so existing already-migrated DBs receive updated trigger logic
    for trig in (
        "trg_claims_case_isolation_ins",
        "trg_claims_case_isolation_upd",
        "trg_rel_integrity_ins",
        "trg_rel_integrity_upd",
        "trg_conflict_integrity_ins",
        "trg_conflict_integrity_upd",
        "trg_obs_integrity_ins",
        "trg_obs_integrity_upd",
    ):
        connection.execute(text(f"DROP TRIGGER IF EXISTS {trig}"))

    for stmt in _SQLITE_GUARD_STATEMENTS:
        connection.execute(text(stmt))

    if "relationship_candidates" in existing_tables:
        for trig in ("trg_cand_integrity_ins", "trg_cand_integrity_upd"):
            connection.execute(text(f"DROP TRIGGER IF EXISTS {trig}"))
        for stmt in _CANDIDATE_SQLITE_GUARD_STATEMENTS:
            connection.execute(text(stmt))

    if "relationship_verifications" in existing_tables:
        for trig in ("trg_ver_integrity_ins", "trg_ver_integrity_upd"):
            connection.execute(text(f"DROP TRIGGER IF EXISTS {trig}"))
        for stmt in _VERIFICATION_SQLITE_GUARD_STATEMENTS:
            connection.execute(text(stmt))


@event.listens_for(ClaimExtractionObservation.__table__, "after_create")
@event.listens_for(ConflictAssessment.__table__, "after_create")
@event.listens_for(RelationshipCandidate.__table__, "after_create")
@event.listens_for(RelationshipVerification.__table__, "after_create")
def _on_conflict_tables_created(target, connection, **kw) -> None:
    """Install SQLite DB-level triggers automatically once conflict tables are created."""
    install_sqlite_conflict_guards(connection)
