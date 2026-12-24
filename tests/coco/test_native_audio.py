import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from coco import bot, native_media


@pytest.mark.parametrize("steer", [True, False])
def test_audio_requires_both_schemas(monkeypatch, steer):
    def generate(command, **kwargs):
        directory = native_media.Path(command[-1]) / "v2"
        directory.mkdir()
        for method in ("TurnStart", "TurnSteer"):
            available = steer or method == "TurnStart"
            variant = {"properties": {"type": {"enum": ["localAudio" if available else "text"]}}}
            schema = {"definitions": {"UserInput": {"oneOf": [variant]}}}
            (directory / f"{method}Params.json").write_text(json.dumps(schema))

    monkeypatch.setattr(native_media.subprocess, "run", generate)
    assert native_media.supports_audio(f"fake-{steer}") is steer


@pytest.mark.parametrize("suffix", ["wav", "mp3", "m4a", "ogg", "webm"])
async def test_audio_keeps_caption_path_and_owner(monkeypatch, tmp_path, suffix):
    owner = bot.TopicOwnership("win", "thread", "", "/tmp")
    path = tmp_path / f"voice.{suffix}"
    forward = AsyncMock()
    monkeypatch.setattr(bot.config, "session_provider", "codex")
    monkeypatch.setattr(bot, "_forward_topic_text_message", forward)
    monkeypatch.setattr(native_media, "supports_audio", lambda binary: True)
    monkeypatch.setattr(bot.codex_app_server_client, "_resolve_codex_binary", lambda: "fake")
    await bot._forward_native_audio(SimpleNamespace(caption="Listen"), None, 42, 9, -8, owner, path)
    sent = forward.await_args.kwargs
    assert sent["attachment_owner"] == owner
    assert "Listen" in sent["text"]
    assert sent["attachment"].inputs(sent["text"])[0] == {"type": "localAudio", "path": str(path)}


async def test_unsupported_audio_returns_before_dispatch(monkeypatch, tmp_path):
    owner = bot.TopicOwnership("win", "thread", "", "/tmp")
    reply = AsyncMock()
    forward = AsyncMock()
    monkeypatch.setattr(bot.config, "session_provider", "codex")
    monkeypatch.setattr(bot, "safe_reply", reply)
    monkeypatch.setattr(bot, "_forward_topic_text_message", forward)
    monkeypatch.setattr(native_media, "supports_audio", lambda binary: False)
    monkeypatch.setattr(bot.codex_app_server_client, "_resolve_codex_binary", lambda: "fake")
    await bot._forward_native_audio(object(), None, 42, 9, -8, owner, tmp_path / "note.ogg")
    assert "localAudio" in reply.await_args.args[1]
    forward.assert_not_called()
