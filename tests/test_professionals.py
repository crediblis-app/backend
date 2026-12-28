import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.email import ConsoleEmailSender
from app.core.exceptions import BadRequestError
from app.core.storage import LocalPrivateStorage, get_private_storage
from app.main import app
from app.modules.locations.models import LGA, State
from app.modules.professionals import service as professionals_service
from app.modules.users.models import User
from tests.conftest import emailed_code

PDF = b"%PDF-1.7\n" + b"0" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
API_PREFIX = "http://localhost:8000/api/v1"
MANAGE = "/manage/professionals"


@pytest.fixture
def private_root(tmp_path: Path) -> Iterator[Path]:
    """Keep private uploads in a temporary folder."""
    storage = LocalPrivateStorage(tmp_path, f"{API_PREFIX}/files", "test-secret-" + "x" * 32)
    app.dependency_overrides[get_private_storage] = lambda: storage
    yield tmp_path
    app.dependency_overrides.pop(get_private_storage, None)


@pytest.fixture
async def places(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    async with session_factory() as db:
        lagos, kano = State(name="Lagos"), State(name="Kano")
        db.add_all([lagos, kano])
        await db.flush()
        ikeja, nassarawa = (
            LGA(state_id=lagos.id, name="Ikeja"),
            LGA(state_id=kano.id, name="Nassarawa"),
        )
        db.add_all([ikeja, nassarawa])
        await db.commit()
        return {"lagos": lagos.id, "kano": kano.id, "ikeja": ikeja.id, "nassarawa": nassarawa.id}


def _registration(places: dict[str, int], **overrides: Any) -> dict[str, Any]:
    body = {
        "email": "tunde@example.com",
        "phone_number": "08050000001",
        "first_name": "Tunde",
        "last_name": "Bello",
        "password": "Str0ngPassw0rd!",
        "profession": "physiotherapist",
        "license_number": "MRTB-12345",
        "years_of_experience": 8,
        "workplace": "LASUTH",
        "state_id": places["lagos"],
        "lga_id": places["ikeja"],
        "address": "24 Afolabi Ogunleye Street, Ikeja",
    }
    return body | overrides


async def _register(
    client: AsyncClient,
    places: dict[str, int],
    mailer: ConsoleEmailSender | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    """Sign up. With a mailer, also verify the email with the code that was sent."""
    payload = _registration(places, **overrides)
    response = await client.post("/professionals/register", json=payload)
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    headers = {"Authorization": f"Bearer {data['tokens']['access_token']}"}
    if mailer is not None:
        code = emailed_code(mailer, payload["email"])
        confirmed = await client.post("/auth/verify-email", json={"code": code}, headers=headers)
        assert confirmed.status_code == 200, confirmed.text
    return {"id": data["professional"]["id"], "h": headers, "body": data["professional"]}


async def _upload(client: AsyncClient, headers: dict[str, str], data: bytes = PDF,
                  kind: str = "licence", name: str = "licence.pdf") -> Any:  # fmt: skip
    return await client.post(
        "/professionals/me/documents",
        data={"kind": kind},
        files={"file": (name, data, "application/octet-stream")},
        headers=headers,
    )


async def _grant(client: AsyncClient, people: dict[str, Any], state_id: int) -> None:
    response = await client.post(
        f"/access/admins/{people['admin'].id}/states",
        json={"state_ids": [state_id]},
        headers=people["director_h"],
    )
    assert response.status_code == 201


# --------------------------------------------------------------------------- registration


async def test_registration_creates_a_pending_application(
    client: AsyncClient, places: dict[str, int], login: Any
) -> None:
    pro = await _register(client, places)
    body = pro["body"]
    assert body["status"] == "pending"
    assert body["user"]["role"] == "professional"
    assert (body["state"]["name"], body["lga"]["name"]) == ("Lagos", "Ikeja")
    assert body["documents"] == []

    me = await client.get("/professionals/me", headers=pro["h"])
    assert me.json()["data"]["id"] == pro["id"]
    # The same credentials work on the normal login endpoint.
    assert await login("tunde@example.com")


async def test_registration_validation(client: AsyncClient, places: dict[str, int]) -> None:
    wrong_lga = await client.post(
        "/professionals/register", json=_registration(places, lga_id=places["nassarawa"])
    )
    assert wrong_lga.status_code == 400
    unknown_state = await client.post(
        "/professionals/register", json=_registration(places, state_id=999, lga_id=None)
    )
    assert unknown_state.status_code == 404
    bad_profession = await client.post(
        "/professionals/register", json=_registration(places, profession="wizard")
    )
    assert bad_profession.status_code == 422

    await _register(client, places)
    duplicate = await client.post(
        "/professionals/register", json=_registration(places, phone_number="08050000009")
    )
    assert duplicate.status_code == 409


async def test_only_professionals_use_the_self_service_endpoints(
    client: AsyncClient, people: dict[str, Any]
) -> None:
    assert (await client.get("/professionals/me", headers=people["patient_h"])).status_code == 403
    assert (await client.get("/professionals/me", headers=people["admin_h"])).status_code == 403


# --------------------------------------------------------------------------- documents


async def test_documents_go_to_private_storage(
    client: AsyncClient, places: dict[str, int], private_root: Path
) -> None:
    pro = await _register(client, places)
    response = await _upload(client, pro["h"])
    assert response.status_code == 201
    [document] = response.json()["data"]["documents"]
    assert (document["kind"], document["content_type"]) == ("licence", "application/pdf")
    assert "url" not in document and "key" not in document  # never exposed

    [stored] = list(private_root.rglob("*.pdf"))
    assert stored.read_bytes() == PDF
    assert stored.parent.name == pro["id"]


async def test_document_validation(
    client: AsyncClient, places: dict[str, int], private_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    pro = await _register(client, places)
    assert (await _upload(client, pro["h"], b"MZ\x90\x00 executable")).status_code == 415
    assert (await _upload(client, pro["h"], kind="selfie")).status_code == 422
    monkeypatch.setattr(professionals_service, "MAX_DOCUMENT_BYTES", 16)
    assert (await _upload(client, pro["h"])).status_code == 413
    assert list(private_root.rglob("*.*")) == []


async def test_documents_can_be_removed_before_verification(
    client: AsyncClient, places: dict[str, int], private_root: Path
) -> None:
    pro = await _register(client, places)
    uploaded = await _upload(client, pro["h"], PNG, kind="government_id", name="id.png")
    document_id = uploaded.json()["data"]["documents"][0]["id"]

    removed = await client.delete(f"/professionals/me/documents/{document_id}", headers=pro["h"])
    assert removed.status_code == 200
    assert removed.json()["data"]["documents"] == []
    assert list(private_root.rglob("*.*")) == []


# --------------------------------------------------------------------------- review


async def test_admins_only_see_professionals_in_their_states(
    client: AsyncClient, places: dict[str, int], people: dict[str, Any]
) -> None:
    pro = await _register(client, places)
    admin_h = people["admin_h"]

    assert (await client.get(MANAGE, headers=admin_h)).json()["data"]["total"] == 0
    assert (await client.get(f"{MANAGE}/{pro['id']}", headers=admin_h)).status_code == 403
    assert (await client.post(f"{MANAGE}/{pro['id']}/verify", headers=admin_h)).status_code == 403

    await _grant(client, people, places["lagos"])
    listed = (await client.get(MANAGE, headers=admin_h)).json()["data"]
    assert [p["id"] for p in listed["items"]] == [pro["id"]]
    # The Director sees every state without any grant.
    director = await client.get(MANAGE, headers=people["director_h"])
    assert director.json()["data"]["total"] == 1
    assert (await client.get(MANAGE, headers=people["patient_h"])).status_code == 403


async def test_full_review_flow(
    client: AsyncClient, places: dict[str, int], people: dict[str, Any], private_root: Path,
    mailer: ConsoleEmailSender,
) -> None:  # fmt: skip
    payload = _registration(places)
    registered = await client.post("/professionals/register", json=payload)
    data = registered.json()["data"]
    pro = {"id": data["professional"]["id"],
           "h": {"Authorization": f"Bearer {data['tokens']['access_token']}"}}  # fmt: skip
    await _grant(client, people, places["lagos"])
    url, admin_h = f"{MANAGE}/{pro['id']}", people["admin_h"]

    no_licence = await client.post(f"{url}/verify", headers=admin_h)
    assert no_licence.status_code == 400
    assert (await client.post(f"{url}/approve", headers=admin_h)).status_code == 400  # not verified

    await _upload(client, pro["h"])
    unconfirmed = await client.post(f"{url}/verify", headers=admin_h)
    assert unconfirmed.status_code == 400
    assert unconfirmed.json()["data"] == {"reason": "email_not_verified"}

    code = emailed_code(mailer, payload["email"])
    confirmed = await client.post("/auth/verify-email", json={"code": code}, headers=pro["h"])
    assert confirmed.status_code == 200
    verified = await client.post(f"{url}/verify", headers=admin_h)
    assert verified.json()["data"]["status"] == "verified"
    assert verified.json()["data"]["verified_by_id"] == str(people["admin"].id)

    approved = await client.post(f"{url}/approve", headers=admin_h)
    body = approved.json()["data"]
    assert (body["status"], body["approved_by_id"]) == ("approved", str(people["admin"].id))

    suspended = await client.post(
        f"{url}/suspend", json={"reason": "Licence expired"}, headers=admin_h
    )
    assert suspended.json()["data"]["status"] == "suspended"
    assert suspended.json()["data"]["status_note"] == "Licence expired"
    reinstated = await client.post(f"{url}/reinstate", headers=admin_h)
    assert reinstated.json()["data"]["status"] == "approved"
    assert reinstated.json()["data"]["status_note"] is None

    logs = await client.get(
        "/audit-logs", params={"entity_type": "professional"}, headers=people["director_h"]
    )
    actions = {entry["action"] for entry in logs.json()["data"]["items"]}
    assert actions == {
        "professional.verified", "professional.approved",
        "professional.suspended", "professional.reinstated",
    }  # fmt: skip


async def test_rejection_and_resubmission(
    client: AsyncClient, places: dict[str, int], people: dict[str, Any], private_root: Path
) -> None:
    pro = await _register(client, places)
    url, director_h = f"{MANAGE}/{pro['id']}", people["director_h"]

    assert (await client.post(f"{url}/reject", json={}, headers=director_h)).status_code == 422
    rejected = await client.post(
        f"{url}/reject", json={"reason": "Licence number does not match the scan"},
        headers=director_h,
    )  # fmt: skip
    assert rejected.json()["data"]["status"] == "rejected"

    me = (await client.get("/professionals/me", headers=pro["h"])).json()["data"]
    assert me["status_note"] == "Licence number does not match the scan"

    no_licence = await client.post("/professionals/me/resubmit", headers=pro["h"])
    assert no_licence.status_code == 400
    await client.patch("/professionals/me", json={"license_number": "MRTB-99999"}, headers=pro["h"])
    await _upload(client, pro["h"])
    resubmitted = await client.post("/professionals/me/resubmit", headers=pro["h"])
    assert resubmitted.json()["data"]["status"] == "pending"
    assert resubmitted.json()["data"]["license_number"] == "MRTB-99999"
    assert (await client.post("/professionals/me/resubmit", headers=pro["h"])).status_code == 400


async def test_checked_details_are_locked_after_verification(
    client: AsyncClient, places: dict[str, int], people: dict[str, Any], private_root: Path,
    mailer: ConsoleEmailSender,
) -> None:  # fmt: skip
    pro = await _register(client, places, mailer)
    await _upload(client, pro["h"])
    await client.post(f"{MANAGE}/{pro['id']}/verify", headers=people["director_h"])

    locked = await client.patch(
        "/professionals/me", json={"license_number": "OTHER-1", "state_id": places["kano"]},
        headers=pro["h"],
    )  # fmt: skip
    assert locked.status_code == 400
    assert {e["field"] for e in locked.json()["data"]} == {"license_number", "state_id"}

    allowed = await client.patch(
        "/professionals/me", json={"workplace": "Reddington Hospital", "years_of_experience": 9},
        headers=pro["h"],
    )  # fmt: skip
    assert allowed.status_code == 200
    assert allowed.json()["data"]["workplace"] == "Reddington Hospital"

    document_id = allowed.json()["data"]["documents"][0]["id"]
    removal = await client.delete(f"/professionals/me/documents/{document_id}", headers=pro["h"])
    assert removal.status_code == 400


async def test_changing_state_clears_or_checks_the_lga(
    client: AsyncClient, places: dict[str, int]
) -> None:
    pro = await _register(client, places)
    moved = await client.patch(
        "/professionals/me", json={"state_id": places["kano"]}, headers=pro["h"]
    )
    assert (moved.json()["data"]["state"]["name"], moved.json()["data"]["lga"]) == ("Kano", None)
    mismatch = await client.patch(
        "/professionals/me", json={"lga_id": places["ikeja"]}, headers=pro["h"]
    )
    assert mismatch.status_code == 400


# --------------------------------------------------------------------------- signed links


async def test_staff_view_documents_through_expiring_links(
    client: AsyncClient, places: dict[str, int], people: dict[str, Any], private_root: Path
) -> None:
    pro = await _register(client, places)
    uploaded = await _upload(client, pro["h"])
    document_id = uploaded.json()["data"]["documents"][0]["id"]
    link_url = f"{MANAGE}/{pro['id']}/documents/{document_id}/link"

    # Admins without access to Lagos can't get a link.
    assert (await client.post(link_url, headers=people["admin_h"])).status_code == 403

    link = await client.post(link_url, headers=people["director_h"])
    assert link.status_code == 200
    signed = link.json()["data"]
    assert signed["expires_in"] == 300
    assert signed["url"].startswith(f"{API_PREFIX}/files/")

    opened = await client.get(signed["url"].removeprefix(API_PREFIX))
    assert opened.status_code == 200
    assert opened.content == PDF
    assert opened.headers["content-type"] == "application/pdf"
    assert opened.headers["cache-control"] == "private, no-store"

    tampered = await client.get(signed["url"].removeprefix(API_PREFIX)[:-4] + "abcd")
    assert tampered.status_code == 404

    logs = await client.get(
        "/audit-logs", params={"action": "professional.document_viewed"},
        headers=people["director_h"],
    )  # fmt: skip
    [entry] = logs.json()["data"]["items"]
    assert entry["details"]["document_id"] == document_id


def test_expired_links_stop_working(tmp_path: Path) -> None:
    storage = LocalPrivateStorage(tmp_path, "http://x/files", "s" * 40)
    (tmp_path / "a.pdf").write_bytes(PDF)
    valid = storage.signed_url("a.pdf", filename="a.pdf", expires_in=60).rsplit("/", 1)[1]
    expired = storage.signed_url("a.pdf", filename="a.pdf", expires_in=-1).rsplit("/", 1)[1]
    assert storage.resolve_token(valid) == (tmp_path.resolve() / "a.pdf", "a.pdf")
    assert storage.resolve_token(expired) is None
    other_secret = LocalPrivateStorage(tmp_path, "http://x/files", "t" * 40)
    assert other_secret.resolve_token(valid) is None


# --------------------------------------------------------------------------- operational helper


async def test_only_approved_active_professionals_are_operational(
    client: AsyncClient, places: dict[str, int], people: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession], private_root: Path,
    mailer: ConsoleEmailSender,
) -> None:  # fmt: skip
    pro = await _register(client, places, mailer)
    url, director_h = f"{MANAGE}/{pro['id']}", people["director_h"]

    async with session_factory() as db:
        with pytest.raises(BadRequestError):
            await professionals_service.get_operational(db, uuid.UUID(pro["body"]["id"]))

    await _upload(client, pro["h"])
    await client.post(f"{url}/verify", headers=director_h)
    await client.post(f"{url}/approve", headers=director_h)
    async with session_factory() as db:
        profile = await professionals_service.get_operational(db, uuid.UUID(pro["body"]["id"]))
        assert profile.is_operational

        user = await db.get(User, profile.user_id)
        assert user is not None
        user.is_active = False
        await db.commit()
        profile = await professionals_service.get_for_staff(db, people["director"], profile.id)
        assert not profile.is_operational
