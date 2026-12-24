"""Download failures must consume a pending steer without exposing error details."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from telegram.error import BadRequest, NetworkError

import coco.bot as bot


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,handler,stage,error_type,description,expected",
    [
        ("photo", bot.photo_handler, "get_file", BadRequest, "File is too big", "smaller file"),
        ("document", bot.document_handler, "download", BadRequest, "FILE TOO LARGE", "smaller file"),
        ("video", bot.video_handler, "get_file", BadRequest, "Invalid file", "resend"),
        ("audio", bot.audio_handler, "download", NetworkError, "Connection lost", "resend"),
        ("voice", bot.audio_handler, "download", OSError, "Disk full", "resend"),
    ],
)
async def test_failed_attachment_consumes_steer_before_download(
    monkeypatch, caplog, kind, handler, stage, error_type, description, expected
):
    user = SimpleNamespace(id=123)
    chat = SimpleNamespace(id=-100123, type="supergroup", send_action=AsyncMock())
    context = SimpleNamespace(user_data={"_coco_dashboard_steer": {"chat_id": chat.id}})
    control = bot.CocoControlTopic(user.id, bot.GENERAL_TOPIC_THREAD_ID, chat.id)
    ownership = bot.TopicOwnership("@target", "target", "local", "/workspace")
    target = bot._PendingDashboardSteerTarget(user.id, 77, ownership)
    monkeypatch.setattr(bot, "is_user_allowed", lambda _user_id: True)
    monkeypatch.setattr(bot.config, "is_group_allowed", lambda _chat_id: True)
    monkeypatch.setattr(bot, "_ensure_default_coco_general_control", Mock())
    monkeypatch.setattr(bot.session_manager, "get_coco_control_topic", Mock(return_value=control))
    monkeypatch.setattr(bot.session_manager, "set_group_chat_id", Mock())
    monkeypatch.setattr(bot, "_local_machine_identity", lambda: ("local", "Local"))
    monkeypatch.setattr(
        bot, "_resolve_pending_dashboard_steer_attachment_target", Mock(return_value=(target, None))
    )
    monkeypatch.setattr(bot, "safe_reply", AsyncMock())
    monkeypatch.setattr(bot, "_forward_topic_text_message", AsyncMock())
    monkeypatch.setattr(bot, "begin_transcription_bootstrap", Mock())

    error = error_type(f"{description}: https://example.invalid/botPRIVATE_TOKEN /private/upload")
    download = AsyncMock(side_effect=error)
    telegram_file = SimpleNamespace(download_to_drive=download)

    async def get_file():
        assert "_coco_dashboard_steer" not in context.user_data
        if stage == "get_file":
            raise error
        return telegram_file

    media = SimpleNamespace(file_unique_id="upload", get_file=get_file)
    if kind == "document":
        media.file_name = "report.pdf"
    message = SimpleNamespace(
        chat=chat, message_thread_id=control.thread_id, **{kind: [media] if kind == "photo" else media}
    )
    update = SimpleNamespace(
        effective_user=user, effective_chat=chat, effective_message=message, message=message
    )
    await handler(update, context)

    assert "_coco_dashboard_steer" not in context.user_data
    if stage == "download":
        download.assert_awaited_once()
    else:
        download.assert_not_awaited()
    bot.safe_reply.assert_awaited_once()
    reply = bot.safe_reply.await_args.args[1]
    assert expected in reply
    for sensitive in ("PRIVATE_TOKEN", "/private/upload"):
        assert sensitive not in reply
        assert sensitive not in caplog.text
    chat.send_action.assert_not_awaited()
    bot._forward_topic_text_message.assert_not_awaited()
    bot.begin_transcription_bootstrap.assert_not_called()
