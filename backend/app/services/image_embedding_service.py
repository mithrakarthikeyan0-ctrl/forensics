"""Modular image semantic embedding service using pretrained CLIP (openai/clip-vit-base-patch32).

Features:
- Lazy singleton loading of CLIPModel and CLIPProcessor with pinned immutable revision.
- CPU inference by default.
- Strict validation of JPEG, PNG, and WEBP images without modifying original evidence files.
- Safe RGB conversion, EXIF-aware orientation, and official CLIP preprocessing.
- Shared multimodal 512-dimensional vector space for both image and text encoding.
- L2 unit normalization and float32 precision.
"""

import logging
import os
from pathlib import Path
from typing import Any, List, Optional, Tuple, Union
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from app.services.embedding_service import compute_cosine_similarity

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

logger = logging.getLogger(__name__)

DEFAULT_CLIP_MODEL_NAME: str = "openai/clip-vit-base-patch32"
DEFAULT_CLIP_MODEL_REVISION: str = "3d74acf9a28c67741b2f4f2ea7635f0aaf6f0268"
DEFAULT_CLIP_EMBEDDING_DIM: int = 512

SUPPORTED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
SUPPORTED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


def _extract_feature_tensor(model_output: Any) -> Any:
    """Normalize Hugging Face Transformers CLIP feature outputs across v4 and v5 APIs.

    In transformers 5.x, get_image_features / get_text_features return
    BaseModelOutputWithPooling whose `pooler_output` holds the projected 512-dim tensor.
    Older versions or mock models may return a Tensor or ndarray directly.
    """
    if hasattr(model_output, "pooler_output") and model_output.pooler_output is not None:
        return model_output.pooler_output
    if hasattr(model_output, "image_embeds") and model_output.image_embeds is not None:
        return model_output.image_embeds
    if hasattr(model_output, "text_embeds") and model_output.text_embeds is not None:
        return model_output.text_embeds
    return model_output


def validate_and_load_rgb_image(image_path: Union[str, Path]) -> Image.Image:
    """Safely validate and decode a forensic image file into an RGB PIL Image (read-only).

    Args:
        image_path: Path to an existing JPEG, PNG, or WEBP evidence image.

    Returns:
        Decoded PIL Image in RGB color mode.

    Raises:
        FileNotFoundError: If the file does not exist on disk.
        ValueError: If the file is empty, unsupported, malformed, or corrupted.
    """
    path = Path(image_path)
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Image file not found: {path}")

    if path.stat().st_size == 0:
        raise ValueError(f"Image file is empty (0 bytes): {path.name}")

    # Pass 1: Verify container format and structural integrity without mutating source bytes
    try:
        with Image.open(path) as probe_img:
            detected_format = (probe_img.format or "").upper()
            if detected_format not in SUPPORTED_IMAGE_FORMATS:
                raise ValueError(
                    f"Unsupported image format '{detected_format or 'UNKNOWN'}' for '{path.name}'. "
                    f"Supported formats: JPEG, PNG, WEBP."
                )
            probe_img.verify()
    except ValueError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as e:
        raise ValueError(f"Corrupted or unreadable image file '{path.name}': {e}") from e
    except Exception as e:
        raise ValueError(f"Failed to validate image '{path.name}': {e}") from e

    # Pass 2: Fully decode pixel buffer into RGB
    try:
        with Image.open(path) as img:
            img.load()
            try:
                img = ImageOps.exif_transpose(img)
            except Exception:
                # Preserve pixel decoding even if EXIF orientation tags are malformed
                pass
            rgb_img = img.convert("RGB")
            rgb_img.load()
            return rgb_img
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as e:
        raise ValueError(f"Corrupted image payload in '{path.name}': {e}") from e
    except Exception as e:
        raise ValueError(f"Failed to decode image '{path.name}' to RGB: {e}") from e


