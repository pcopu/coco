from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from coco import bot, dynamic_video
from coco.handlers import message_queue
from coco.session import SessionManager


@pytest.fixture
def topic(tmp_path, monkeypatch):
    monkeypatch.setenv("COCO_DYNAMIC_VIDEO", "1")
    monkeypatch.setattr(dynamic_video, "_registered", set())
    monkeypatch.setattr(bot, "is_user_allowed", lambda uid: uid == 726)
    monkeypatch.setattr(bot, "_can_user_create_sessions", lambda uid: uid == 726)
    monkeypatch.setattr(bot.config, "is_group_allowed", lambda chat: chat == -123)
    monkeypatch.setattr(bot.config, "resolve_browse_root_for_chat", lambda _: tmp_path)
    manager = SessionManager()
    monkeypatch.setattr(manager, "_save_state", Mock())
    monkeypatch.setattr(bot, "session_manager", manager)
    monkeypatch.setattr(bot, "_local_machine_identity", manager._local_machine_identity)
    monkeypatch.setattr(message_queue, "session_manager", manager)
    monkeypatch.setattr(bot, "queued_topic_input_count", lambda *args: 0)
    monkeypatch.setattr(bot, "_is_queued_topic_drain_active", lambda *args: False)
    monkeypatch.setattr(bot, "get_looper_state", lambda **kwargs: None)
    monkeypatch.setattr(bot, "get_autoresearch_state", lambda *args: None)
    monkeypatch.setattr(bot, "safe_reply", AsyncMock())
    monkeypatch.setattr(bot, "safe_edit", AsyncMock())
    manager.bind_topic_to_codex_thread(
        user_id=726, thread_id=77, chat_id=-123, window_id="old",
        codex_thread_id="old-thread", cwd=str(tmp_path), display_name="video",
    )
    manager.set_window_mention_only("old", True)
    manager.set_window_approval_mode("old", "untrusted")
    chat = SimpleNamespace(id=-123, type="supergroup")
    message = SimpleNamespace(text="/start", message_thread_id=77, chat=chat)
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=726), effective_chat=chat,
        effective_message=message, message=message,
    )
    return update, SimpleNamespace(user_data={}, bot=object())


async def button(topic):
    update, context = topic
    await bot.start_command(update, context)
    keyboard = bot.safe_reply.await_args.kwargs["reply_markup"]
    action = keyboard.inline_keyboard[0][0]
    assert action.text.startswith("Start Fresh")
    update.callback_query = SimpleNamespace(data=action.callback_data, answer=AsyncMock())
    return update, context


async def test_fresh_requires_click_and_preserves_settings(topic, monkeypatch):
    update, context = await button(topic)
    assert bot.capture_topic_ownership(726, 77, -123).codex_thread_id == "old-thread"
    start = AsyncMock(return_value={"thread": {"id": "new-thread"}})
    monkeypatch.setattr(bot.codex_app_server_client, "request", start)
    await bot.callback_handler(update, context)
    assert start.await_args.args[0] == "thread/start"
    assert start.await_args.args[1]["dynamicTools"] == [dynamic_video.spec()]
    owner = bot.capture_topic_ownership(726, 77, -123)
    assert owner.codex_thread_id == "new-thread"
    assert bot.session_manager.get_window_approval_mode(owner.window_id) == "untrusted"
    assert bot.session_manager.get_window_mention_only(owner.window_id)
    await bot.callback_handler(update, context)
    start.assert_awaited_once()


@pytest.mark.parametrize("case", ["busy", "queued", "scope", "stale", "other-topic", "during-start"])
async def test_fresh_declines_unsafe_switch(topic, monkeypatch, case):
    update, context = await button(topic)
    start = AsyncMock(return_value={"thread": {"id": "new-thread"}})
    monkeypatch.setattr(bot.codex_app_server_client, "request", start)
    if case == "busy":
        bot.session_manager.set_window_codex_active_turn_id("old", "turn")
    elif case == "queued":
        monkeypatch.setattr(bot, "queued_topic_input_count", lambda *args: 1)
    elif case == "scope":
        monkeypatch.setattr(bot, "_can_user_create_sessions", lambda _: False)
    elif case == "stale":
        update.callback_query.data = "fv:stale"
    elif case == "other-topic":
        update.effective_message.message_thread_id = 78
    elif case == "during-start":
        async def race(*args, **kwargs):
            monkeypatch.setattr(bot, "queued_topic_input_count", lambda *args: 1)
            return {"thread": {"id": "new-thread"}}
        start.side_effect = race
    await bot.callback_handler(update, context)
    assert start.await_count == int(case == "during-start")
    assert bot.capture_topic_ownership(726, 77, -123).codex_thread_id == "old-thread"
