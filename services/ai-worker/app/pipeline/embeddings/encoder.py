"""Multimodal visual embedding encoder supporting optional CLIP and perceptual CV features.

Produces L2-normalized 512-dimensional vectors suitable for pgvector cosine similarity search.
"""
import hashlib
import io
import math
import re
import struct
from typing import Any

import numpy as np
from PIL import Image

from app.core.config import settings
from app.core.logging import logger

TOKEN_PATTERN = re.compile(r"[a-z0-9]+")


def _l2_normalize(vec: np.ndarray) -> list[float]:
    """Normalize a 1D float vector onto the unit hypersphere."""
    clean = np.nan_to_num(vec.astype(np.float64), nan=0.0, posinf=0.0, neginf=0.0)
    norm = float(np.linalg.norm(clean))
    if norm <= 1e-12:
        dim = clean.shape[0]
        return [1.0 / math.sqrt(dim)] * dim
    normalized = clean / norm
    # Final correction to guarantee exact unit norm
    final_norm = float(np.linalg.norm(normalized))
    if final_norm > 0.0:
        normalized = normalized / final_norm
    return [float(x) for x in normalized.tolist()]


def _encode_text_hash(context_text: str, dim: int) -> np.ndarray:
    """Project text tokens and bigrams into a fixed-length signed feature vector."""
    vec = np.zeros(dim, dtype=np.float64)
    if not context_text or not context_text.strip():
        return vec

    tokens = TOKEN_PATTERN.findall(context_text.lower())
    features = list(tokens)
    features.extend(f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1))

    for feat in features:
        digest = hashlib.sha256(feat.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign

    norm = float(np.linalg.norm(vec))
    if norm > 1e-12:
        vec /= norm
    return vec


class CLIPBackend:
    """Optional HuggingFace CLIP encoder activated when transformers + torch are installed."""

    def __init__(self, model_name: str, revision: str) -> None:
        self.model_name = model_name
        self.revision = revision
        self._model: Any = None
        self._processor: Any = None
        self._available = self._try_load()

    def _try_load(self) -> bool:
        try:
            import torch
            from transformers import CLIPModel, CLIPProcessor

            self._torch = torch
            self._processor = CLIPProcessor.from_pretrained(self.model_name, revision=self.revision)
            self._model = CLIPModel.from_pretrained(self.model_name, revision=self.revision)
            self._model.eval()
            logger.info(f"Loaded CLIP visual embedding model: {self.model_name}@{self.revision[:8]}")
            return True
        except Exception as exc:
            logger.info(f"CLIP backend unavailable ({exc}); using perceptual visual encoder.")
            return False

    @property
    def available(self) -> bool:
        return self._available

    def encode(self, image: Image.Image, context_text: str = "") -> np.ndarray:
        assert self._model is not None and self._processor is not None
        with self._torch.no_grad():
            img_inputs = self._processor(images=image, return_tensors="pt")
            img_features = self._model.get_image_features(**img_inputs)
            img_vec = img_features[0].cpu().numpy().astype(np.float64)
            img_norm = float(np.linalg.norm(img_vec))
            if img_norm > 1e-12:
                img_vec /= img_norm

            if context_text.strip():
                txt_inputs = self._processor(text=[context_text[:200]], return_tensors="pt", truncation=True)
                txt_features = self._model.get_text_features(**txt_inputs)
                txt_vec = txt_features[0].cpu().numpy().astype(np.float64)
                txt_norm = float(np.linalg.norm(txt_vec))
                if txt_norm > 1e-12:
                    txt_vec /= txt_norm
                return 0.75 * img_vec + 0.25 * txt_vec
            return img_vec


class VisualEmbeddingEncoder:
    """Encodes garment images and optional text context into 512-dim unit vectors.

    Uses CLIP when explicitly enabled and installed, otherwise extracts rich perceptual
    computer-vision descriptors (HSV color histograms, spatial 3x3 color layout, Sobel
    texture/edge orientation histograms, foreground silhouette geometry, and semantic
    text feature hashing) so visually similar garments cluster cleanly in pgvector.
    """

    def __init__(
        self,
        dimension: int | None = None,
        provider: str | None = None,
    ) -> None:
        self.dimension = dimension or settings.EMBEDDING_DIMENSION
        self.provider = (provider or settings.EMBEDDING_PROVIDER).lower()
        self._clip_backend: CLIPBackend | None = None

        if self.provider == "clip":
            backend = CLIPBackend(settings.CLIP_MODEL_NAME, settings.CLIP_MODEL_REVISION)
            if backend.available:
                self._clip_backend = backend

    @property
    def active_backend(self) -> str:
        return "clip" if self._clip_backend is not None else "perceptual"

    def encode_image(self, image_bytes: bytes, context_text: str = "") -> list[float]:
        """Generate a deterministic, L2-normalized embedding vector for a garment image."""
        image = self._try_decode_image(image_bytes)

        if image is not None and self._clip_backend is not None:
            clip_vec = self._clip_backend.encode(image, context_text=context_text)
            return _l2_normalize(self._fit_dimension(clip_vec))

        if image is not None:
            perceptual_vec = self._extract_perceptual_features(image, context_text=context_text)
            return _l2_normalize(self._fit_dimension(perceptual_vec))

        # Fallback for non-image byte payloads (e.g. unit-test fixtures)
        fallback_vec = self._extract_byte_and_text_fallback(image_bytes, context_text=context_text)
        return _l2_normalize(fallback_vec)

    def _try_decode_image(self, image_bytes: bytes) -> Image.Image | None:
        if not image_bytes:
            return None
        try:
            with Image.open(io.BytesIO(image_bytes)) as img:
                return img.convert("RGB")
        except Exception:
            return None

    def _extract_perceptual_features(self, image: Image.Image, context_text: str = "") -> np.ndarray:
        """Compute a 512-dim perceptual descriptor combining color, layout, texture, shape, and text."""
        resized = image.resize((96, 96), Image.Resampling.BILINEAR)
        rgb = np.asarray(resized, dtype=np.float64) / 255.0
        hsv = np.asarray(resized.convert("HSV"), dtype=np.float64) / 255.0

        # Identify garment foreground (pixels differing from near-white studio canvas)
        border_rgb = np.concatenate([rgb[0, :], rgb[-1, :], rgb[:, 0], rgb[:, -1]], axis=0)
        bg_color = np.median(border_rgb, axis=0)
        dist_from_bg = np.linalg.norm(rgb - bg_color, axis=2)
        fg_mask = dist_from_bg > 0.08
        if float(np.mean(fg_mask)) < 0.05:
            fg_mask = np.ones((96, 96), dtype=bool)

        # 1. Global foreground HSV histogram (16 x 4 x 4 = 256 dims)
        fg_hsv = hsv[fg_mask]
        h_bins = np.clip((fg_hsv[:, 0] * 16).astype(int), 0, 15)
        s_bins = np.clip((fg_hsv[:, 1] * 4).astype(int), 0, 3)
        v_bins = np.clip((fg_hsv[:, 2] * 4).astype(int), 0, 3)
        flat_idx = h_bins * 16 + s_bins * 4 + v_bins
        hsv_hist = np.bincount(flat_idx, minlength=256).astype(np.float64)
        hsv_norm = float(np.linalg.norm(hsv_hist))
        if hsv_norm > 1e-12:
            hsv_hist /= hsv_norm

        # 2. 3x3 spatial color layout (mean RGB + mean HSV per cell = 54 dims)
        spatial_feats: list[float] = []
        step = 32
        for gy in range(3):
            for gx in range(3):
                cell_rgb = rgb[gy * step : (gy + 1) * step, gx * step : (gx + 1) * step]
                cell_hsv = hsv[gy * step : (gy + 1) * step, gx * step : (gx + 1) * step]
                spatial_feats.extend(cell_rgb.mean(axis=(0, 1)).tolist())
                spatial_feats.extend(cell_hsv.mean(axis=(0, 1)).tolist())
        spatial_arr = np.array(spatial_feats, dtype=np.float64)
        spatial_norm = float(np.linalg.norm(spatial_arr))
        if spatial_norm > 1e-12:
            spatial_arr /= spatial_norm

        # 3. Texture & Sobel edge orientation descriptors (2x2 quadrants x 8 bins + 8 global stats = 40 dims)
        gray = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
        gx_img = np.diff(gray, axis=1, prepend=gray[:, :1])
        gy_img = np.diff(gray, axis=0, prepend=gray[:1, :])
        mag = np.hypot(gx_img, gy_img)
        angle = (np.arctan2(gy_img, gx_img) + math.pi) / (2.0 * math.pi)
        ori_bins = np.clip((angle * 8).astype(int), 0, 7)

        tex_parts: list[np.ndarray] = []
        for qy in range(2):
            for qx in range(2):
                q_mag = mag[qy * 48 : (qy + 1) * 48, qx * 48 : (qx + 1) * 48]
                q_ori = ori_bins[qy * 48 : (qy + 1) * 48, qx * 48 : (qx + 1) * 48]
                q_hist = np.bincount(q_ori.ravel(), weights=q_mag.ravel(), minlength=8).astype(np.float64)
                tex_parts.append(q_hist)

        global_stats = np.array(
            [
                float(gray.mean()),
                float(gray.std()),
                float(mag.mean()),
                float(mag.std()),
                float(fg_hsv[:, 1].mean()),
                float(fg_hsv[:, 1].std()),
                float(fg_hsv[:, 2].mean()),
                float(fg_hsv[:, 2].std()),
            ],
            dtype=np.float64,
        )
        tex_arr = np.concatenate(tex_parts + [global_stats])
        tex_norm = float(np.linalg.norm(tex_arr))
        if tex_norm > 1e-12:
            tex_arr /= tex_norm

        # 4. Foreground silhouette & geometry (34 dims)
        ys, xs = np.nonzero(fg_mask)
        min_y, max_y = int(ys.min()), int(ys.max())
        min_x, max_x = int(xs.min()), int(xs.max())
        bbox_h = max(1, max_y - min_y + 1)
        bbox_w = max(1, max_x - min_x + 1)
        fg_float = fg_mask.astype(np.float64)
        row_profile = np.array(
            [chunk.mean() for chunk in np.array_split(fg_float, 14, axis=0)],
            dtype=np.float64,
        )  # 14 vertical silhouette slices
        col_profile = np.array(
            [chunk.mean() for chunk in np.array_split(fg_float, 14, axis=1)],
            dtype=np.float64,
        )  # 14 horizontal silhouette slices
        geom_scalars = np.array(
            [
                float(fg_mask.mean()),
                bbox_w / 96.0,
                bbox_h / 96.0,
                min(bbox_w / bbox_h, 3.0) / 3.0,
                float(xs.mean()) / 96.0,
                float(ys.mean()) / 96.0,
            ],
            dtype=np.float64,
        )
        geom_arr = np.concatenate([geom_scalars, row_profile, col_profile])
        geom_norm = float(np.linalg.norm(geom_arr))
        if geom_norm > 1e-12:
            geom_arr /= geom_norm

        # 5. Semantic text context (128 dims)
        text_arr = _encode_text_hash(context_text, 128)

        # Weighted concatenation (total = 256 + 54 + 40 + 34 + 128 = 512 dims)
        return np.concatenate(
            [
                hsv_hist * 0.45,
                spatial_arr * 0.25,
                tex_arr * 0.15,
                geom_arr * 0.15,
                text_arr * 0.25,
            ]
        )

    def _extract_byte_and_text_fallback(self, image_bytes: bytes, context_text: str = "") -> np.ndarray:
        """Deterministic fallback for raw non-image byte fixtures."""
        byte_dim = max(1, self.dimension // 2)
        text_dim = self.dimension - byte_dim
        raw_bytes = np.zeros(byte_dim, dtype=np.float64)

        chunk_size = max(1, len(image_bytes) // byte_dim)
        for i in range(byte_dim):
            chunk = image_bytes[i * chunk_size : (i + 1) * chunk_size]
            if chunk:
                h = hashlib.sha256(chunk + struct.pack("<I", i)).digest()
                val = struct.unpack("<f", h[:4])[0]
                if math.isnan(val) or math.isinf(val):
                    val = 0.5
                raw_bytes[i] = math.tanh(val)
            else:
                raw_bytes[i] = math.sin(i * 0.1)

        byte_norm = float(np.linalg.norm(raw_bytes))
        if byte_norm > 1e-12:
            raw_bytes /= byte_norm

        text_vec = _encode_text_hash(context_text, text_dim)
        return np.concatenate([raw_bytes * 0.35, text_vec * 0.65])

    def _fit_dimension(self, vec: np.ndarray) -> np.ndarray:
        """Resize vector to self.dimension if configured differently from 512."""
        if vec.shape[0] == self.dimension:
            return vec
        if vec.shape[0] > self.dimension:
            return vec[: self.dimension]
        padded = np.zeros(self.dimension, dtype=np.float64)
        padded[: vec.shape[0]] = vec
        return padded
