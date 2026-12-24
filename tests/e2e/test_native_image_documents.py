"""Observe native document routing at the Telegram and Codex boundaries."""

from pathlib import Path

from .harness import eventually
from .test_attachments import PNG


def test_native_image_documents_respect_mentions_and_send_original_bytes(controller_factory):
    controller = controller_factory(start=False)
    controller.env["COCO_NATIVE_IMAGE_DOCUMENTS"] = "1"
    controller.start()
    binding = controller.bind()
    controller.peer.message("/mentions on")
    controller.wait_request("sendMessage", topic=10, text="Mention-only mode is now")

    controller.peer.files["scan"] = PNG
    document = {
        "file_id": "scan", "file_unique_id": "scan", "file_name": "scan.png",
        "mime_type": "image/png", "file_size": len(PNG),
    }
    controller.peer.message(document=document, caption="Ignore this scan")
    eventually(lambda: controller.requests("downloadFile"), diagnostics=controller.diagnostics)
    caption = "@coco_e2e_bot Review this scan"
    controller.peer.message(document={**document, "file_unique_id": "review"}, caption=caption)
    turn = controller.wait_codex("turn/start")
    controller.wait_request("sendMessage", topic=10, text="E2E answer")

    assert len(controller.requests("downloadFile")) == 2
    assert len(controller.codex("turn/start")) == 1
    assert not controller.codex("turn/steer")
    assert turn["params"]["threadId"] == binding["codex_thread_id"]
    inputs = turn["params"]["input"]
    images = [entry for entry in inputs if entry["type"] == "localImage"]
    assert len(images) == 1
    image_path = Path(images[0]["path"])
    assert image_path.parent == controller.root / "coco" / "documents"
    assert image_path.name.endswith("_review.png")
    assert image_path.read_bytes() == PNG
    text = "\n".join(entry["text"] for entry in inputs if entry["type"] == "text")
    assert caption in text
    assert "image attached:" not in text
