import json
import re
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from coco import bot, dynamic_video, video_decode
from coco.codex_app_server import CodexAppServerClient


@pytest.fixture
def active(monkeypatch, tmp_path):
    monkeypatch.setenv("COCO_DYNAMIC_VIDEO", "1")
    monkeypatch.setattr(dynamic_video, "_registered", set())
    monkeypatch.setattr(dynamic_video, "_clips", {})
    monkeypatch.setattr(dynamic_video, "_budgets", {})
    owner = bot.TopicOwnership("window", "thread", "", "/workspace")
    scope = dynamic_video.Scope(71, -100, 11, owner)
    path = tmp_path / "sample.mp4"
    path.write_bytes(b"test")
    monkeypatch.setattr(bot, "is_user_allowed", lambda uid: uid == scope.sender)
    monkeypatch.setattr(bot.config, "is_group_allowed", lambda chat: chat == scope.chat)
    monkeypatch.setattr(bot, "is_topic_ownership_current", lambda *args: args[-1] == owner)
    monkeypatch.setattr(bot, "capture_topic_ownership", lambda *args: owner)
    monkeypatch.setattr(bot.session_manager, "find_users_for_codex_thread", lambda _: [(71, -100, "window", 11)])
    monkeypatch.setattr(bot.codex_app_server_client, "get_active_turn_id", lambda _: "turn")
    monkeypatch.setattr(video_decode, "probe", AsyncMock(return_value=video_decode.VideoInfo(63.49, True, 720, 1280)))
    monkeypatch.setattr(video_decode, "decode", AsyncMock(return_value=[
        {"type": "inputImage", "imageUrl": "data:image/jpeg;base64,abc"},
        {"type": "inputAudio", "audioUrl": "data:audio/wav;base64,abc"},
    ]))
    return scope, path


def request(prompt):
    clip_id = re.search(r"clip_id=([a-f0-9]+)", prompt).group(1)
    return {
        "threadId": "thread",
        "turnId": "turn",
        "tool": "inspect_clip",
        "callId": "call",
        "arguments": {
            "clip_id": clip_id, "start": 60, "end": 63.49,
            "fps": 2, "frames": True, "audio": True,
        },
    }


async def read(params, machine=""):
    return await bot._handle_codex_app_server_request(
        "item/tool/call", params, bot=None, source_machine_id=machine,
    )


async def test_register_only_at_start(active, monkeypatch):
    client = CodexAppServerClient()
    send = AsyncMock(return_value={"thread": {"id": "thread"}})
    monkeypatch.setattr(client, "request", send)
    await client.thread_start(cwd="/workspace")
    assert send.await_args.args[1]["dynamicTools"] == [dynamic_video.spec()]
    assert await dynamic_video.supported("thread", active[1].parent)
    await client.thread_resume(thread_id="thread")
    assert "dynamicTools" not in send.await_args.args[1]
    monkeypatch.delenv("COCO_DYNAMIC_VIDEO")
    await client.thread_start()
    assert "dynamicTools" not in send.await_args.args[1]


async def test_rollout_discovery_checks_first_record_and_id(active, tmp_path):
    thread_id = "01234567-1234-1234-1234-123456789abc"
    folder = tmp_path / "2026/12/24"
    folder.mkdir(parents=True)
    path = folder / f"rollout-test-{thread_id}.jsonl"
    meta = {"type": "session_meta", "payload": {"id": thread_id, "dynamic_tools": [dynamic_video.spec()]}}
    path.write_text("{}\n" + json.dumps(meta))
    assert not await dynamic_video.supported(thread_id, tmp_path)
    path.write_text(json.dumps(meta))
    assert await dynamic_video.supported(thread_id, tmp_path)


