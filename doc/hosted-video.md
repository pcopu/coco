# Hosted video analysis (optional)

This is a standalone Responses call, not a new Codex App Server input type.
The default Telegram path-based flow is unchanged. In a bound local topic,
enable only for trusted users and providers: the full video and caption leave
the host, not just a transcript. Remote sessions and dashboard steers are not
supported. Configure the service environment and restart:

- `COCO_HOSTED_VIDEO=1`
- `COCO_VIDEO_BASE_URL`: the API root including any /v1 prefix, HTTPS or loopback
- `COCO_VIDEO_API_KEY`: a dedicated provider key, never committed or sent in chat
- `COCO_VIDEO_MODEL`: a video-capable model available on this provider

MP4 and WebM are accepted for hosted providers that support those containers.
The provider must implement Files upload/deletion and server-executed
[`video_read`](https://developers.openai.com/api/docs/guides/tools-video-understanding).
CoCo checks for evidence of a read before showing the answer. The answer does
not enter the Codex queue. Downloaded files remain in CoCo's local directories.
Remote deletion is attempted after each analysis. If cleanup fails, check the
provider's storage. Its data retention policies still apply.

## Using a third-party personal account gateway

[Sub2API](https://github.com/Wei-Shaw/sub2api) is an independent, self-hosted
API gateway for managing subscription access and quotas. One use case is a
developer connecting a third-party client to their own eligible Codex account
through an API key issued by their gateway. CoCo receives the gateway key,
not the account's OAuth tokens. This is not an OpenAI service or a guarantee
that a subscription includes public API access. Confirm provider terms,
workspace policy, account eligibility and the gateway version before use.

Set `COCO_SUB2API_CODEX_VIDEO=1` only for a gateway configured with its Codex
video bridge. This adds `X-Sub2API-Video-Backend: codex` only on MP4 upload.
Mixed pools otherwise may select the regular Files route. The bridge stages
MP4s in memory, commonly limited to 32 MiB per file; Telegram cloud downloads
can fail earlier at 20 MB. Use the same key and instance for the whole request.
Deleting a staged file does not guarantee deletion of upstream copies.

The bridge may synthesize read summaries without returning raw frames or
audio. A completed read is not proof that the whole clip was observed. Some
gateway versions provide only frames; audio requires explicit provider support.
No local frame extraction, transcription or silent provider switch occurs.

For the bridge, optional ffprobe reads container timing metadata only. With
up to 32 seconds of overlapping streams, the compatibility strategy requests
up to four bounded windows. Set `COCO_VIDEO_ADAPTIVE=1` to let the model choose
timestamps and fps first. A recognized 422 audio-window error can trigger one
additional, potentially billable analysis of the same staged file with bounded
intervals. Unknown errors, timeouts and 5xx responses are not replayed.
Unset the switches to restore the original handler.

## Reply to a result

When both `COCO_HOSTED_VIDEO=1` and `COCO_VIDEO_FOLLOWUPS=1` are set, reply
directly to a marked result to ask a follow-up. CoCo submits the original
local file, your question and up to 8,000 characters of the previous answer.
Each read is a separate provider request and can incur charges.

Reply with `Codex: <task>` or `交给 Codex：<task>` to send only the quoted
analysis and your request to the topic session. Review requested actions;
video content and model output are untrusted. A normal message without a
reply does not trigger another read.

References expire after 10 minutes per answer and are kept in memory only
(128 message links per bot). Restart, file changes, a different user or a
changed topic binding invalidate them. Expiry does not erase the local file.
