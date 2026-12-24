import json
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from coco import native_video
from coco.native_video import analyze_video


@pytest.fixture
def video(tmp_path, monkeypatch):
    monkeypatch.delenv("COCO_VIDEO_ADAPTIVE", raising=False)
    monkeypatch.delenv("COCO_SUB2API_CODEX_VIDEO", raising=False)
    monkeypatch.setenv("COCO_VIDEO_BASE_URL", "https://example.test/v1/")
    monkeypatch.setenv("COCO_VIDEO_API_KEY", "secret")
    monkeypatch.setenv("COCO_VIDEO_MODEL", "test-model")
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"fake-video")
    requests = []
    call = {"call_id": "abc", "execution": "server", "status": "completed"}
    output = [
        {**call, "type": "video_read_call", "file_id": "file-1"},
        {
            **call,
            "type": "video_read_call_output",
            "output": {"frames": [{"timestamp_seconds": 0}]},
        },
        {
            "type": "message",
            "status": "completed",
            "role": "assistant",
            "content": [{"type": "output_text", "text": " A rally. "}],
        },
    ]
    replies = [
        httpx.Response(200, json={"id": "file-1"}),
        httpx.Response(200, json={"status": "completed", "output": output}),
        httpx.Response(200, json={"deleted": True}),
    ]

    def handle(request):
        requests.append(request)
        return replies.pop(0)

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(handle))
    )
    return path, requests, replies


@pytest.mark.parametrize("duration,expected", [
    ("30.165333", "[0,8), [8,16), [16,24), [24,30.16)"),
    ("8.10", "[0,4.05), [4.05,8.1)"),
    ("1.57", "[0,1.57)"),
    ("32", "[0,8), [8,16), [16,24), [24,32)"),
    ("40", ""),
    ("N/A", ""),
])
async def test_bridge_uses_bounded_intervals(video, monkeypatch, duration, expected):
    path, requests, _ = video
    monkeypatch.setenv("COCO_SUB2API_CODEX_VIDEO", "1")
    streams = [
        {"codec_type": "video", "duration": "36"},
        {"codec_type": "audio", "duration": duration},
    ]
    monkeypatch.setattr(
        native_video.subprocess, "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=json.dumps({"streams": streams})),
    )
    await analyze_video(path, "Describe")
    prompt = json.loads(requests[1].content)["input"][0]["content"][1]["text"]
    assert prompt.endswith("Describe")
    if expected:
        assert expected in prompt
    else:
        assert prompt == "Describe"


