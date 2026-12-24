from coco.handlers import message_queue as queue
from coco.native_media import NativeAttachment
from coco.session import TopicOwnership


def test_attachment_survives_prepend_and_retains_scope(tmp_path):
    owner = TopicOwnership("win", "thread", "", "/tmp")
    photo = NativeAttachment("image", tmp_path / "photo.jpg")
    queue.enqueue_queued_topic_input(71, 72, "first", -73, 74, topic_ownership=owner, attachment=photo)
    queue.enqueue_queued_topic_input(71, 72, "next", -73, 75, topic_ownership=owner)
    assert queue.pop_queued_topic_input_with_ownership(71, 76, -73) is None
    assert queue.pop_queued_topic_input_with_ownership(71, 72, -74) is None
    item = queue.pop_queued_topic_input_with_ownership(71, 72, -73)
    assert item.legacy_tuple() == ("first", -73, 74)
    queue.prepend_queued_topic_input(
        71, 72, *item.legacy_tuple(), topic_ownership=item.topic_ownership, attachment=item.attachment
    )
    retry = queue.pop_queued_topic_input_with_ownership(71, 72, -73)
    assert retry.topic_ownership == owner
    assert retry.attachment.inputs(retry.text) == [
        {"type": "localImage", "path": str(photo.path)}, {"type": "text", "text": "first"}
    ]
    assert queue.pop_queued_topic_input_with_ownership(71, 72, -73).attachment is None
