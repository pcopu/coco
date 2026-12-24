"""Immutable local attachments for the topic input queue."""

import json
import os
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class NativeAttachment:
    kind: Literal["image", "audio"]
    path: Path

    def inputs(self, text: str) -> list[dict[str, str]]:
        tag = {"image": "localImage", "audio": "localAudio"}[self.kind]
        return [{"type": tag, "path": str(self.path)}, {"type": "text", "text": text}]


def audio_enabled() -> bool:
    return os.getenv("COCO_NATIVE_AUDIO") == "1"


@lru_cache(maxsize=4)
def supports_audio(binary: str) -> bool:
    """Inspect both protocols once per configured executable, off the event loop."""
    with tempfile.TemporaryDirectory() as directory:
        subprocess.run(
            [binary, "app-server", "generate-json-schema", "--out", directory],
            check=True,
            timeout=20,
            capture_output=True,
        )
        for method in ("TurnStart", "TurnSteer"):
            path = Path(directory, "v2", f"{method}Params.json")
            variants = json.loads(path.read_bytes())["definitions"]["UserInput"]["oneOf"]
            if not any(
                "localAudio" in item["properties"]["type"].get("enum", [])
                for item in variants
            ):
                return False
    return True
