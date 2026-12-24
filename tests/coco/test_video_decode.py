"""Local, synthetic media tests for the App Server decoder."""

import asyncio
import base64
import io
import os
import wave
from fractions import Fraction
from pathlib import Path

import av
import pytest

from coco import video_decode


def _movie(path: Path, *, sound: bool = False) -> Path:
    with av.open(path, "w") as movie:
        video = movie.add_stream("mpeg4", rate=10)
        video.codec_context.width = 240
        video.codec_context.height = 960
        video.codec_context.time_base = Fraction(1, 10)
        if sound:
            audio = movie.add_stream("pcm_s16le", rate=48000)
            audio.codec_context.layout = "stereo"
        for timestamp in (20, 22, 29, 30, 39):
            frame = av.VideoFrame(240, 960, "yuv420p")
            for plane in frame.planes:
                plane.update(bytes([timestamp * 5]) * plane.buffer_size)
            frame.pts = timestamp
            movie.mux(video.encode(frame))
        movie.mux(video.encode())
        if sound:
            for index in range(10):
                silence = av.AudioFrame(format="s16", layout="stereo", samples=4800)
                silence.sample_rate = 48000
                silence.pts = 120000 + index * 4800
                for plane in silence.planes:
                    plane.update(bytes(plane.buffer_size))
                movie.mux(audio.encode(silence))
            movie.mux(audio.encode())
    return path


def _data(url: str, mime: str) -> bytes:
    prefix, payload = url.split(",", 1)
    assert prefix == f"data:{mime};base64"
    return base64.b64decode(payload, validate=True)


async def test_shifted_vfr_portrait_and_missing_audio(tmp_path):
    path = _movie(tmp_path / "private.mp4")
    info = await video_decode.probe(path)
    assert info == video_decode.VideoInfo(2.0, False, 240, 960)
    items = await video_decode.decode(
        path, start=0.5, end=1.5, fps=2, audio=True, frames=True
    )
    assert str(tmp_path) not in str(items)
    assert [item["type"] for item in items] == [
        "inputText",
        "inputImage",
        "inputText",
        "inputImage",
        "inputText",
    ]
    assert "0.500000s" in items[0]["text"] and "0.200000s" in items[0]["text"]
    assert "1.000000s" in items[2]["text"]
    assert "No audio track" in items[-1]["text"]
    assert items[1] != items[3]
    for item in (items[1], items[3]):
        jpeg = _data(item["imageUrl"], "image/jpeg")
        with av.open(io.BytesIO(jpeg), format="mjpeg") as image:
            frame = next(image.decode(video=0))
            assert (frame.width, frame.height) == (192, 768)


async def test_audio_clipped_to_actual_track_and_resampled(tmp_path):
    path = _movie(tmp_path / "audio.mov", sound=True)
    assert (await video_decode.probe(path)).has_audio
    items = await video_decode.decode(
        path, start=0.25, end=1.25, fps=24, audio=True, frames=False
    )
    assert [item["type"] for item in items] == ["inputText", "inputAudio"]
    assert "[0.500000, 1.250000)" in items[0]["text"]
    with wave.open(io.BytesIO(_data(items[1]["audioUrl"], "audio/wav"))) as clip:
        assert clip.getparams()[:4] == (1, 2, 16000, 12000)
        assert len(clip.readframes(clip.getnframes())) == 24000
    missing = await video_decode.decode(
        path, start=1.7, end=2, fps=1, audio=True, frames=False
    )
    assert len(missing) == 1 and "No audio samples" in missing[0]["text"]


async def test_frame_budget_and_end_exclusive(tmp_path):
    path = _movie(tmp_path / "sample.mp4")
    items = await video_decode.decode(
        path, start=0, end=2, fps=6, audio=False, frames=True
    )
    assert [item["type"] for item in items] == ["inputText", "inputImage"] * 12
    with pytest.raises(ValueError, match="duration"):
        await video_decode.decode(path, start=1, end=3, fps=1, audio=False, frames=True)


@pytest.mark.parametrize(
    "overrides",
    [
        {"start": -1},
        {"start": True},
        {"start": float("nan")},
        {"end": 0},
        {"end": float("inf")},
        {"end": 31, "frames": False},
        {"fps": 0},
        {"fps": float("nan")},
        {"fps": 13},
        {"frames": False, "audio": False},
        {"audio": "yes"},
    ],
)
async def test_invalid_requests_fail_before_open(monkeypatch, overrides):
    monkeypatch.setattr(video_decode, "_run", lambda *_: pytest.fail("started worker"))
    options = {"start": 0, "end": 1, "fps": 1, "frames": True, "audio": True}
    with pytest.raises(ValueError):
        await video_decode.decode(Path("unused.mp4"), **(options | overrides))


async def test_reject_disguised_playlist_symlink_and_fifo(tmp_path):
    playlist = tmp_path / "private.mp4"
    playlist.write_text("#EXTM3U\n#EXTINF:2,\nfile:other.mp4\n")
    link = tmp_path / "link.mp4"
    link.symlink_to(_movie(tmp_path / "local.mp4"))
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    for path in (playlist, link, fifo):
        with pytest.raises(ValueError) as error:
            await video_decode.probe(path)
        assert str(tmp_path) not in str(error.value)


async def test_cancel_reaps_worker(monkeypatch):
    started = asyncio.Event()
    reaped = asyncio.Event()

    class Worker:
        returncode = None

        def __init__(self):
            self.stdout = asyncio.StreamReader()

        def kill(self):
            self.returncode = -9

        async def wait(self):
            assert self.returncode == -9
            reaped.set()

    async def spawn(*args, **kwargs):
        started.set()
        return Worker()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    task = asyncio.create_task(video_decode.probe(Path("unused.mp4")))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert reaped.is_set()
