import json
from pathlib import Path

from .test_attachments import PNG


def test_photo_waits_behind_queued_text_and_keeps_its_bytes(controller):
    controller.bind()
    controller.rules({"method": "turn/start", "hold": True})
    controller.peer.message("running")
    running = controller.wait_codex("turn/start")
    controller.peer.message("/q earlier text")
    controller.wait_request("sendMessage", text="earlier text")
    controller.peer.files["queued-image"] = PNG
    controller.peer.message(
        caption="later photo",
        photo=[{"file_id": "queued-image", "file_unique_id": "photo", "width": 1, "height": 1}],
    )
    controller.wait_request("editMessageText", text="later photo")
    assert not controller.codex("turn/steer")
    controller.complete(running, "running complete")
    earlier = controller.wait_codex("turn/start", count=2)
    assert "earlier text" in json.dumps(earlier["params"]["input"])
    controller.complete(earlier, "text complete")
    later = controller.wait_codex("turn/start", count=3)
    inputs = later["params"]["input"]
    assert "later photo" in json.dumps(inputs)
    images = [part for part in inputs if part["type"] == "localImage"]
    assert len(images) == 1
    assert Path(images[0]["path"]).read_bytes() == PNG
    controller.complete(later, "photo complete")
