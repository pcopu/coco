"""Drive the experimental tool through Telegram and real JSON-RPC stdio."""

import io
import json
import re

import av

from .harness import eventually


def test_inspect_clip_preserves_turn_and_refuses_stale_turn(controller_factory):
    controller = controller_factory(start=False)
    controller.env["COCO_DYNAMIC_VIDEO"] = "1"
    controller.start()
    binding = controller.bind()
    tools = controller.wait_codex("thread/start")["params"]["dynamicTools"]
    assert any(tool["name"] == "inspect_clip" for tool in tools)

    payload = io.BytesIO()
    with av.open(payload, "w", format="mp4") as movie:
        stream = movie.add_stream("mpeg4", rate=4)
        stream.width = stream.height = 64
        for index in range(4):
            frame = av.VideoFrame(64, 64, "yuv420p")
            for plane in frame.planes:
                plane.update(bytes([128]) * plane.buffer_size)
            frame.pts = index
            movie.mux(stream.encode(frame))
        movie.mux(stream.encode())
    controller.peer.files["clip"] = payload.getvalue()
    controller.rules({"method": "turn/start", "hold": True})
    controller.peer.message(
        caption="Describe the video", video={
            "file_id": "clip", "file_unique_id": "short", "duration": 1,
            "width": 64, "height": 64, "mime_type": "video/mp4",
        },
    )
    turn = controller.wait_codex("turn/start", timeout=20)
    prompt = json.dumps(turn["params"]["input"])
    assert "Describe the video" in prompt and str(controller.root / "coco/videos") not in prompt
    clip = re.search(r"clip_id=([a-f0-9]+)", prompt).group(1)
    reply = eventually(lambda: next((
        row["payload"] for row in controller.codex(direction="out")
        if row["payload"].get("id") == turn["id"]
    ), None))
    turn_id = reply["result"]["turn"]["id"]

    def read(target, request_id):
        controller.emit("item/tool/call", {
            "threadId": binding["codex_thread_id"], "turnId": target, "callId": request_id,
            "tool": "inspect_clip", "arguments": {
                "clip_id": clip, "start": 0, "end": 1, "fps": 1, "audio": False, "frames": True,
            },
        }, request_id=request_id)
        return eventually(lambda: next((
            row["payload"]["result"] for row in controller.codex()
            if row["payload"].get("id") == request_id
        ), None), timeout=20, diagnostics=controller.diagnostics)

    assert not read("wrong-turn", "deny")["success"]
    result = read(turn_id, "read")
    assert result["success"]
    assert any(
        item.get("imageUrl", "").startswith("data:image/jpeg;base64,")
        for item in result["contentItems"]
    )
    controller.complete(turn, "Read finished")
    controller.wait_request("sendMessage", text="Read finished")
    assert len(controller.codex("turn/start")) == 1
