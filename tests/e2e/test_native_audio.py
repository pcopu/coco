from pathlib import Path


def test_voice_note_is_a_structured_turn(controller_factory):
    controller = controller_factory(start=False)
    controller.env["COCO_NATIVE_AUDIO"] = "1"
    controller.start()
    controller.bind()
    controller.peer.files["recording"] = b"voice fixture"
    controller.peer.message(voice={
        "file_id": "recording", "file_unique_id": "note", "duration": 1,
        "mime_type": "audio/ogg", "file_size": 13,
    })
    inputs = controller.wait_codex("turn/start", timeout=15)["params"]["input"]
    paths = [Path(item["path"]) for item in inputs if item["type"] == "localAudio"]
    assert len(paths) == 1
    assert paths[0].suffix == ".ogg"
    assert paths[0].read_bytes() == b"voice fixture"
