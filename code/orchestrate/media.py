"""Media path helpers shared by creative, comparison, and evidence checks."""
from __future__ import annotations

import os
import re
from pathlib import PurePosixPath

VIDEO_EXTENSIONS = (".mp4", ".mov", ".m4v", ".webm")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp")


def media_paths(value: str | None) -> list[str]:
    return [
        part.strip()
        for part in re.split(r"[\r\n]+", value or "")
        if part.strip()
    ]


def media_surface(path: str) -> str | None:
    suffix = PurePosixPath((path or "").strip().lower()).suffix
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    if suffix in IMAGE_EXTENSIONS:
        return "image"
    return None


def media_surfaces(value: str | None) -> set[str]:
    return {
        surface
        for surface in (media_surface(path) for path in media_paths(value))
        if surface is not None
    }


def has_surface(value: str | None, surface: str) -> bool:
    return surface in media_surfaces(value)


def preferred_media(value: str | None, surface: str | None = None) -> str:
    paths = media_paths(value)
    if surface is not None:
        for path in paths:
            if media_surface(path) == surface:
                return path
    return paths[0] if paths else ""


def media_label(value: str | None) -> str:
    surfaces = media_surfaces(value)
    if {"video", "image"} <= surfaces:
        return "video and image"
    if "video" in surfaces:
        return "video"
    if "image" in surfaces:
        return "image"
    return "text"


def media_basename(path: str) -> str:
    return os.path.basename(path or "")


__all__ = [
    "IMAGE_EXTENSIONS",
    "VIDEO_EXTENSIONS",
    "has_surface",
    "media_basename",
    "media_label",
    "media_paths",
    "media_surface",
    "media_surfaces",
    "preferred_media",
]
