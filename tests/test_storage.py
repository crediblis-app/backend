from collections.abc import Iterator
from typing import Any, Final
from urllib.parse import parse_qs, urlparse

import boto3
import pytest
from moto import mock_aws
from pydantic import ValidationError

from app.core.config import Settings
from app.core.db_url import engine_options, normalize_database_url
from app.core.storage import LocalStorage, S3Storage, build_storage

BUCKET = "crediblis-test-media"
PRIVATE = "crediblis-test-private"
REGION: Final = "eu-west-2"


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {"jwt_secret_key": "x" * 32, "_env_file": None}
    return Settings(**(base | overrides))


@pytest.fixture
def s3() -> Iterator[Any]:
    """A fake S3 (moto), so tests never touch a real bucket."""
    with mock_aws():
        client = boto3.client("s3", region_name=REGION)
        client.create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION}
        )
        yield client


async def test_s3_storage_saves_and_deletes_objects(s3: Any) -> None:
    storage = S3Storage(s3, BUCKET, "https://cdn.example.com/")

    await storage.save("images/2026/12/abc.png", b"png-bytes", "image/png")
    stored = s3.get_object(Bucket=BUCKET, Key="images/2026/12/abc.png")
    assert stored["Body"].read() == b"png-bytes"
    assert stored["ContentType"] == "image/png"
    assert stored["CacheControl"] == "public, max-age=31536000, immutable"
    assert storage.url("images/2026/12/abc.png") == "https://cdn.example.com/images/2026/12/abc.png"

    await storage.delete("images/2026/12/abc.png")
    assert s3.list_objects_v2(Bucket=BUCKET)["KeyCount"] == 0


def test_build_storage_from_settings(s3: Any) -> None:
    local = build_storage(_settings())
    assert isinstance(local, LocalStorage)

    storage = build_storage(
        _settings(
            storage_backend="s3", s3_bucket=BUCKET, private_s3_bucket=PRIVATE, s3_region=REGION
        )
    )
    assert isinstance(storage, S3Storage)
    assert storage.url("a b.png") == f"https://{BUCKET}.s3.{REGION}.amazonaws.com/a%20b.png"

    neon = build_storage(
        _settings(
            storage_backend="s3", s3_bucket=BUCKET, private_s3_bucket=PRIVATE, s3_region=REGION,
            s3_endpoint_url="https://br-x.storage.us-east-2.aws.neon.tech/",
        )
    )  # fmt: skip
    assert neon.url("x.png") == f"https://br-x.storage.us-east-2.aws.neon.tech/{BUCKET}/x.png"

    cdn = build_storage(
        _settings(
            storage_backend="s3", s3_bucket=BUCKET, private_s3_bucket=PRIVATE, s3_region=REGION,
            s3_public_base_url="https://media.crediblis.example",
        )
    )  # fmt: skip
    assert cdn.url("x.png") == "https://media.crediblis.example/x.png"


def test_standard_aws_variable_names_are_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    # Providers such as Neon hand out config with these names.
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://storage.example.com")
    monkeypatch.setenv("AWS_REGION", REGION)
    monkeypatch.setenv("BUCKET_NAME", BUCKET)
    monkeypatch.setenv("PRIVATE_S3_BUCKET", PRIVATE)
    config = _settings(storage_backend="s3")
    assert (config.s3_endpoint_url, config.s3_region, config.s3_bucket) == (
        "https://storage.example.com", REGION, BUCKET,
    )  # fmt: skip


def test_settings_errors_never_echo_values() -> None:
    with pytest.raises(ValidationError) as exc_info:
        _settings(storage_backend="s3", aws_secret_access_key="super-secret-value")
    assert "super-secret-value" not in str(exc_info.value)


def test_s3_settings_are_validated() -> None:
    with pytest.raises(ValidationError, match="S3_BUCKET and S3_REGION"):
        _settings(storage_backend="s3", s3_bucket=BUCKET)
    with pytest.raises(ValidationError, match="or neither"):
        _settings(aws_access_key_id="AKIA-only-half")


def test_provider_database_urls_are_converted_for_asyncpg() -> None:
    neon = (
        "postgresql://u:p@ep-x-pooler.eu.aws.neon.tech/db?sslmode=require&channel_binding=require"
    )
    url = normalize_database_url(neon)
    assert url == "postgresql+asyncpg://u:p@ep-x-pooler.eu.aws.neon.tech/db?ssl=require"
    assert engine_options(url)["connect_args"]["statement_cache_size"] == 0

    assert normalize_database_url("postgres://u:p@h/db") == "postgresql+asyncpg://u:p@h/db"
    assert normalize_database_url("sqlite+aiosqlite://") == "sqlite+aiosqlite://"
    assert engine_options("postgresql+asyncpg://u:p@direct-host/db") == {}


async def test_private_s3_storage_uses_signed_links(s3: Any) -> None:
    from app.core.storage import build_private_storage

    private_bucket = PRIVATE
    s3.create_bucket(
        Bucket=private_bucket, CreateBucketConfiguration={"LocationConstraint": REGION}
    )
    storage = build_private_storage(
        _settings(
            storage_backend="s3", s3_bucket=BUCKET, private_s3_bucket=private_bucket,
            s3_region=REGION,
            aws_access_key_id="testing", aws_secret_access_key="testing",
        )
    )  # fmt: skip
    assert isinstance(storage, S3Storage)

    await storage.save("professionals/p1/licence.pdf", b"%PDF-1.7", "application/pdf")
    stored = s3.head_object(Bucket=private_bucket, Key="professionals/p1/licence.pdf")
    assert stored["CacheControl"] == "private, no-store"

    url = storage.signed_url("professionals/p1/licence.pdf", filename="licence.pdf", expires_in=60)
    query = parse_qs(urlparse(url).query)
    assert urlparse(url).path.endswith("/professionals/p1/licence.pdf")
    assert query["X-Amz-Expires"] == ["60"]
    assert query["X-Amz-Signature"]
    assert query["response-content-disposition"] == ['inline; filename="licence.pdf"']


def test_private_storage_settings_are_validated() -> None:
    with pytest.raises(ValidationError, match="PRIVATE_S3_BUCKET"):
        _settings(storage_backend="s3", s3_bucket=BUCKET, s3_region=REGION)
    with pytest.raises(ValidationError, match="must not be the public"):
        _settings(
            storage_backend="s3", s3_bucket=BUCKET, private_s3_bucket=BUCKET, s3_region=REGION,
        )  # fmt: skip
