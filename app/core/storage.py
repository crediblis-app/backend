"""File storage behind a small interface, so the backend can change without touching callers.

`get_storage` picks the backend from `settings.storage_backend`:
- "local": files on disk, served by the app itself. Development only.
- "s3": AWS S3 or any S3-compatible service.
"""

import asyncio
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from urllib.parse import quote

import boto3
from botocore.config import Config

from app.core.config import Settings, settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

# Keys are random and never reused, so browsers and CDNs may cache objects forever.
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"


class Storage(Protocol):
    async def save(self, key: str, data: bytes, content_type: str) -> None: ...

    async def delete(self, key: str) -> None: ...

    def url(self, key: str) -> str: ...


class LocalStorage:
    """Writes files under `root`; they are served publicly at `base_url`."""

    def __init__(self, root: str | Path, base_url: str) -> None:
        self.root = Path(root).resolve()
        self.base_url = base_url.rstrip("/")

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(f"Invalid storage key: {key!r}")
        return path

    async def save(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        await asyncio.to_thread(_write)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, missing_ok=True)

    def url(self, key: str) -> str:
        return f"{self.base_url}/{key}"


class S3Storage:
    """Stores objects in an S3 bucket. Objects must be publicly readable (bucket policy or a
    CDN in front), because their URLs are put straight into public pages.

    boto3 is synchronous, so calls run in a worker thread to keep the event loop free.
    """

    def __init__(self, client: "S3Client", bucket: str, public_base_url: str) -> None:
        self._client = client
        self.bucket = bucket
        self.public_base_url = public_base_url.rstrip("/")

    @classmethod
    def from_settings(cls, config: Settings) -> "S3Storage":
        if not (config.s3_bucket and config.s3_region):
            raise RuntimeError("S3 storage needs S3_BUCKET and S3_REGION")
        secret = config.aws_secret_access_key
        client = boto3.client(
            "s3",
            region_name=config.s3_region,
            endpoint_url=config.s3_endpoint_url or None,
            aws_access_key_id=config.aws_access_key_id or None,
            aws_secret_access_key=secret.get_secret_value() if secret else None,
            config=Config(retries={"mode": "standard", "max_attempts": 3}),
        )
        return cls(client, config.s3_bucket, _default_public_base_url(config))

    async def save(self, key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            CacheControl=IMMUTABLE_CACHE_CONTROL,
        )

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._client.delete_object, Bucket=self.bucket, Key=key)

    def url(self, key: str) -> str:
        return f"{self.public_base_url}/{quote(key)}"


def _default_public_base_url(config: Settings) -> str:
    """Where objects can be fetched publicly, unless a CDN is configured.

    S3-compatible services (Neon, R2, MinIO) serve objects at `<endpoint>/<bucket>/<key>`;
    AWS itself at `https://<bucket>.s3.<region>.amazonaws.com/<key>`.
    """
    if config.s3_public_base_url:
        return config.s3_public_base_url
    if config.s3_endpoint_url:
        return f"{config.s3_endpoint_url.rstrip('/')}/{config.s3_bucket}"
    return f"https://{config.s3_bucket}.s3.{config.s3_region}.amazonaws.com"


def build_storage(config: Settings) -> Storage:
    if config.storage_backend == "s3":
        return S3Storage.from_settings(config)
    return LocalStorage(config.media_root, config.media_base_url)


@lru_cache
def get_storage() -> Storage:
    """FastAPI dependency (and plain function) returning the configured storage backend."""
    return build_storage(settings)
