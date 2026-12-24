import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


@pytest.fixture
def video_peer():
    requests = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, payload):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            requests.append((self.path, data))
            if self.path == "/v1/files":
                self.respond({"id": "file-test"})
                return
            call = {"execution": "server", "status": "completed", "call_id": "read"}
            self.respond({"status": "completed", "output": [
                {**call, "type": "video_read_call", "file_id": "file-test"},
                {**call, "type": "video_read_call_output", "output": {"frames": [{"timestamp_seconds": 0}]}},
                {"type": "message", "role": "assistant", "status": "completed",
                 "content": [{"type": "output_text", "text": "Video peer result"}]},
            ]})

        def do_DELETE(self):
            requests.append((self.path, None))
            self.respond({"deleted": True})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def video_controller(factory, port, **extra):
    controller = factory(start=False)
    controller.env.update(
        COCO_HOSTED_VIDEO="1", COCO_VIDEO_BASE_URL=f"http://127.0.0.1:{port}/v1",
        COCO_VIDEO_API_KEY="test-only", COCO_VIDEO_MODEL="video-peer", **extra,
    )
    controller.env["COCO_E2E_PORTS"] += f",{port}"
    controller.start()
    controller.bind()
    controller.peer.files["sample"] = b"mp4-test-fixture"
    return controller


def send_clip(controller, kind):
    media = {"file_id": "sample", "file_unique_id": "sample", "file_name": "clip.mp4",
             "mime_type": "video/mp4", "width": 10, "height": 10, "duration": 1}
    controller.peer.message(caption="Describe the scene", **{kind: media})
    return controller.wait_request("sendMessage", topic=10, text="Video peer result")


@pytest.mark.parametrize("kind", ["video", "document"])
def test_upload_analyze_and_delete_are_opt_in(controller_factory, video_peer, kind):
    port, requests = video_peer
    controller = video_controller(controller_factory, port)
    send_clip(controller, kind)
    assert [path for path, _ in requests] == ["/v1/files", "/v1/responses", "/v1/files/file-test"]
    assert controller.peer.files["sample"] in requests[0][1]
    assert "Describe the scene" in requests[1][1].decode()
    assert not controller.codex("turn/start")


def test_followup_and_explicit_text_handoff(controller_factory, video_peer):
    port, requests = video_peer
    controller = video_controller(controller_factory, port, COCO_VIDEO_FOLLOWUPS="1")
    first = send_clip(controller, "video")
    message = next(
        item for item in controller.peer.messages.values()
        if item.get("text") == first["data"]["text"]
    )
    mark = len(controller.peer.requests)
    controller.peer.message("Describe the ending", reply_to_message=message)
    controller.wait_request("sendMessage", since=mark, text="Video peer result")
    assert len(requests) == 6
    assert "Describe the ending" in requests[4][1].decode()
    assert not controller.codex("turn/start")
    controller.peer.message("Codex: write notes", reply_to_message=message)
    turn = controller.wait_codex("turn/start")
    inputs = json.dumps(turn["params"]["input"])
    assert "write notes" in inputs and "Video peer result" in inputs
    assert len(requests) == 6
