"""Opt-in routing of Telegram image documents through the photo bridge."""

import asyncio
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from coco import bot

LOCAL = bot.TopicOwnership("@local", "codex-thread", "controller", "/workspace")


@pytest.fixture
def upload(monkeypatch, tmp_path):
    chat = SimpleNamespace(id=-100123, type="supergroup", send_action=AsyncMock())
    telegram_file = SimpleNamespace(download_to_drive=AsyncMock())
    document = SimpleNamespace(
        file_name="scan.png", file_unique_id="scan", get_file=AsyncMock(return_value=telegram_file)
    )
    message = SimpleNamespace(chat=chat, message_thread_id=77, document=document, caption="Review")
    update = SimpleNamespace(
        effective_chat=chat, effective_user=SimpleNamespace(id=42), effective_message=message,
    )
    context = SimpleNamespace(bot=SimpleNamespace(username="coco_bot"), user_data={})
    monkeypatch.setenv("COCO_NATIVE_IMAGE_DOCUMENTS", "1")
    monkeypatch.setattr(bot, "_DOCUMENTS_DIR", tmp_path)
    monkeypatch.setattr(bot, "is_user_allowed", Mock(return_value=True))
    monkeypatch.setattr(bot.config, "is_group_allowed", Mock(return_value=True))
    monkeypatch.setattr(bot.config, "session_provider", "codex")
    monkeypatch.setattr(bot, "_local_machine_identity", lambda: ("controller", "Local"))
    monkeypatch.setattr(bot, "capture_topic_ownership", Mock(return_value=LOCAL))
    monkeypatch.setattr(bot, "is_topic_ownership_current", Mock(return_value=True))
    monkeypatch.setattr(bot, "session_manager", Mock())
    bot.session_manager.get_window_mention_only.return_value = False
    monkeypatch.setattr(bot, "clear_status_msg_info", Mock())
    monkeypatch.setattr(bot, "_run_photo_bridge_task", AsyncMock())
    monkeypatch.setattr(bot, "_forward_topic_text_message", AsyncMock())
    monkeypatch.setattr(bot, "_set_eyes_reaction", AsyncMock())
    monkeypatch.setattr(bot, "safe_reply", AsyncMock())
    return update, context


@pytest.mark.parametrize("filename", ["scan.JPG", "scan.jpeg", "scan.png"])
async def test_native_image_documents_use_downloaded_file_and_bound_topic(upload, filename):
    update, context = upload
    message = update.effective_message
    message.document.file_name = filename
    message.caption = None
    await bot.document_handler(update, context)
    await asyncio.sleep(0)

    download = message.document.get_file.return_value.download_to_drive
    download.assert_awaited_once()
    bot._run_photo_bridge_task.assert_awaited_once_with(
        bot=context.bot, user_id=42, chat_id=-100123, thread_id=77,
        window_id=LOCAL.window_id, image_path=download.await_args.args[0],
        prompt="Please analyze this image.", topic_ownership=LOCAL,
    )
    bot._forward_topic_text_message.assert_not_called()
    bot.clear_status_msg_info.assert_called_once_with(42, 77, -100123)
    bot._set_eyes_reaction.assert_awaited_once_with(message)


@pytest.mark.parametrize("reason", ["default", "disabled", "format", "provider", "unbound", "incomplete"])
async def test_native_image_documents_keep_path_hint(upload, monkeypatch, reason):
    update, context = upload
    if reason == "default":
        monkeypatch.delenv("COCO_NATIVE_IMAGE_DOCUMENTS")
    elif reason == "disabled":
        monkeypatch.setenv("COCO_NATIVE_IMAGE_DOCUMENTS", "0")
    elif reason == "format":
        update.effective_message.document.file_name = "scan.webp"
    elif reason == "provider":
        monkeypatch.setattr(bot.config, "session_provider", "other")
    elif reason == "unbound":
        bot.capture_topic_ownership.return_value = None
    elif reason == "incomplete":
        bot.capture_topic_ownership.return_value = replace(LOCAL, codex_thread_id="", cwd="")
    await bot.document_handler(update, context)

    bot._run_photo_bridge_task.assert_not_called()
    bot._forward_topic_text_message.assert_awaited_once()
    assert bot._forward_topic_text_message.await_args.kwargs["text"].startswith("Review\n\n(image attached: ")


@pytest.mark.parametrize("caption", [None, "Review", "@coco_bot_extra"])
async def test_native_image_documents_require_explicit_mention_in_mention_mode(upload, caption):
    update, context = upload
    update.effective_message.caption = caption
    bot.session_manager.get_window_mention_only.return_value = True
    await bot.document_handler(update, context)

    bot.session_manager.get_window_mention_only.assert_called_once_with(LOCAL.window_id)
    bot._run_photo_bridge_task.assert_not_called()
    bot._forward_topic_text_message.assert_not_called()
    bot._set_eyes_reaction.assert_not_called()


@pytest.mark.parametrize("remote", [True, False], ids=["remote", "rebound"])
async def test_native_image_documents_reject_remote_or_changed_target(upload, remote):
    update, context = upload
    if remote:
        bot.capture_topic_ownership.return_value = replace(LOCAL, machine_id="other")
    else:
        bot.is_topic_ownership_current.return_value = False
    await bot.document_handler(update, context)

    assert update.effective_message.document.get_file.await_count == (0 if remote else 1)
    bot.safe_reply.assert_awaited_once()
    bot._run_photo_bridge_task.assert_not_called()
    bot._forward_topic_text_message.assert_not_called()


async def test_native_image_documents_preserve_pending_dashboard_steer(upload, monkeypatch):
    update, context = upload
    update.effective_message.message_thread_id = bot.GENERAL_TOPIC_THREAD_ID
    monkeypatch.setattr(bot, "_ensure_default_coco_general_control", Mock())
    bot.session_manager.get_coco_control_topic.return_value = bot.CocoControlTopic(
        99, bot.GENERAL_TOPIC_THREAD_ID, -100123
    )
    context.user_data["_coco_dashboard_steer"] = {
        "owner_user_id": 42, "chat_id": -100123, "thread_id": 77,
        "created_at": bot.time.monotonic(), "ownership": asdict(LOCAL),
    }
    await bot.document_handler(update, context)

    assert "_coco_dashboard_steer" not in context.user_data
    bot._run_photo_bridge_task.assert_not_called()
    forwarded = bot._forward_topic_text_message.await_args.kwargs
    assert forwarded["pending_steer_target"] == bot._PendingDashboardSteerTarget(42, 77, LOCAL)
    assert "image attached:" in forwarded["text"]
