import base64
from pathlib import Path

import httpx
import pytest

from arcreel_market_core.video_backend_contract import VideoGenerationRequest
from lib.backends.image_backends.base import ImageGenerationRequest, ReferenceImage
from lib.custom_provider.builtin_definitions import builtin_definitions
from lib.custom_provider.canvaspro_assets import CANVASPRO_ORIGIN
from lib.custom_provider.declarative_backend import DeclarativeRuntimeError, DeclarativeVideoBackend
from lib.custom_provider.declarative_image_backend import DeclarativeImageBackend
from tests.factories import image_bytes
from tests.fakes import PNG_BYTES, bounded_poll_clock
from tests.http_capture import capture_http, only_request, request_json


@pytest.mark.parametrize("with_reference", [False, True])
async def test_canvaspro_image_selects_submit_path_and_downloads_protected_result(tmp_path, with_reference):
    reference = tmp_path / "reference.png"
    reference.write_bytes(PNG_BYTES)
    asset = f"{CANVASPRO_ORIGIN}/v1/media/assets/media_123/content?token=fake"
    artifact = "/v1/tasks/task_123/artifacts/image/content"
    action = "edits" if with_reference else "generations"
    with capture_http() as router, bounded_poll_clock():
        upload = router.post(f"{CANVASPRO_ORIGIN}/v1/media/assets").respond(202, json={"id": "media_123"})
        ready = router.get(f"{CANVASPRO_ORIGIN}/v1/media/assets/media_123").respond(
            200, json={"state": "ready", "url": asset}
        )
        submit = router.post(f"{CANVASPRO_ORIGIN}/hc/v1/images/{action}").respond(202, json={"task_id": "task_123"})
        router.get(f"{CANVASPRO_ORIGIN}/hc/v1/images/tasks/task_123").respond(
            200, json={"status": "succeeded", "data": [{"url": artifact}]}
        )
        download = router.get(f"{CANVASPRO_ORIGIN}{artifact}").respond(200, content=PNG_BYTES)

        backend = DeclarativeImageBackend(
            api_key="fixture",
            base_url=CANVASPRO_ORIGIN,
            model="sample-image",
            provider="custom-1",
            definition=builtin_definitions()["canvaspro-hc-image"],
        )
        result = await backend.generate(
            ImageGenerationRequest(
                prompt="A paper boat",
                output_path=tmp_path / "out.png",
                aspect_ratio="1:1",
                image_size="1K",
                reference_images=[ReferenceImage(path=str(reference))] if with_reference else [],
            )
        )

    body = request_json(only_request(submit))
    assert body == {
        "model": "sample-image",
        "prompt": "A paper boat",
        "size": "1024x1024",
        "n": 1,
        **({"image": [asset]} if with_reference else {}),
    }
    assert upload.call_count == ready.call_count == int(with_reference)
    if with_reference:
        assert b'name="file"' in only_request(upload).content
        assert only_request(upload).headers["Authorization"] == "Bearer fixture"
    assert only_request(download).headers["Authorization"] == "Bearer fixture"
    assert result.image_path.read_bytes() == PNG_BYTES


async def test_canvaspro_video_uses_first_frame_and_polls_original_job(tmp_path: Path):
    reference = tmp_path / "frame.png"
    reference.write_bytes(PNG_BYTES)
    asset = f"{CANVASPRO_ORIGIN}/v1/media/assets/media_frame/content?token=fake"
    artifact = "/v1/tasks/task_video/artifacts/video/content"
    with capture_http() as router, bounded_poll_clock():
        router.post(f"{CANVASPRO_ORIGIN}/v1/media/assets").respond(202, json={"id": "media_frame"})
        router.get(f"{CANVASPRO_ORIGIN}/v1/media/assets/media_frame").respond(
            200, json={"state": "ready", "url": asset}
        )
        submit = router.post(f"{CANVASPRO_ORIGIN}/hc-cn/v1/video/tasks").respond(202, json={"task_id": "task_video"})
        router.get(f"{CANVASPRO_ORIGIN}/hc-cn/v1/video/tasks/task_video").mock(
            side_effect=[
                httpx.Response(200, json={"status": "processing"}),
                httpx.Response(200, json={"status": "succeeded", "video_url": artifact}),
            ]
        )
        router.get(f"{CANVASPRO_ORIGIN}{artifact}").respond(200, content=b"video")
        backend = DeclarativeVideoBackend(
            api_key="fixture",
            base_url=CANVASPRO_ORIGIN,
            model="sample-video",
            provider="custom-1",
            definition=builtin_definitions()["canvaspro-hccn-video"],
        )
        result = await backend.generate(
            VideoGenerationRequest(
                prompt="A paper boat",
                output_path=tmp_path / "out.mp4",
                start_image=reference,
                aspect_ratio="16:9",
                duration_seconds=5,
                resolution="720p",
                generate_audio=False,
            )
        )

    body = request_json(only_request(submit))
    assert body["content"] == [
        {"type": "text", "text": "A paper boat"},
        {"type": "image_url", "image_url": {"url": asset}, "role": "first_frame"},
    ]
    assert body["generate_audio"] is False
    assert result.task_id == "task_video"
    assert result.video_path.read_bytes() == b"video"


