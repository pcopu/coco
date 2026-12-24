"""Bounded, local-only media reads for App Server dynamic tools."""

import asyncio
import base64
import io
import json
import os
import stat
import sys
import wave
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path

_RATE = 16_000
_MAX_OUTPUT = 8 * 1024 * 1024
_WORKERS = asyncio.Semaphore(2)


@dataclass(frozen=True)
class VideoInfo:
    duration: float
    has_audio: bool
    width: int
    height: int


async def _run(path: Path, request: list):
    if not isinstance(path, Path):
        raise TypeError("Expected a local video path")
    async with asyncio.timeout(15), _WORKERS:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-P",
            __file__,
            str(path),
            json.dumps(request),
            env={
                key: os.environ[key]
                for key in ("HOME", "PYTHONPATH")
                if key in os.environ
            },
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=_MAX_OUTPUT,
        )
        try:
            assert process.stdout is not None
            try:
                await process.stdout.readexactly(_MAX_OUTPUT + 1)
            except asyncio.IncompleteReadError as finished:
                payload = finished.partial
            else:
                raise ValueError("Video output too large")
            await process.wait()
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    if process.returncode or not payload:
        raise ValueError("Unsupported or invalid video, or decoding limit exceeded")
    result = json.loads(payload)
    if isinstance(result, dict) and "error" in result:
        raise ValueError(result["error"])
    return result


async def probe(path: Path) -> VideoInfo:
    return VideoInfo(**await _run(path, []))


async def decode(
    path: Path, *, start: float, end: float, fps: float, audio: bool, frames: bool
) -> list[dict]:
    """Sample the half-open playback interval [start, end), in seconds."""
    if type(audio) is not bool or type(frames) is not bool or not (frames or audio):
        raise ValueError("Request frames, audio, or both")
    if not all(
        type(value) in (float, int) and 0 <= value <= sys.maxsize
        for value in (start, end, fps)
    ) or not (0 < end - start <= 30 and fps > 0):
        raise ValueError("Expected a positive fps and an interval of up to 30 seconds")
    if frames and (end - start) * fps > 12 + 1e-9:
        raise ValueError("Request at most 12 frames")
    return await _run(path, [start, end, fps, audio, frames])


def _deny_open(*args):
    raise ValueError("External resources are not allowed")


def _open_local(source):
    import av

    if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
        raise ValueError("Expected a regular file")
    header = source.read(12)
    source.seek(0)
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        demuxer = "matroska"
    elif header[4:8] in {b"ftyp", b"moov", b"mdat", b"wide", b"free"}:
        demuxer = "mov"
    else:
        raise ValueError("Unsupported container")
    return av.open(
        source,
        format=demuxer,
        io_open=_deny_open,
        options={
            "protocol_whitelist": "none",
            "enable_drefs": "0",
            "use_absolute_path": "0",
            "max_streams": "32",
            "probesize": "5000000",
            "analyzeduration": "5000000",
            "max_pixels": "16777216",
            "threads": "1",
        },
    )


def _jpeg(frame) -> str:
    import av

    scale = min(1, 768 / max(frame.width, frame.height))
    width = max(1, round(frame.width * scale))
    height = max(1, round(frame.height * scale))
    thumbnail = frame.reformat(width, height, "yuvj420p", threads=1)
    if frame.rotation:
        graph = av.filter.Graph()
        graph.threads = 1
        filters = {
            90: [("transpose", "cclock")],
            270: [("transpose", "clock")],
            180: [("hflip", None), ("vflip", None)],
        }[frame.rotation % 360]
        graph.link_nodes(
            graph.add_buffer(template=thumbnail),
            *(graph.add(name, args) for name, args in filters),
            graph.add("buffersink"),
        )
        graph.configure()
        graph.push(thumbnail)
        thumbnail = graph.pull()
    encoder = av.CodecContext.create("mjpeg", "w")
    encoder.width, encoder.height = thumbnail.width, thumbnail.height
    encoder.time_base = Fraction(1, 1)
    encoder.pix_fmt = "yuvj420p"
    encoder.thread_count = 1
    (packet,) = encoder.encode(thumbnail)
    if packet.size > 384 * 1024:
        raise ValueError("Image too large")
    return "data:image/jpeg;base64," + base64.b64encode(bytes(packet)).decode("ascii")


