"""SQLAlchemy model for storing dense multimodal and text semantic embeddings."""

from datetime import datetime, timezone
from typing import Any, List, Union
import numpy as np
from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.core.database import Base


def utc_now():
    return datetime.now(timezone.utc)


class EvidenceEmbedding(Base):
    """Dense semantic vector embedding for a granular evidence chunk."""

    __tablename__ = "evidence_embeddings"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    evidence_id = Column(
        Integer,
        ForeignKey("evidence.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chunk_index = Column(Integer, nullable=False, index=True)
    modality = Column(String(50), nullable=False, default="document", index=True)
    model_name = Column(String(100), nullable=False, index=True)
    model_version = Column(String(50), nullable=False, default="main")
    embedding_dimension = Column(Integer, nullable=False, default=384)
    embedding_vector = Column(LargeBinary, nullable=False)
    chunk_text = Column(Text, nullable=True)
    processing_status = Column(
        String(50), nullable=False, default="completed", index=True
    )
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)

    # Relationship back to Evidence
    evidence = relationship("Evidence", back_populates="embeddings")

    # Enforce uniqueness per chunk and model version to prevent duplicate embeddings
    __table_args__ = (
        UniqueConstraint(
            "evidence_id",
            "chunk_index",
            "model_name",
            "model_version",
            name="uq_evidence_chunk_model_version",
        ),
    )

    @property
    def vector(self) -> np.ndarray:
        """Decode stored float32 binary BLOB into a 1D NumPy array."""
        if not self.embedding_vector:
            return np.array([], dtype=np.float32)
        return np.frombuffer(self.embedding_vector, dtype=np.float32)

    def set_vector(self, arr: Union[np.ndarray, List[float]]) -> None:
        """Encode float32 array or list of floats into binary BLOB."""
        if isinstance(arr, list):
            np_arr = np.array(arr, dtype=np.float32)
        elif isinstance(arr, np.ndarray):
            np_arr = arr.astype(np.float32)
        else:
            raise TypeError(f"Unsupported vector type: {type(arr)}")

        self.embedding_vector = np_arr.tobytes()
        self.embedding_dimension = int(np_arr.shape[0])

    def __repr__(self) -> str:
        return (
            f"<EvidenceEmbedding(id={self.id}, evidence_id={self.evidence_id}, "
            f"chunk={self.chunk_index}, model='{self.model_name}', dim={self.embedding_dimension})>"
        )