class ImageEmbeddingService:
    """Service for generating L2-normalized float32 CLIP embeddings for images and text queries."""

    _instance: Optional["ImageEmbeddingService"] = None

    def __init__(
        self,
        model_name: str = DEFAULT_CLIP_MODEL_NAME,
        model_revision: str = DEFAULT_CLIP_MODEL_REVISION,
        device: str = "cpu",
    ):
        if not model_revision or not model_revision.strip():
            raise ValueError("model_revision must be explicitly provided and non-empty.")
        self.model_name = model_name
        self.model_revision = model_revision
        self.device = device
        self.dimension = DEFAULT_CLIP_EMBEDDING_DIM
        self._model: Any = None
        self._processor: Any = None
        self._loading_error: Optional[str] = None

    @classmethod
    def get_instance(
        cls,
        model_name: str = DEFAULT_CLIP_MODEL_NAME,
        model_revision: str = DEFAULT_CLIP_MODEL_REVISION,
        device: str = "cpu",
    ) -> "ImageEmbeddingService":
        """Get or initialize the shared singleton CLIP embedding service instance."""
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
        """Check whether both CLIPModel and CLIPProcessor are loaded in memory."""
        return self._model is not None and self._processor is not None

    def set_mock_model(
        self,
        mock_model: Any,
        mock_processor: Any,
        dimension: int = DEFAULT_CLIP_EMBEDDING_DIM,
    ) -> None:
        """Inject mock CLIP model and processor for fast isolated unit tests."""
        self._model = mock_model
        self._processor = mock_processor
        self.dimension = dimension
        self._loading_error = None

    def get_model_and_processor(self) -> Tuple[Any, Any]:
        """Lazily load the pinned CLIPModel and CLIPProcessor on demand."""
        if self._model is not None and self._processor is not None:
            return self._model, self._processor

        if self._loading_error:
            raise RuntimeError(
                f"CLIP model '{self.model_name}' (revision '{self.model_revision}') "
                f"previously failed to load: {self._loading_error}"
            )

        logger.info(
            f"Loading CLIP model '{self.model_name}' (revision '{self.model_revision}') "
            f"on device '{self.device}'..."
        )
        try:
            from transformers import CLIPModel, CLIPProcessor

            # Load from local Hugging Face cache first to avoid unnecessary Hub requests
            try:
                processor = CLIPProcessor.from_pretrained(
                    self.model_name,
                    revision=self.model_revision,
                    local_files_only=True,
                )
                model = CLIPModel.from_pretrained(
                    self.model_name,
                    revision=self.model_revision,
                    local_files_only=True,
                )
            except Exception:
                # Fallback to downloading exact pinned revision (never falls back to 'main')
                processor = CLIPProcessor.from_pretrained(
                    self.model_name,
                    revision=self.model_revision,
                )
                model = CLIPModel.from_pretrained(
                    self.model_name,
                    revision=self.model_revision,
                )

            if hasattr(model, "to"):
                model = model.to(self.device)
            if hasattr(model, "eval"):
                model.eval()

            if hasattr(model, "config") and getattr(model.config, "projection_dim", None):
                self.dimension = int(model.config.projection_dim)

            self._processor = processor
            self._model = model
            return self._model, self._processor
        except Exception as e:
            self._loading_error = str(e)
            logger.error(
                f"Failed to load CLIP model '{self.model_name}' "
                f"(revision '{self.model_revision}'): {e}",
                exc_info=True,
            )
            raise RuntimeError(
                f"Failed to load CLIP model '{self.model_name}' "
                f"(revision '{self.model_revision}'): {e}"
            ) from e

    @staticmethod
    def _to_normalized_float32(raw_tensor_or_array: Any, normalize: bool = True) -> np.ndarray:
        """Convert PyTorch tensor or NumPy array into (N, dim) float32 with optional L2 normalization."""
        if hasattr(raw_tensor_or_array, "detach"):
            arr = raw_tensor_or_array.detach().cpu().numpy().astype(np.float32)
        else:
            arr = np.asarray(raw_tensor_or_array, dtype=np.float32)

        if arr.ndim == 1:
            arr = arr.reshape(1, -1)

        if normalize and arr.shape[0] > 0:
            norms = np.linalg.norm(arr, axis=1, keepdims=True)
            norms[norms == 0] = 1e-12
            arr = arr / norms

        return arr.astype(np.float32)

    def encode_images(
        self,
        image_inputs: List[Union[str, Path, Image.Image]],
        batch_size: int = 8,
        normalize: bool = True,
    ) -> np.ndarray:
        """Validate, preprocess, and encode images into normalized float32 CLIP vectors.

        Args:
            image_inputs: List of image paths (or already-opened PIL Images).
            batch_size: Number of images per CPU forward pass.
            normalize: Whether to apply L2 unit normalization (||v||_2 = 1.0).

        Returns:
            np.ndarray of shape (len(image_inputs), 512) with dtype float32.
        """
        if not image_inputs:
            return np.empty((0, self.dimension), dtype=np.float32)

        rgb_images: List[Image.Image] = []
        for item in image_inputs:
            if isinstance(item, Image.Image):
                rgb_images.append(item.convert("RGB"))
            else:
                rgb_images.append(validate_and_load_rgb_image(item))

        model, processor = self.get_model_and_processor()

        import torch

        batches: List[np.ndarray] = []
        try:
            for start in range(0, len(rgb_images), batch_size):
                batch_imgs = rgb_images[start : start + batch_size]
                inputs = processor(images=batch_imgs, return_tensors="pt")
                if hasattr(inputs, "to"):
                    inputs = inputs.to(self.device)
                elif isinstance(inputs, dict):
                    inputs = {
                        k: v.to(self.device) if hasattr(v, "to") else v
                        for k, v in inputs.items()
                    }

                with torch.no_grad():
                    outputs = model.get_image_features(**inputs)
                feat_tensor = _extract_feature_tensor(outputs)
                batches.append(self._to_normalized_float32(feat_tensor, normalize=normalize))
        except Exception as e:
            logger.error(f"Error encoding images with CLIP '{self.model_name}': {e}", exc_info=True)
            raise RuntimeError(f"Image encoding failure: {e}") from e

        return np.vstack(batches).astype(np.float32)

    def encode_texts(
        self,
        texts: List[str],
        batch_size: int = 16,
        normalize: bool = True,
    ) -> np.ndarray:
        """Encode natural-language queries using CLIP's text encoder in the shared visual space.

        Args:
            texts: List of text queries. Empty/whitespace items are rejected by validation.
            batch_size: Number of strings per forward pass.
            normalize: Whether to apply L2 unit normalization (||v||_2 = 1.0).

        Returns:
            np.ndarray of shape (len(texts), 512) with dtype float32.
        """
        if not texts:
            return np.empty((0, self.dimension), dtype=np.float32)

        for t in texts:
            if not isinstance(t, str) or not t.strip():
                raise ValueError("Search query text cannot be empty or whitespace-only.")

        clean_texts = [t.strip() for t in texts]
        model, processor = self.get_model_and_processor()

        import torch

        batches: List[np.ndarray] = []
        try:
            for start in range(0, len(clean_texts), batch_size):
                batch_strs = clean_texts[start : start + batch_size]
                inputs = processor(
                    text=batch_strs,
                    return_tensors="pt",
                    padding=True,
                    truncation=True,
                )
                if hasattr(inputs, "to"):
                    inputs = inputs.to(self.device)
                elif isinstance(inputs, dict):
                    inputs = {
                        k: v.to(self.device) if hasattr(v, "to") else v
                        for k, v in inputs.items()
                    }

                with torch.no_grad():
                    outputs = model.get_text_features(**inputs)
                feat_tensor = _extract_feature_tensor(outputs)
                batches.append(self._to_normalized_float32(feat_tensor, normalize=normalize))
        except Exception as e:
            logger.error(f"Error encoding text with CLIP '{self.model_name}': {e}", exc_info=True)
            raise RuntimeError(f"CLIP text encoding failure: {e}") from e

        return np.vstack(batches).astype(np.float32)


__all__ = [
    "DEFAULT_CLIP_MODEL_NAME",
    "DEFAULT_CLIP_MODEL_REVISION",
    "DEFAULT_CLIP_EMBEDDING_DIM",
    "SUPPORTED_IMAGE_FORMATS",
    "SUPPORTED_IMAGE_EXTENSIONS",
    "ImageEmbeddingService",
    "validate_and_load_rgb_image",
    "compute_cosine_similarity",
]