def _text(label: str) -> dict:
    return {"type": "inputText", "text": label}


def _frames(container, stream, origin, start, end, fps):
    """Use the frame displayed at each sample, not a nominal frame index."""
    import av

    if start > 0:
        container.seek(int((origin + start) * av.time_base))
    decoded = container.decode(stream)
    upcoming = next(decoded, None)
    current = None
    items = []
    for index in range(12):
        target = start + index / fps
        if target >= end:
            break
        while upcoming is not None and upcoming.time <= origin + target + 1e-9:
            current = upcoming
            upcoming = next(decoded, None)
        if current is None:
            continue
        timestamp = current.time - origin
        if (
            upcoming is None
            and current.duration
            and target >= timestamp + float(current.duration * current.time_base)
        ):
            break
        items.append(_text(f"Frame at {target:.6f}s (source PTS {timestamp:.6f}s)"))
        items.append({"type": "inputImage", "imageUrl": _jpeg(current)})
    return items or [_text("No video samples in this interval.")]


def _audio(container, stream, origin, start, end):
    import av

    if stream is None:
        return [_text("No audio track in this video.")]
    container.seek(int((origin + max(0, start - 0.25)) * av.time_base))
    resampler = av.AudioResampler(format="s16", layout="mono", rate=_RATE, threads=1)
    length = round((end - start) * _RATE)
    pcm = bytearray(length * 2)
    timestamp_tolerance = min(16, round(stream.time_base * _RATE))
    first, last = length, 0
    gaps = False

    def collect(chunk):
        nonlocal first, last, gaps
        offset = round((chunk.time - origin - start) * _RATE)
        if last and abs(offset - last) <= timestamp_tolerance:
            offset = last
        left, right = max(offset, 0), min(offset + chunk.samples, length)
        if right <= left:
            return
        if last and left > last:
            gaps = True
        first, last = min(first, left), max(last, right)
        pcm[2 * left : 2 * right] = memoryview(chunk.planes[0])[
            2 * (left - offset) : 2 * (right - offset)
        ]

    for frame in container.decode(stream):
        if frame.time >= origin + end:
            break
        for chunk in resampler.resample(frame):
            collect(chunk)
    for chunk in resampler.resample(None):
        collect(chunk)
    if last <= first:
        return [_text("No audio samples in this interval.")]
    output = io.BytesIO()
    with wave.open(output, "wb") as writer:
        writer.setparams((1, 2, _RATE, 0, "NONE", "not compressed"))
        writer.writeframes(pcm[first * 2 : last * 2])
    label = f"Audio [{start + first / _RATE:.6f}, {start + last / _RATE:.6f})s"
    if gaps:
        label += " (timestamp gaps padded with silence)"
    url = "data:audio/wav;base64," + base64.b64encode(output.getvalue()).decode("ascii")
    return [_text(label), {"type": "inputAudio", "audioUrl": url}]


def _read(container, request):
    import av

    video = next(
        stream
        for stream in container.streams.video
        if not stream.disposition & stream.disposition.attached_pic
    )
    sound = next(iter(container.streams.audio), None)
    origin = (container.start_time or 0) / av.time_base
    duration = (container.duration or 0) / av.time_base
    width, height = video.codec_context.width, video.codec_context.height
    if not (
        duration > 0
        and 0 < width <= 8192
        and 0 < height <= 8192
        and width * height <= 16777216
    ):
        raise ValueError("Invalid video metadata")
    if not request:
        return asdict(VideoInfo(duration, sound is not None, width, height))
    start, end, fps, audio, frames = request
    if end > duration + 1e-6:
        return {"error": "Requested interval exceeds video duration"}
    items = []
    if frames:
        items.extend(_frames(container, video, origin, start, end, fps))
    if audio:
        items.extend(_audio(container, sound, origin, start, end))
    return items


def _worker():
    import resource

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))
    descriptor = os.open(sys.argv[1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as source, _open_local(source) as container:
        payload = json.dumps(_read(container, json.loads(sys.argv[2])))
        if len(payload) <= _MAX_OUTPUT:
            sys.stdout.write(payload)


if __name__ == "__main__":
    _worker()
