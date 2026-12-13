"""Local, conservative media inspection.

The inspector only reports facts it can measure from the supplied asset or
obtain from the optional vision gateway. It never invents product attributes,
people, offers, or audio content. Missing files and unavailable decoders become
explicit limitations instead of fabricated observations.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .contracts import CreativeObservation
from .media import media_basename, media_paths, media_surface, preferred_media
from .ports import EvidenceCatalog, ModelGateway


class MediaInspector:
    def __init__(self, store: EvidenceCatalog, gateway: ModelGateway | None = None) -> None:
        self.store = store
        self.gateway = gateway
        self._cache: dict[str, CreativeObservation] = {}

    def observe(self, ad) -> CreativeObservation | None:
        path = preferred_media(ad.media_path)
        if not path:
            return None
        return self.observe_path(path, ad_id=ad.ad_id)

    def observe_path(self, relative_path: str, ad_id: str = "") -> CreativeObservation | None:
        if relative_path in self._cache:
            return self._cache[relative_path]
        surface = media_surface(relative_path)
        if surface is None:
            return None
        resolved = self._resolve(relative_path)
        if surface == "image":
            observation = self._image(relative_path, resolved, ad_id)
        else:
            observation = self._video(relative_path, resolved, ad_id)
        self._cache[relative_path] = observation
        return observation

    def summary_for(self, relative_path: str) -> str:
        observation = self.observe_path(relative_path)
        if observation is None:
            return ""
        facts = []
        if observation.asset_type == "video":
            if "width" in observation.relevant_facts:
                facts.append(
                    f"{observation.relevant_facts['width']}x{observation.relevant_facts['height']}"
                )
            if observation.relevant_facts.get("duration_seconds") is not None:
                facts.append(f"{observation.relevant_facts['duration_seconds']:.1f} s")
        elif observation.relevant_facts.get("width"):
            facts.append(
                f"{observation.relevant_facts['width']}x{observation.relevant_facts['height']}"
            )
        if facts:
            return ", ".join(facts)
        return ""

    def _image(self, relative_path: str, resolved: Path | None, ad_id: str) -> CreativeObservation:
        observation = CreativeObservation(
            ad_id=ad_id,
            asset_id=relative_path,
            asset_type="image",
            source_reference=media_basename(relative_path),
        )
        if resolved is None or not resolved.exists():
            observation.limitations.append("Image file is not available in the local media store.")
            return observation
        try:
            from PIL import Image

            with Image.open(resolved) as image:
                width, height = image.size
                observation.relevant_facts = {
                    "width": int(width),
                    "height": int(height),
                    "format": str(image.format or "").lower(),
                    "mode": str(image.mode),
                }
                observation.composition = f"{width} by {height} pixel still."
        except Exception as exc:
            observation.limitations.append(f"Local image decoder unavailable: {type(exc).__name__}.")
            return observation
        if self.gateway is not None and getattr(self.gateway, "enabled", False):
            try:
                description = self.gateway.describe_image(str(resolved), "")
            except Exception:
                description = None
            if description:
                observation.visible_text = []
                observation.dominant_visual_hierarchy = description
        observation.limitations.append(
            "No OCR, object labels, or audio transcript were supplied; visual semantics are limited to measured metadata."
        )
        return observation

    def _video(self, relative_path: str, resolved: Path | None, ad_id: str) -> CreativeObservation:
        observation = CreativeObservation(
            ad_id=ad_id,
            asset_id=relative_path,
            asset_type="video",
            source_reference=media_basename(relative_path),
        )
        observation.limitations.append("Audio content was not available and was not inferred.")
        if resolved is None or not resolved.exists():
            observation.limitations.append("Video file is not available in the local media store.")
            return observation
        try:
            import cv2

            capture = cv2.VideoCapture(str(resolved))
            if not capture.isOpened():
                observation.limitations.append("OpenCV could not open the video asset.")
                return observation
            fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
            frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            duration = frames / fps if fps > 0 and frames > 0 else None
            brightness = []
            for ratio in (0.0, 0.25, 0.5, 0.75):
                capture.set(cv2.CAP_PROP_POS_FRAMES, int(frames * ratio))
                ok, frame = capture.read()
                if ok and frame is not None:
                    brightness.append(round(float(frame.mean()), 2))
            capture.release()
            observation.relevant_facts = {
                "width": width,
                "height": height,
                "duration_seconds": round(duration, 2) if duration is not None else None,
                "fps": round(fps, 2) if fps else None,
                "sampled_mean_brightness": brightness,
            }
            if brightness:
                observation.composition = (
                    f"{width} by {height} video with sampled mean brightness "
                    f"{', '.join(str(value) for value in brightness)}."
                )
        except Exception as exc:
            observation.limitations.append(f"Local video decoder unavailable: {type(exc).__name__}.")
        return observation

    def _resolve(self, relative_path: str) -> Path | None:
        try:
            return self.store.media_path(relative_path)
        except Exception:
            return None


__all__ = ["MediaInspector"]