async def test_current_turn_receives_media_and_budget_resets(active, monkeypatch):
    scope, path = active
    prompt = await dynamic_video.attach(scope, path, "Review ending")
    assert str(path) not in prompt
    params = request(prompt)
    monkeypatch.setattr(dynamic_video, "MAX_READS", 1)
    result = await read(params)
    assert result["success"] and result["contentItems"] == video_decode.decode.return_value
    assert not (await read(params))["success"]
    client = CodexAppServerClient()
    client._update_state_from_notification("turn/completed", {"threadId": "thread", "turn": {"id": "turn"}})
    assert not dynamic_video._budgets
    monkeypatch.setattr(dynamic_video, "MAX_BYTES", 8)
    assert not (await read(params))["success"]


@pytest.mark.parametrize("change", [
    {"threadId": "wrong"}, {"turnId": "old"}, {"namespace": "other"},
    {"arguments": {"clip_id": "anything", "path": "/tmp/file.mp4"}},
])
async def test_wrong_thread_turn_namespace_or_path(active, change):
    params = request(await dynamic_video.attach(*active, "Inspect"))
    assert not (await read(params | change))["success"]
    video_decode.decode.assert_not_awaited()


@pytest.mark.parametrize("case", ["remote", "second_binding", "revoked", "expired", "changed"])
async def test_clip_rejects_stale_access(active, monkeypatch, case):
    scope, path = active
    params = request(await dynamic_video.attach(scope, path, "Inspect"))
    if case == "second_binding":
        monkeypatch.setattr(bot.session_manager, "find_users_for_codex_thread", lambda _: [(71, -100, "window", 11)] * 2)
    elif case == "revoked":
        monkeypatch.setattr(bot, "is_user_allowed", lambda uid: False)
    elif case == "expired":
        key = params["arguments"]["clip_id"]
        dynamic_video._clips[key] = replace(dynamic_video._clips[key], expires=0)
    elif case == "changed":
        path.write_bytes(b"other")
    result = await read(params, "remote-node" if case == "remote" else "")
    assert not result["success"]
    assert str(path) not in str(result)
    video_decode.decode.assert_not_awaited()


async def test_recheck_after_decode(active, monkeypatch):
    params = request(await dynamic_video.attach(*active, "Inspect"))

    async def decode(*args, **kwargs):
        monkeypatch.setattr(bot.codex_app_server_client, "get_active_turn_id", lambda _: "new-turn")
        return [{"type": "inputText", "text": "withheld"}]

    monkeypatch.setattr(video_decode, "decode", decode)
    result = await read(params)
    assert not result["success"] and "withheld" not in str(result)


async def test_ingress_uses_standard_queue_without_hosted_request(active, monkeypatch):
    scope, path = active
    dynamic_video.remember("thread")
    manager = bot.session_manager
    monkeypatch.setattr(manager, "get_window_for_thread", lambda *args, **kwargs: "window")
    monkeypatch.setattr(manager, "resolve_topic_binding", lambda *args, **kwargs: scope.owner)
    monkeypatch.setattr(manager, "set_topic_response_mode", lambda *args, **kwargs: None)
    monkeypatch.setattr(manager, "get_window_mention_only", lambda window: False)
    monkeypatch.setattr(manager, "is_coco_control_topic", lambda *args, **kwargs: False)
    monkeypatch.setattr(manager, "is_window_external_turn_active", lambda window: True)
    monkeypatch.setattr(bot, "_set_hourglass_reaction", AsyncMock())
    monkeypatch.setattr(bot, "sync_queued_topic_dock", AsyncMock())
    monkeypatch.setattr(bot, "queued_topic_input_count", lambda *args: 1)
    queued = []
    monkeypatch.setattr(bot, "enqueue_queued_topic_input", lambda *args, **kwargs: queued.append((args, kwargs)))
    await bot._forward_topic_text_message(
        message=SimpleNamespace(chat_id=scope.chat, message_id=12),
        context=SimpleNamespace(bot=object(), user_data={}),
        user_id=scope.sender, thread_id=scope.thread, chat_id=scope.chat, text="Describe",
        local_clip=(path, scope.owner),
    )
    assert len(queued) == 1 and "attachment" not in queued[0][1]
    params = request(queued[0][0][2])
    assert (await read(params))["success"]
