"""Observe attachment failures and WebM routing through the Telegram and Codex peers."""

import json

import pytest

from .telegram_peer import TOKEN


def test_oversized_document_gets_safe_feedback(controller):
    controller.bind()

    class OversizedFileHandler(controller.peer.server.RequestHandlerClass):
        """Return HTTP 400 for getFile so Telegram's client reads the error description."""

        def send_response(self, code, message=None):
            if self.path.endswith("/getFile"):
                code = 400
            super().send_response(code, message)

    controller.peer.server.RequestHandlerClass = OversizedFileHandler
    controller.peer.fail_next(
        "getFile", description=f"Bad Request: File is too big: /bot{TOKEN}/private/report.pdf"
    )
    controller.peer.message(document={
        "file_id": "large", "file_unique_id": "large", "file_name": "report.pdf",
    })
    reply = controller.wait_request("sendMessage", topic=10, text="smaller file")
    assert "file too large" in reply["data"]["text"]
    assert "E2E" not in reply["data"]["text"]
    assert "private" not in reply["data"]["text"]
    assert not controller.requests("downloadFile")
    assert not controller.codex("turn/start")


def test_missing_video_download_stops_before_dispatch(controller):
    controller.bind()
    controller.peer.message(video={
        "file_id": "missing", "file_unique_id": "missing", "width": 1, "height": 1, "duration": 1,
    })
    reply = controller.wait_request("sendMessage", topic=10, text="download failed")
    assert "resend" in reply["data"]["text"]
    assert len(controller.requests("getFile")) == 1
    assert not controller.codex("turn/start")


@pytest.mark.parametrize("filename,mime,prompt", [
    ("clip.webm", "video/webm", "video"),
    ("clip", "Video/WebM; codecs=vp9", "video"),
    ("sound.webm", "audio/webm", "document"),
    ("unknown.webm", "application/octet-stream", "document"),
])
def test_webm_document_prompt(controller, filename, mime, prompt):
    controller.bind()
    controller.peer.files["webm"] = b"webm-fixture"
    controller.peer.message(caption="Check this", document={
        "file_id": "webm", "file_unique_id": "webm", "file_name": filename, "mime_type": mime,
    })
    turn = controller.wait_codex("turn/start")
    content = json.dumps(turn["params"]["input"])
    assert "Check this" in content
    assert f"User uploaded a {prompt}:" in content
    saved, = (controller.root / "coco/documents").glob("*_webm.webm")
    assert str(saved) in content
    assert saved.read_bytes() == controller.peer.files["webm"]