async def test_canvaspro_failed_asset_does_not_submit_generation(tmp_path: Path):
    reference = tmp_path / "invalid.png"
    reference.write_bytes(PNG_BYTES)
    with capture_http() as router:
        router.post(f"{CANVASPRO_ORIGIN}/v1/media/assets").respond(202, json={"id": "media_bad"})
        router.get(f"{CANVASPRO_ORIGIN}/v1/media/assets/media_bad").respond(200, json={"state": "failed"})
        backend = DeclarativeImageBackend(
            api_key="fixture",
            base_url=CANVASPRO_ORIGIN,
            model="sample-image",
            provider="custom-1",
            definition=builtin_definitions()["canvaspro-hc-image"],
        )
        with pytest.raises(DeclarativeRuntimeError, match="temporary asset could not be prepared"):
            await backend.generate(
                ImageGenerationRequest(
                    prompt="A paper boat",
                    output_path=tmp_path / "out.png",
                    reference_images=[ReferenceImage(path=str(reference))],
                )
            )


@pytest.mark.parametrize(
    ("endpoint", "submit_path", "poll_path", "multipart"),
    [
        ("canvaspro-kr-image", "/kr/v1/images/edits", "/kr/v1/images/tasks", True),
        ("canvaspro-kr-gemini-image", "/kr/gemini/v1/images/generations", "/kr/gemini/v1/images/tasks", False),
    ],
)
async def test_canvaspro_kr_edits_use_their_native_image_transport(
    tmp_path, endpoint, submit_path, poll_path, multipart
):
    reference = tmp_path / "reference.png"
    local_image = image_bytes(5)
    reference.write_bytes(local_image)
    asset = f"{CANVASPRO_ORIGIN}/v1/media/assets/media_123/content"
    artifact = "/v1/tasks/one/artifacts/image/content"
    with capture_http() as router, bounded_poll_clock():
        upload = router.post(f"{CANVASPRO_ORIGIN}/v1/media/assets").respond(202, json={"id": "media_123"})
        router.get(f"{CANVASPRO_ORIGIN}/v1/media/assets/media_123").respond(200, json={"state": "ready", "url": asset})
        submit = router.post(f"{CANVASPRO_ORIGIN}{submit_path}").respond(202, json={"task_id": "one"})
        router.get(f"{CANVASPRO_ORIGIN}{poll_path}/one").respond(
            200, json={"status": "succeeded", "data": [{"url": artifact}]}
        )
        router.get(f"{CANVASPRO_ORIGIN}{artifact}").respond(200, content=PNG_BYTES)
        backend = DeclarativeImageBackend(
            api_key="fixture",
            base_url=CANVASPRO_ORIGIN,
            model="sample",
            provider="custom-1",
            definition=builtin_definitions()[endpoint],
        )
        await backend.generate(
            ImageGenerationRequest(
                prompt="A paper boat",
                output_path=tmp_path / "out.png",
                reference_images=[ReferenceImage(path=str(reference))],
            )
        )

    request = only_request(submit)
    assert upload.call_count == int(multipart)
    if multipart:
        assert request.headers["Content-Type"].startswith("multipart/form-data;")
        assert b'name="image_url[]"' in request.content
        assert asset.encode() in request.content
    else:
        assert request_json(request)["contents"][0]["parts"] == [
            {"text": "A paper boat"},
            {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(local_image).decode()}},
        ]


async def test_canvaspro_aistars_serializes_first_and_last_frames(tmp_path):
    frame = tmp_path / "frame.png"
    frame.write_bytes(PNG_BYTES)
    asset = f"{CANVASPRO_ORIGIN}/v1/media/assets/media_frame/content"
    artifact = "/v1/tasks/video/artifacts/video-0/content"
    with capture_http() as router, bounded_poll_clock():
        router.post(f"{CANVASPRO_ORIGIN}/v1/media/assets").respond(202, json={"id": "media_frame"})
        router.get(f"{CANVASPRO_ORIGIN}/v1/media/assets/media_frame").respond(
            200, json={"state": "ready", "url": asset}
        )
        submit = router.post(f"{CANVASPRO_ORIGIN}/aistars/v1/videos").respond(202, json={"id": "video"})
        router.get(f"{CANVASPRO_ORIGIN}/aistars/v1/tasks/video").respond(
            200, json={"status": "completed", "artifacts": [{"type": "video", "content_url": artifact}]}
        )
        download = router.get(f"{CANVASPRO_ORIGIN}{artifact}").respond(200, content=b"video")
        backend = DeclarativeVideoBackend(
            api_key="fixture",
            base_url=CANVASPRO_ORIGIN,
            model="sample",
            provider="custom-1",
            definition=builtin_definitions()["canvaspro-aistars-video"],
        )
        await backend.generate(
            VideoGenerationRequest(
                prompt="A paper boat",
                output_path=tmp_path / "out.mp4",
                start_image=frame,
                end_image=frame,
                aspect_ratio="16:9",
                duration_seconds=5,
                resolution="720p",
            )
        )

    body = request_json(only_request(submit))
    assert body["seconds"] == 5
    assert body["mode"] == "frames2video"
    assert body["images"] == [asset, asset]
    assert only_request(download).headers["Authorization"] == "Bearer fixture"
