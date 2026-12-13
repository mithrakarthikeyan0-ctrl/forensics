"""Modular text semantic embedding service using pretrained Sentence Transformers.

Features:
- Lazy singleton loading of all-MiniLM-L6-v2.
- CPU execution by default.
- 384-dimensional normalized vector generation.
- Batch processing for chunk collections.
- Safe handling of empty or blank text inputs.
- NumPy-based cosine similarity vector computation.
"""

import logging
import os
from typing import Any, List, Optional, Union
import numpy as np

# Suppress benign Windows symlink cache warnings in non-developer mode
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

logger = logging.getLogger(__name__)

DEFAULT_MODEL_NAME: str = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_MODEL_REVISION: str = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
DEFAULT_EMBEDDING_DIM: int = 384


class TextEmbeddingService:
    """Service for generating normalized dense semantic embeddings from text chunks."""

    _instance: Optional["TextEmbeddingService"] = None

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL_NAME,
        model_revision: str = DEFAULT_MODEL_REVISION,
        device: str = "cpu",
    ):
        if not model_revision or not model_revision.strip():
            raise ValueError(
                "model_revision must be explicitly provided and non-empty."
            )
        self.model_name = model_name
        self.model_revision = model_revision
        self.device = device
        self.dimension = DEFAULT_EMBEDDING_DIM
        self._model: Any = None
        self._loading_error: Optional[str] = None

    @classmethod
    def get_instance(
        cls,
        model_name: str = DEFAULT_MODEL_NAME,
        model_revision: str = DEFAULT_MODEL_REVISION,
        device: str = "cpu",
    ) -> "TextEmbeddingService":
        """Get or initialize the shared singleton embedding service instance."""
        if (
            cls._instance is None
            or cls._instance.model_name != model_name
            or cls._instance.model_revision != model_revision
        ):
            cls._instance = cls(
                model_name=model_name,
                model_revision=model_revision,
                device=device,
            )
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Reset singleton instance (used primarily in tests)."""
        cls._instance = None

    def is_loaded(self) -> bool:
        """Check whether the underlying transformer model has been initialized into memory."""
        return self._model is not None

    def get_model(self) -> Any:
        """Lazily load the SentenceTransformer model on demand."""
        if self._model is not None:
            return self._model

        if self._loading_error:
            raise RuntimeError(
                f"Embedding model '{self.model_name}' previously failed to load: {self._loading_error}"
            )

        logger.info(
            f"Loading embedding model '{self.model_name}' on device '{self.device}'..."
        )
        try:
            from sentence_transformers import SentenceTransformer

            # Attempt loading from local cache first to avoid HTTP Hub check latency
            try:
                self._model = SentenceTransformer(
                    self.model_name,
                    device=self.device,
                    revision=self.model_revision,
                    local_files_only=True,
                )
            except Exception:
                # Fallback to standard download if not yet cached
                self._model = SentenceTransformer(
                    self.model_name,
                    device=self.device,
                    revision=self.model_revision,
                )

            # Verify dimension from model definition if available
            if hasattr(self._model, "get_embedding_dimension"):
                self.dimension = self._model.get_embedding_dimension()
            elif hasattr(self._model, "get_sentence_embedding_dimension"):
                self.dimension = self._model.get_sentence_embedding_dimension()
            return self._model
        except Exception as e:
            self._loading_error = str(e)
            logger.error(
                f"Failed to load embedding model '{self.model_name}': {e}",
                exc_info=True,
            )
            raise RuntimeError(
                f"Failed to load embedding model '{self.model_name}' "
                f"(revision '{self.model_revision}'): {e}"
            ) from e

    def set_mock_model(self, mock_model: Any, dimension: int = DEFAULT_EMBEDDING_DIM) -> None:
        """Inject a mock model for fast isolated unit testing."""
        self._model = mock_model
        self.dimension = dimension
        self._loading_error = None

    def encode_texts(
        self,
        texts: List[str],
        batch_size: int = 16,
        normalize: bool = True,
    ) -> np.ndarray:
        """Generate normalized 384-dimensional embeddings for a batch of strings.

        Args:
            texts: List of text strings to encode.
            batch_size: Batch size for model inference.
            normalize: If True, vectors are L2-normalized so that ||v||_2 = 1.0.

        Returns:
            np.ndarray of shape (len(texts), 384) with dtype float32.
        """
        if not texts:
            return np.empty((0, self.dimension), dtype=np.float32)

        # Handle empty/whitespace-only texts safely by substituting single space to avoid tokenizer crashes
        clean_texts = [t if (t and t.strip()) else " " for t in texts]

        model = self.get_model()

        try:
            embeddings = model.encode(
                clean_texts,
                batch_size=batch_size,
                normalize_embeddings=normalize,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        except Exception as e:
            logger.error(f"Error encoding texts with model '{self.model_name}': {e}", exc_info=True)
            raise RuntimeError(f"Text encoding failure: {e}") from e

        # Ensure float32 numpy array
        emb_arr = np.asarray(embeddings, dtype=np.float32)

        # If 1D (e.g. single text encoded without batch dimension), reshape to 2D (1, dim)
        if emb_arr.ndim == 1:
            emb_arr = emb_arr.reshape(1, -1)

        # Explicit L2 normalization verification
        if normalize and emb_arr.shape[0] > 0:
            norms = np.linalg.norm(emb_arr, axis=1, keepdims=True)
            norms[norms == 0] = 1e-12
            emb_arr = emb_arr / norms

        return emb_arr


def compute_cosine_similarity(
    query_vec: np.ndarray,
    doc_vecs: np.ndarray,
) -> np.ndarray:
    """Compute cosine similarity scores between a single query vector and a matrix of document vectors.

    Args:
        query_vec: 1D array of shape (dim,) or 2D of shape (1, dim).
        doc_vecs: 2D array of shape (N, dim).

    Returns:
        1D array of shape (N,) with cosine similarity scores in range [-1.0, 1.0].
    """
    if doc_vecs.size == 0 or query_vec.size == 0:
        return np.array([], dtype=np.float32)

    # Ensure 1D query vector
    q = query_vec.flatten().astype(np.float32)
    # Ensure 2D doc matrix
    D = doc_vecs.astype(np.float32)
    if D.ndim == 1:
        D = D.reshape(1, -1)

    # Validate matching dimensions
    if q.shape[0] != D.shape[1]:
        raise ValueError(
            f"Embedding space mismatch: query dimension ({q.shape[0]}) does not match "
            f"document vector dimension ({D.shape[1]})."
        )

    # Compute dot products
    dot_products = np.dot(D, q)

    # Compute norms
    norm_q = np.linalg.norm(q)
    norm_D = np.linalg.norm(D, axis=1)

    denom = norm_D * norm_q
    denom[denom == 0] = 1e-12

    similarities = dot_products / denom
    # Clip to valid mathematical bounds [-1.0, 1.0] to guard against floating-point epsilon
    return np.clip(similarities, -1.0, 1.0)
