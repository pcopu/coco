"""Opt-in hosted video understanding via the Responses API."""

import asyncio
import json
import math
import os
import re
import subprocess
from dataclasses import dataclass
from ipaddress import ip_address
from itertools import pairwise
from pathlib import Path

import httpx


@dataclass(frozen=True)
class VideoTiming:
    video_end: int
    start: int
    end: int
    has_audio: bool


def _timing(path: Path) -> VideoTiming | None:
    """Read only container timestamps, in centiseconds."""
    try:
        probe = subprocess.run(
            [
                "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
                "-show_entries", "stream=codec_type,duration,start_time",
                "-of", "json", "-i", str(path.resolve()),
            ],
            check=True, capture_output=True, timeout=5,
        )
        streams = json.loads(probe.stdout)["streams"]
        video = next(track for track in streams if track["codec_type"] == "video")
        audio = next((track for track in streams if track["codec_type"] == "audio"), None)
        tracks = [video] if audio is None else [video, audio]
        starts = [float(track.get("start_time", 0)) for track in tracks]
        ends = [start + float(track["duration"]) for start, track in zip(starts, tracks, strict=True)]
        if not all(math.isfinite(value) and abs(value) <= 36000 for value in starts + ends):
            return None
        start = math.ceil(max(0, *starts) * 100)
        end = math.floor(min(ends) * 100)
        if end <= start:
            return None
        return VideoTiming(math.floor(ends[0] * 100), start, end, audio is not None)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, StopIteration):
        return None


def _intervals(timing: VideoTiming | None) -> str:
    if not timing or not timing.has_audio or not 10 <= timing.end - timing.start <= 3200:
        return ""
    start, end = timing.start, timing.end
    boundaries = list(range(start, end, 800))
    if len(boundaries) > 1 and end - boundaries[-1] < 100:
        boundaries[-1] = (boundaries[-2] + end) // 2
    boundaries.append(end)
    return ", ".join(
        f"[{left / 100:g},{right / 100:g})"
        for left, right in pairwise(boundaries)
    )


def _adaptive_prompt(timing: VideoTiming | None, prompt: str) -> str:
    guidance = (
        "Use video_read. Choose the time ranges and fps for this question. "
        "Revisit brief events at higher fps when needed. Limit each call to 12 frames "
        "and 30 seconds; use up to four calls. State any relevant gaps in coverage. "
        "Only describe speech or sounds actually heard. "
    )
    if timing:
        guidance += f"Video ends at {timing.video_end / 100:g}s. "
        if timing.has_audio:
            guidance += (
                f"Keep audiovisual reads within [{timing.start / 100:g},{timing.end / 100:g})s. "
                "Prefer shorter audio windows when possible. "
            )
        else:
            guidance += "No audio track. Request frames only. "
    return guidance + "\n\n" + prompt


def _bounded_prompt(intervals: str, prompt: str) -> str:
    return (
        f"Use server video_read for these exact time ranges in seconds at 1 fps: {intervals}. "
        "Read each once in order; do not probe past the last range. "
        "State any gaps in coverage.\n\n" + prompt
    )


_AUDIO_ERRORS = {
    "video_read requested audio but video_view returned no audio track":
        "no audio returned for the requested interval",
    "video_read requires one valid PCM16 WAV audio clip within the requested window":
        "invalid audio clip returned by video_read",
    "video_read audio requires a positive window of at most 30 seconds":
        "audio interval exceeds the supported window",
}


def _audio_error(response: httpx.Response) -> str | None:
    if response.status_code != 422:
        return None
    try:
        error = response.json().get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return _AUDIO_ERRORS.get(error["message"])
    except (ValueError, AttributeError):
        return None
    return None


def enabled() -> bool:
    return os.getenv("COCO_HOSTED_VIDEO") == "1"


def _valid_base(url: httpx.URL) -> bool:
    if not url.host or url.userinfo or url.query or url.fragment:
        return False
    if url.scheme == "https":
        return True
    if url.scheme != "http":
        return False
    return url.host == "localhost" or ip_address(url.host).is_loopback


def _completed_bridge_read(item: dict) -> bool:
    call_id = item.get("call_id")
    frames = item.get("frames")
    start, end = item.get("start_seconds"), item.get("end_seconds")
    return (
        isinstance(call_id, str)
        and bool(call_id.strip())
        and item.get("id") == f"vrc_{call_id}"
        and "file_id" not in item
        and item.get("modalities") in (["frames"], ["frames", "audio"])
        and isinstance(frames, dict)
        and type(frames.get("fps")) in (int, float)
        and frames["fps"] > 0
        and type(start) in (int, float)
        and type(end) in (int, float)
        and 0 <= start < end
    )


