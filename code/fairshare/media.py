"""Safe previews of selected local campaign media."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

from .store import EvidenceStore


def _ffmpeg_environment() -> dict[str, str]:
    allowed = {"PATH", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP"}
    return {key: value for key, value in os.environ.items() if key in allowed}


class MediaInspector:
    def __init__(self, store: EvidenceStore, *, ffmpeg_path: str | None = None, cache_dir: str | Path | None = None):
        self.store = store
        self.ffmpeg_path = ffmpeg_path or shutil.which("ffmpeg")
        self.cache_dir = Path(cache_dir) if cache_dir else store.repo_root / "code" / ".cache" / "media"

    def previews(self, media_path: str, *, segment_ranges_ms: list[tuple[int, int]] = ()) -> tuple[Path, ...]:
        asset = self.store.resolve_media(media_path)
        if asset.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
            return (asset,)
        if asset.suffix.lower() != ".mp4" or not self.ffmpeg_path:
            return ()
        ranges = segment_ranges_ms[:3]
        if not ranges:
            ranges = [(0, 3000)]
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cache_root = self.cache_dir.resolve()
        previews: list[Path] = []
        for start_ms, end_ms in ranges:
            if start_ms < 0 or end_ms <= start_ms:
                continue
            seek_seconds = (start_ms + end_ms) / 2000
            name_hash = hashlib.sha256(f"{asset}:{start_ms}:{end_ms}".encode()).hexdigest()[:20]
            destination = cache_root / f"frame-{name_hash}.jpg"
            try:
                destination.resolve().relative_to(cache_root)
            except ValueError:
                continue
            if not destination.is_file():
                command = [
                    self.ffmpeg_path,
                    "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                    "-ss", f"{seek_seconds:.3f}", "-i", str(asset),
                    "-frames:v", "1", "-q:v", "3", str(destination),
                ]
                try:
                    subprocess.run(command, check=True, timeout=12, capture_output=True, shell=False,
                                   env=_ffmpeg_environment())
                except (OSError, subprocess.SubprocessError):
                    continue
            if destination.is_file() and destination.stat().st_size <= 5_000_000:
                previews.append(destination)
        return tuple(previews)
