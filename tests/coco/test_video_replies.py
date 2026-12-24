from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from coco import bot, video_replies


@pytest.fixture
def scope(monkeypatch):
    monkeypatch.setenv("COCO_HOSTED_VIDEO", "1")
    monkeypatch.setenv("COCO_VIDEO_FOLLOWUPS", "1")
    monkeypatch.setattr(video_replies, "_links", {})
    return video_replies.Scope(12, -100, 77, bot.TopicOwnership("win", "thread", "", "/tmp"))


@pytest.fixture
def video_path(tmp_path):
    path = tmp_path / "test.mp4"
    path.write_bytes(b"sample")
    return path


@pytest.mark.parametrize("field", ["sender", "chat", "thread", "owner"])
async def test_reply_bound_to_exact_scope(scope, video_path, field):
    reply = SimpleNamespace(message_id=2, text=video_replies.HEADER)
    link = video_replies.Link.create(scope, video_path, "an answer")
    video_replies.remember(2, link)
    assert video_replies.resolve(scope, reply) == link
    other = replace(scope.owner, codex_thread_id="new") if field == "owner" else 55
    with pytest.raises(ValueError):
        video_replies.resolve(replace(scope, **{field: other}), reply)


async def test_no_stale_or_unrelated_video(scope, video_path):
    reply = SimpleNamespace(message_id=3, text=video_replies.HEADER)
    link = video_replies.Link.create(scope, video_path, "first")
    video_replies.remember(3, replace(link, expires=0))
    with pytest.raises(ValueError):
        video_replies.resolve(scope, reply)
    video_replies.remember(3, link)
    video_path.write_bytes(b"other content")
    with pytest.raises(ValueError):
        video_replies.resolve(scope, reply)
    assert video_replies.resolve(scope, SimpleNamespace(message_id=50, text="normal")) is None


async def test_reply_rereads_then_explicit_handoff_queues(scope, video_path, monkeypatch):
    manager = bot.session_manager
    monkeypatch.setattr(manager, "get_window_for_thread", lambda *args, **kwargs: "win")
    monkeypatch.setattr(manager, "resolve_topic_binding", lambda *args, **kwargs: scope.owner)
    monkeypatch.setattr(manager, "set_topic_response_mode", lambda *args, **kwargs: None)
    monkeypatch.setattr(manager, "get_window_mention_only", lambda window: False)
    monkeypatch.setattr(manager, "is_coco_control_topic", lambda *args, **kwargs: False)
    monkeypatch.setattr(manager, "is_window_external_turn_active", lambda window: True)
    monkeypatch.setattr(bot, "capture_topic_ownership", lambda *args: scope.owner)
    monkeypatch.setattr(bot, "_set_hourglass_reaction", AsyncMock())
    monkeypatch.setattr(bot, "sync_queued_topic_dock", AsyncMock())
    monkeypatch.setattr(bot, "queued_topic_input_count", lambda *args: 0)
    monkeypatch.setattr(bot, "_is_queued_topic_drain_active", lambda *args: False)
    queued = []
    monkeypatch.setattr(bot, "enqueue_queued_topic_input", lambda *args, **kwargs: queued.append((args, kwargs)))
    sent = [SimpleNamespace(message_id=51), SimpleNamespace(message_id=52)]
    monkeypatch.setattr(bot, "safe_reply", AsyncMock(side_effect=sent))
    analyze = AsyncMock(side_effect=["first result", "second result"])
    monkeypatch.setattr(bot.native_video, "analyze_video", analyze)
    message = SimpleNamespace(chat_id=scope.chat, message_id=31, from_user=SimpleNamespace(id=scope.sender))
    args = {
        "message": message, "context": SimpleNamespace(bot=object(), user_data={}),
        "user_id": scope.sender, "thread_id": scope.thread, "chat_id": scope.chat,
    }
    await bot._hosted_video_reply(**args, owner=scope.owner, path=video_path, steer_target=None, question="Describe")
    message.reply_to_message = sent[0]
    message.text = "What happened at 4s?"
    await bot._forward_topic_text_message(**args, text="What happened at 4s?")
    assert analyze.await_args.args[0] == video_path
    assert "first result" in analyze.await_args.args[1]
    assert not queued
    message.reply_to_message = sent[1]
    message.text = "交给 Codex：写成文档"
    await bot._forward_topic_text_message(**args, text="交给 Codex：写成文档")
    assert analyze.await_count == 2
    assert len(queued) == 1
    assert "second result" in queued[0][0][2]
    assert "写成文档" in queued[0][0][2]
    assert str(video_path) not in queued[0][0][2]
    assert queued[0][1]["topic_ownership"] == scope.owner
