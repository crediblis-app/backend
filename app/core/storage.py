"""File storage behind small interfaces, so backends can change without touching callers.

Two kinds of storage:
- Public (`get_storage`): images for public pages. Every object has a permanent public URL.
- Private (`get_private_storage`): sensitive documents such as professionals' licences.
  Nothing is publicly readable; callers hand out short-lived signed links instead.

Each has a "local" backend (development) and an "s3" backend (AWS or any S3-compatible service).
"""

import asyncio
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from urllib.parse import quote

import boto3
import jwt
from botocore.config import Config

from app.core.config import Settings, settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

# Keys are random and never reused, so browsers and CDNs may cache public objects forever.
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"
PRIVATE_CACHE_CONTROL = "private, no-store"
_FILE_LINK_AUDIENCE = "private-file"


class Storage(Protocol):
    async def save(self, key: str, data: bytes, content_type: str) -> None: ...

    async def delete(self, key: str) -> None: ...

    def url(self, key: str) -> str: ...


class PrivateStorage(Protocol):
    async def save(self, key: str, data: bytes, content_type: str) -> None: ...

    async def delete(self, key: str) -> None: ...

    def signed_url(self, key: str, *, filename: str, expires_in: int) -> str:
        """A link that works for `expires_in` seconds, then stops working."""
        ...


class _LocalFiles:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(f"Invalid storage key: {key!r}")
        return path

    async def save(self, key: str, data: bytes, content_type: str) -> None:
        path = self.path(key)

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        await asyncio.to_thread(_write)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self.path(key).unlink, missing_ok=True)


class LocalStorage(_LocalFiles):
    """Writes files under `root`; they are served publicly at `base_url`."""

    def __init__(self, root: str | Path, base_url: str) -> None:
        super().__init__(root)
        self.base_url = base_url.rstrip("/")

    def url(self, key: str) -> str:
        return f"{self.base_url}/{key}"


class LocalPrivateStorage(_LocalFiles):
    """Keeps files under `root`, which is never served directly. A signed link is a URL to the
    API's `/files/{token}` endpoint, where the token is a signed, expiring reference to the key.
    """

    def __init__(self, root: str | Path, download_base_url: str, secret: str) -> None:
        super().__init__(root)
        self.download_base_url = download_base_url.rstrip("/")
        self._secret = secret

    def signed_url(self, key: str, *, filename: str, expires_in: int) -> str:
        claims = {
            "key": key,
            "fn": filename,
            "aud": _FILE_LINK_AUDIENCE,
            "exp": datetime.now(UTC) + timedelta(seconds=expires_in),
        }
        token = jwt.encode(claims, self._secret, algorithm="HS256")
        return f"{self.download_base_url}/{token}"

    def resolve_token(self, token: str) -> tuple[Path, str] | None:
        """(file path, download filename) for a valid, unexpired token; None otherwise."""
        try:
            claims = jwt.decode(
                token, self._secret, algorithms=["HS256"], audience=_FILE_LINK_AUDIENCE
            )
            path = self.path(str(claims["key"]))
        except (jwt.InvalidTokenError, KeyError, ValueError):
            return None
        return path, str(claims.get("fn") or path.name)


class S3Storage:
    """Stores objects in an S3 bucket.

    Public buckets: objects must be publicly readable (bucket policy or a CDN), because their
    URLs go straight into public pages. Private buckets: use `signed_url` only.
    boto3 is synchronous, so calls run in a worker thread to keep the event loop free.
    """

    def __init__(
        self,
        client: "S3Client",
        bucket: str,
        public_base_url: str,
        cache_control: str = IMMUTABLE_CACHE_CONTROL,
    ) -> None:
        self._client = client
        self.bucket = bucket
        self.public_base_url = public_base_url.rstrip("/")
        self.cache_control = cache_control

    @classmethod
    def from_settings(cls, config: Settings, *, private: bool = False) -> "S3Storage":
        bucket = config.private_s3_bucket if private else config.s3_bucket
        if not (bucket and config.s3_region):  # Settings validation guarantees this
            raise RuntimeError("S3 storage needs a bucket and S3_REGION")
        secret = config.aws_secret_access_key
        client = boto3.client(
            "s3",
            region_name=config.s3_region,
            endpoint_url=config.s3_endpoint_url or None,
            aws_access_key_id=config.aws_access_key_id or None,
            aws_secret_access_key=secret.get_secret_value() if secret else None,
            config=Config(retries={"mode": "standard", "max_attempts": 3}),
        )
        return cls(
            client,
            bucket,
            _default_public_base_url(config, bucket),
            PRIVATE_CACHE_CONTROL if private else IMMUTABLE_CACHE_CONTROL,
        )

    async def save(self, key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            CacheControl=self.cache_control,
        )

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._client.delete_object, Bucket=self.bucket, Key=key)

    def url(self, key: str) -> str:
        return f"{self.public_base_url}/{quote(key)}"

    def signed_url(self, key: str, *, filename: str, expires_in: int) -> str:
        safe_name = filename.replace('"', "")
        return self._client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ResponseContentDisposition": f'inline; filename="{safe_name}"',
            },
            ExpiresIn=expires_in,
        )


def _default_public_base_url(config: Settings, bucket: str) -> str:
    """Where objects can be fetched publicly, unless a CDN is configured.

    S3-compatible services (Neon, R2, MinIO) serve objects at `<endpoint>/<bucket>/<key>`;
    AWS itself at `https://<bucket>.s3.<region>.amazonaws.com/<key>`.
    """
    if config.s3_public_base_url:
        return config.s3_public_base_url
    if config.s3_endpoint_url:
        return f"{config.s3_endpoint_url.rstrip('/')}/{bucket}"
    return f"https://{bucket}.s3.{config.s3_region}.amazonaws.com"


def build_storage(config: Settings) -> Storage:
    if config.storage_backend == "s3":
        return S3Storage.from_settings(config)
    return LocalStorage(config.media_root, config.media_base_url)


def build_private_storage(config: Settings) -> PrivateStorage:
    if config.storage_backend == "s3":
        return S3Storage.from_settings(config, private=True)
    download_base = f"{config.api_base_url.rstrip('/')}{config.api_v1_prefix}/files"
    return LocalPrivateStorage(config.private_media_root, download_base, config.jwt_secret_key)


@lru_cache
def get_storage() -> Storage:
    """FastAPI dependency (and plain function) returning the public storage backend."""
    return build_storage(settings)


@lru_cache
def get_private_storage() -> PrivateStorage:
    """FastAPI dependency (and plain function) returning the private storage backend."""
    return build_private_storage(settings)
