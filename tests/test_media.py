from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from app.core.config import settings
from app.core.storage import LocalStorage, get_storage
from app.main import app
from app.modules.media import service as media_service

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 64


@pytest.fixture
def media_root(tmp_path: Path) -> Iterator[Path]:
    """Store uploads in a temporary folder instead of ./media."""
    storage = LocalStorage(tmp_path, settings.media_base_url)
    app.dependency_overrides[get_storage] = lambda: storage
    yield tmp_path
    app.dependency_overrides.pop(get_storage, None)


async def _upload(client: AsyncClient, headers: dict[str, str], data: bytes, name: str) -> Any:
    files = {"file": (name, data, "application/octet-stream")}
    return await client.post("/media/images", files=files, headers=headers)


@pytest.mark.parametrize(("data", "content_type", "ext"), [
    (PNG, "image/png", "png"), (JPEG, "image/jpeg", "jpg"), (WEBP, "image/webp", "webp"),
])  # fmt: skip
async def test_staff_can_upload_images(
    client: AsyncClient, people: dict[str, Any], media_root: Path,
    data: bytes, content_type: str, ext: str,
) -> None:  # fmt: skip
    # The type comes from the bytes, not from the filename the browser sent.
    response = await _upload(client, people["admin_h"], data, "photo.gif")
    assert response.status_code == 201
    media = response.json()["data"]
    assert media["content_type"] == content_type
    assert media["original_filename"] == "photo.gif"
    assert media["size_bytes"] == len(data)
    assert media["uploaded_by_id"] == str(people["admin"].id)

    key = media["url"].removeprefix(f"{settings.media_base_url}/")
    assert key.startswith("images/") and key.endswith(f".{ext}")
    assert (media_root / key).read_bytes() == data


async def test_files_that_are_not_images_are_rejected(
    client: AsyncClient, people: dict[str, Any], media_root: Path
) -> None:
    response = await _upload(client, people["director_h"], b"<svg onload=alert(1)>", "x.png")
    assert response.status_code == 415
    assert response.json()["status"] == "error"
    assert list(media_root.rglob("*.*")) == []


async def test_oversized_images_are_rejected(
    client: AsyncClient, people: dict[str, Any], media_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    monkeypatch.setattr(media_service, "MAX_IMAGE_BYTES", 32)
    response = await _upload(client, people["admin_h"], PNG, "big.png")
    assert response.status_code == 413
    assert list(media_root.rglob("*.*")) == []


async def test_only_staff_can_upload(
    client: AsyncClient, people: dict[str, Any], media_root: Path
) -> None:
    assert (await _upload(client, people["patient_h"], PNG, "a.png")).status_code == 403
    assert (await _upload(client, {}, PNG, "a.png")).status_code == 401


async def test_list_images(client: AsyncClient, people: dict[str, Any], media_root: Path) -> None:
    await _upload(client, people["admin_h"], PNG, "a.png")
    await _upload(client, people["director_h"], JPEG, "b.jpg")

    everything = await client.get("/media/images", headers=people["admin_h"])
    assert everything.json()["data"]["total"] == 2

    mine = await client.get(
        "/media/images",
        params={"uploaded_by_id": str(people["admin"].id)},
        headers=people["admin_h"],
    )
    assert [m["original_filename"] for m in mine.json()["data"]["items"]] == ["a.png"]
