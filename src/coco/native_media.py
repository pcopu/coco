"""Immutable local attachments for the topic input queue."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class NativeAttachment:
    kind: Literal["image", "audio"]
    path: Path

    def inputs(self, text: str) -> list[dict[str, str]]:
        tag = {"image": "localImage", "audio": "localAudio"}[self.kind]
        return [{"type": tag, "path": str(self.path)}, {"type": "text", "text": text}]