def _report_reads(response: dict, answer: str, retried: bool) -> str:
    ranges = []
    audio = []
    for item in response["output"]:
        if not (
            item.get("type") == "video_read_call"
            and item.get("execution") == "server"
            and item.get("status") == "completed"
            and _completed_bridge_read(item)
        ):
            continue
        start, end = item["start_seconds"], item["end_seconds"]
        ranges.append(f"{start:g}–{end:g}s @{item['frames']['fps']:g}fps")
        clip = item.get("audio")
        if "audio" not in item["modalities"] or not isinstance(clip, dict):
            continue
        begin, stop = clip.get("start_seconds"), clip.get("end_seconds")
        if (type(begin) in (float, int) and type(stop) in (float, int)
                and start <= begin < stop <= end + 0.05):
            audio.append(f"{begin:g}–{stop:g}s")
    mode = "bounded retry" if retried else "adaptive"
    frames = ", ".join(ranges) or "unknown"
    soundtrack = ", ".join(audio) or "not confirmed; do not rely on speech recognition"
    return f"Video bridge · {mode}\nRequested frames: {frames}\nReturned audio: {soundtrack}\n\n{answer}"


def _answer(response: dict, file_id: str, *, bridge: bool = False) -> str:
    if response["status"] != "completed":
        raise ValueError
    calls = set()
    read = False
    parts = []
    for item in response["output"]:
        if item.get("status") != "completed":
            continue
        if item["type"] == "message" and item.get("role") == "assistant" and read:
            parts.extend(
                part["text"] for part in item["content"] if part["type"] == "output_text"
            )
        if item.get("execution") != "server":
            continue
        if item["type"] == "video_read_call":
            if item.get("file_id") == file_id and item.get("call_id"):
                calls.add(item["call_id"])
            elif bridge and file_id.startswith("file-cvx-") and _completed_bridge_read(item):
                read = True
        elif item["type"] == "video_read_call_output" and item["call_id"] in calls:
            media = item.get("output")
            if isinstance(media, dict) and (media.get("frames") or media.get("audio")):
                read = True
    text = "\n".join(parts).strip()
    if not text:
        raise ValueError
    return text


async def analyze_video(path: Path, prompt: str) -> str:
    """Use an explicitly configured API root (including any /v1 prefix)."""
    base = os.getenv("COCO_VIDEO_BASE_URL", "").strip()
    key = os.getenv("COCO_VIDEO_API_KEY", "").strip()
    model = os.getenv("COCO_VIDEO_MODEL", "").strip()
    bridge = os.getenv("COCO_SUB2API_CODEX_VIDEO") == "1"
    if path.suffix.lower() not in {".mp4", ".webm"}:
        raise RuntimeError("Hosted video requires MP4 or WebM.")
    if bridge and path.suffix.lower() != ".mp4":
        raise RuntimeError("Sub2API Codex video staging requires MP4.")
    adaptive = bridge and os.getenv("COCO_VIDEO_ADAPTIVE") == "1"
    timing = await asyncio.to_thread(_timing, path) if bridge else None
    intervals = _intervals(timing)
    first_prompt = prompt
    if adaptive:
        first_prompt = _adaptive_prompt(timing, prompt)
    elif intervals:
        first_prompt = _bounded_prompt(intervals, prompt)
    stage = "configuration"
    try:
        url = httpx.URL(base)
        if not key or not model or not _valid_base(url):
            raise ValueError
        async with httpx.AsyncClient(
            base_url=url,
            headers={"Authorization": f"Bearer {key}"},
            timeout=180,
            trust_env=False,
        ) as client:
            stage = "upload"
            with path.open("rb") as video:
                upload = await client.post(
                    "files", data={"purpose": "user_data"}, files={"file": video},
                    headers={"X-Sub2API-Video-Backend": "codex"} if bridge else {},
                )
            if bridge and upload.status_code == 404:
                stage = "upload (404: check Sub2API codex_video_read_bridge and group)"
            file_id = upload.raise_for_status().json()["id"]
            if not re.fullmatch(r"[A-Za-z0-9_-]+", file_id):
                raise ValueError
            stage = "analysis"
            try:
                content = [
                    {
                        "type": "input_video_reference",
                        "execution": "server",
                        "file_id": file_id,
                    },
                    {"type": "input_text", "text": first_prompt},
                ]
                payload = {
                    "model": model,
                    "store": False,
                    "tools": [{"type": "video_read", "execution": "server"}],
                    "input": [{"role": "user", "content": content}],
                }
                response = await client.post("responses", json=payload)
                retried = False
                if adaptive and intervals and _audio_error(response):
                    retried = True
                    content[1]["text"] = _bounded_prompt(intervals, prompt)
                    response = await client.post("responses", json=payload)
                if not response.is_success:
                    stage = f"analysis (HTTP {response.status_code})"
                    if bridge and (reason := _audio_error(response)):
                        stage = f"analysis (HTTP 422: {reason})"
                    response.raise_for_status()
                stage = "analysis (unverified video read)"
                result = response.json()
                answer = _answer(result, file_id, bridge=bridge)
                if adaptive:
                    return _report_reads(result, answer, retried)
                return answer
            finally:
                previous_stage = stage
                stage = "cleanup"
                deletion = await client.delete(f"files/{file_id}")
                if deletion.raise_for_status().json()["deleted"] is not True:
                    raise ValueError
                stage = previous_stage
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, LookupError, TypeError, AttributeError):
        raise RuntimeError(f"Native video {stage} failed.") from None