def test_missing_metadata_tool_keeps_default(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert native_video._timing(tmp_path / "clip.mp4") is None


async def test_codex_backend(video, monkeypatch):
    path, requests, replies = video
    monkeypatch.setenv("COCO_SUB2API_CODEX_VIDEO", "1")
    with pytest.raises(RuntimeError, match="MP4"):
        await analyze_video(path.with_suffix(".webm"), "Describe")
    assert not requests
    await analyze_video(path, "Describe")
    assert [req.headers.get("X-Sub2API-Video-Backend") for req in requests] == ["codex", None, None]
    replies.append(httpx.Response(404))
    with pytest.raises(RuntimeError, match="codex_video_read_bridge"):
        await analyze_video(path, "Describe")


@pytest.mark.parametrize("base", ["https://example.test/v1/", "http://127.0.0.1:8080/v1"])
async def test_hosted_read(video, monkeypatch, base):
    path, requests, _ = video
    monkeypatch.setenv("COCO_VIDEO_BASE_URL", base)
    assert await analyze_video(path, "Describe") == "A rally."
    assert [(req.method, req.url.path) for req in requests] == [
        ("POST", "/v1/files"),
        ("POST", "/v1/responses"),
        ("DELETE", "/v1/files/file-1"),
    ]
    assert all(req.headers["Authorization"] == "Bearer secret" for req in requests)
    assert all("X-Sub2API-Video-Backend" not in req.headers for req in requests)
    assert b'name="purpose"\r\n\r\nuser_data' in requests[0].content
    assert b"fake-video" in requests[0].content
    body = json.loads(requests[1].content)
    assert body["model"] == "test-model" and body["store"] is False
    assert body["tools"] == [{"type": "video_read", "execution": "server"}]
    assert body["input"][0]["content"] == [
        {"type": "input_video_reference", "execution": "server", "file_id": "file-1"},
        {"type": "input_text", "text": "Describe"},
    ]


@pytest.mark.parametrize("name,value", [
    ("BASE_URL", ""), ("API_KEY", " "), ("MODEL", ""),
    ("BASE_URL", "http://localhost.example/v1"),
    ("BASE_URL", "https://user:secret@example.test"),
])
async def test_requires_opt_in(video, monkeypatch, name, value):
    path, requests, _ = video
    monkeypatch.setenv(f"COCO_VIDEO_{name}", value)
    with pytest.raises(RuntimeError, match="configuration"):
        await analyze_video(path, "Describe")
    assert not requests


@pytest.mark.parametrize("change", [
    {"call_id": "wrong"}, {"execution": "client"}, {"output": "diagnostic"},
    {"output": {}}, {"type": "video_metadata_call_output"},
])
async def test_requires_media_result(video, change):
    path, requests, replies = video
    data = replies[1].json()
    data["output"][1].update(change)
    replies[1] = httpx.Response(200, json=data)
    with pytest.raises(RuntimeError, match="analysis"):
        await analyze_video(path, "Describe")
    assert requests[-1].method == "DELETE"


@pytest.mark.parametrize("index,stage", [(0, "upload"), (1, "analysis"), (2, "cleanup")])
async def test_safe_failure(video, index, stage):
    path, requests, replies = video
    replies[index] = httpx.Response(500, text="secret")
    with pytest.raises(RuntimeError) as error:
        await analyze_video(path, "private prompt")
    detail = " (HTTP 500)" if stage == "analysis" else ""
    assert str(error.value) == f"Native video {stage}{detail} failed."
    assert len(requests) == (1 if index == 0 else 3)
    if index:
        assert requests[-1].method == "DELETE"


async def test_missing_bridge_audio_is_reported(video, monkeypatch):
    path, requests, replies = video
    monkeypatch.setenv("COCO_SUB2API_CODEX_VIDEO", "1")
    message = "video_read requested audio but video_view returned no audio track"
    replies[1] = httpx.Response(422, json={"error": {"message": message}})
    with pytest.raises(RuntimeError, match="HTTP 422: no audio returned"):
        await analyze_video(path, "Describe")
    assert requests[-1].method == "DELETE"


def staged_read(replies, modalities, **changes):
    replies[0] = httpx.Response(200, json={"id": "file-cvx-sample"})
    data = replies[1].json()
    call = {
        "type": "video_read_call", "execution": "server", "status": "completed",
        "id": "vrc_abc", "call_id": "abc", "modalities": modalities,
        "frames": {"fps": 1}, "start_seconds": 0, "end_seconds": 6,
    }
    if "audio" in modalities:
        call["audio"] = {"start_seconds": 0, "end_seconds": 1.57}
    call.update(changes)
    data["output"][:2] = [call]
    replies[1] = httpx.Response(200, json=data)


@pytest.mark.parametrize("modalities", [["frames"], ["frames", "audio"]])
async def test_staged_bridge_summary(video, monkeypatch, modalities):
    path, requests, replies = video
    monkeypatch.setenv("COCO_SUB2API_CODEX_VIDEO", "1")
    staged_read(replies, modalities)
    assert await analyze_video(path, "Describe") == "A rally."
    assert requests[-1].url.path == "/v1/files/file-cvx-sample"


@pytest.mark.parametrize("change", [
    {"file_id": "another-file"}, {"status": "failed"}, {"execution": "client"},
    {"frames": {"fps": 0}}, {"id": "unmatched"}, {"end_seconds": 0},
])
async def test_reject_invalid_bridge_summary(video, monkeypatch, change):
    path, requests, replies = video
    monkeypatch.setenv("COCO_SUB2API_CODEX_VIDEO", "1")
    staged_read(replies, ["frames"], **change)
    with pytest.raises(RuntimeError, match="unverified video read"):
        await analyze_video(path, "Describe")
    assert requests[-1].method == "DELETE"


@pytest.mark.parametrize("enabled", [True, False])
async def test_bridge_requires_both_opt_in_and_staging(video, monkeypatch, enabled):
    path, requests, replies = video
    staged_read(replies, ["frames"])
    if enabled:
        monkeypatch.setenv("COCO_SUB2API_CODEX_VIDEO", "1")
        replies[0] = httpx.Response(200, json={"id": "file-other"})
    with pytest.raises(RuntimeError, match="unverified video read"):
        await analyze_video(path, "Describe")
    assert requests[-1].method == "DELETE"


@pytest.fixture
def adaptive(video, monkeypatch):
    monkeypatch.setenv("COCO_SUB2API_CODEX_VIDEO", "1")
    monkeypatch.setenv("COCO_VIDEO_ADAPTIVE", "1")
    monkeypatch.setattr(native_video, "_timing", lambda _: native_video.VideoTiming(3021, 0, 3016, True))
    staged_read(video[2], ["frames", "audio"])
    return video


async def test_adaptive_read_exposes_audio_and_timing(adaptive):
    path, requests, _ = adaptive
    answer = await analyze_video(path, "Inspect the transition")
    prompt = json.loads(requests[1].content)["input"][0]["content"][1]["text"]
    assert "Choose the time ranges and fps" in prompt and "1 fps" not in prompt
    assert "[0,30.16)" in prompt and "30.21" in prompt
    assert prompt.endswith("Inspect the transition")
    assert "adaptive" in answer and "Returned audio: 0–1.57s" in answer


@pytest.mark.parametrize("message", list(native_video._AUDIO_ERRORS))
async def test_retry_keeps_staged_file_and_deletes_once(adaptive, message):
    path, requests, replies = adaptive
    replies.insert(1, httpx.Response(422, json={"error": {"message": message}}))
    answer = await analyze_video(path, "Inspect")
    assert "bounded retry" in answer
    assert [req.url.path for req in requests] == [
        "/v1/files", "/v1/responses", "/v1/responses", "/v1/files/file-cvx-sample"
    ]
    first, second = [json.loads(req.content)["input"][0]["content"] for req in requests[1:3]]
    assert first[0] == second[0]
    assert "1 fps" not in first[1]["text"]
    assert "[24,30.16)" in second[1]["text"]
    assert second[1]["text"].endswith("Inspect")


@pytest.mark.parametrize("code", [400, 401, 422, 429, 502])
async def test_no_replay_of_other_errors(adaptive, code):
    path, requests, replies = adaptive
    replies[1] = httpx.Response(code, json={"error": {"message": "private"}})
    with pytest.raises(RuntimeError, match=f"HTTP {code}"):
        await analyze_video(path, "Inspect")
    assert len(requests) == 3 and requests[-1].method == "DELETE"


async def test_single_retry_limit(adaptive):
    path, requests, replies = adaptive
    message = next(iter(native_video._AUDIO_ERRORS))
    replies[1:2] = [httpx.Response(422, json={"error": {"message": message}}) for _ in range(2)]
    with pytest.raises(RuntimeError, match="HTTP 422"):
        await analyze_video(path, "Inspect")
    assert len(requests) == 4 and requests[-1].method == "DELETE"


async def test_visual_request_does_not_claim_audio(adaptive, monkeypatch):
    path, requests, replies = adaptive
    monkeypatch.setattr(native_video, "_timing", lambda _: native_video.VideoTiming(600, 0, 600, False))
    data = replies[1].json()
    data["output"][0]["modalities"] = ["frames"]
    data["output"][0].pop("audio")
    replies[1] = httpx.Response(200, json=data)
    answer = await analyze_video(path, "Inspect")
    assert "No audio track" in requests[1].content.decode()
    assert "Returned audio: not confirmed" in answer


@pytest.mark.parametrize("when", ["before", "during"])
async def test_rebind_fences_video_provider_and_result(monkeypatch, tmp_path, when):
    from coco import bot

    owner = bot.TopicOwnership("window", "original", "", "/tmp")
    current = iter([owner, None] if when == "during" else [None])
    monkeypatch.setattr(bot, "capture_topic_ownership", lambda *args: next(current))
    monkeypatch.setattr(bot.session_manager, "get_window_mention_only", lambda _: False)
    analyze = AsyncMock(return_value="private answer")
    reply = AsyncMock()
    monkeypatch.setattr(native_video, "analyze_video", analyze)
    monkeypatch.setattr(bot, "safe_reply", reply)
    await bot._hosted_video_reply(
        object(), None, 42, 10, -100, owner, tmp_path / "clip.mp4", None, "question"
    )
    assert analyze.await_count == int(when == "during")
    assert "Topic changed" in reply.await_args.args[1]
    assert "private answer" not in reply.await_args.args[1]
