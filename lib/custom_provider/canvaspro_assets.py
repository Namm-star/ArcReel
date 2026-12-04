from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

CANVASPRO_ORIGIN = "https://api.canvasproai.com"
MAX_ASSET_BYTES = 24 * 1024 * 1024
_MEDIA_ID = re.compile(r"media_[a-zA-Z0-9]+")
_IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
_AUDIO_MIME = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4"}


def uses_canvaspro_assets(base_url: str) -> bool:
    url = urlsplit(base_url)
    return url.scheme == "https" and url.netloc.lower() in {"api.canvasproai.com", "api.canvasproai.com:443"}


def _read_image(path: Path) -> tuple[str, bytes, str]:
    return _read_asset(path, _IMAGE_MIME, "images")


def _read_asset(path: Path, mime_types: dict[str, str], kind: str) -> tuple[str, bytes, str]:
    mime = mime_types.get(path.suffix.lower())
    if mime is None:
        raise ValueError(f"CanvasProAI reference {kind} must use one of: {', '.join(mime_types)}")
    with path.open("rb") as file:
        content = file.read(MAX_ASSET_BYTES + 1)
    if not content or len(content) > MAX_ASSET_BYTES:
        raise ValueError(f"CanvasProAI reference {kind} must be between 1 byte and 24 MiB")
    return path.name, content, mime


def _response(response: httpx.Response, operation: str) -> dict:
    if not response.is_success:
        raise ValueError(f"CanvasProAI temporary asset {operation} failed (HTTP {response.status_code})")
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError(f"CanvasProAI temporary asset {operation} returned an invalid response")
    return data


async def upload_canvaspro_image(path: Path, api_key: str) -> str:
    return await _upload_asset(await asyncio.to_thread(_read_image, path), api_key)


async def upload_canvaspro_audio(path: Path, api_key: str) -> str:
    return await _upload_asset(await asyncio.to_thread(_read_asset, path, _AUDIO_MIME, "audio"), api_key)


async def _upload_asset(asset: tuple[str, bytes, str], api_key: str) -> str:
    async with httpx.AsyncClient(
        base_url=CANVASPRO_ORIGIN, headers={"Authorization": f"Bearer {api_key}"}, timeout=45, follow_redirects=False
    ) as client:
        uploaded = _response(await client.post("/v1/media/assets", files={"file": asset}), "upload")
        media_id = uploaded.get("id")
        if not isinstance(media_id, str) or not _MEDIA_ID.fullmatch(media_id):
            raise ValueError("CanvasProAI temporary asset upload did not return a valid media ID")
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            info = _response(await client.get(f"/v1/media/assets/{media_id}"), "status check")
            state = info.get("state")
            if state == "ready":
                url = info.get("url")
                if not isinstance(url, str) or not uses_canvaspro_assets(url):
                    raise ValueError("CanvasProAI did not return a valid temporary asset URL")
                return url
            if state not in {"queued", "processing", "uploading"}:
                raise ValueError("CanvasProAI temporary asset could not be prepared")
            await asyncio.sleep(2)
    raise ValueError("CanvasProAI temporary asset did not become ready in time")
