from collections.abc import Awaitable, Callable
from typing import Any

from httpx import AsyncClient

MakeState = Callable[[str], Awaitable[int]]

CONTACT = {
    "full_name": "Ngozi Eze",
    "email": "ngozi@example.com",
    "subject": "Partnership",
    "message": "I run a pharmacy in Enugu and would like to partner with you.",
}
CORPORATE = {
    "company_name": "Acme Oil Ltd",
    "full_name": "Tunde Bello",
    "email": "hr@acme.example.com",
    "phone_number": "08031234567",
    "company_size": "51-200",
    "message": "We want health checks for our staff across two states.",
}


async def test_public_can_send_a_contact_message(client: AsyncClient) -> None:
    response = await client.post("/enquiries/contact", json=CONTACT)
    assert response.status_code == 201
    assert response.json()["status"] == "success"
    assert response.json()["data"] is None


async def test_corporate_enquiry_validation(client: AsyncClient, make_state: MakeState) -> None:
    missing_phone = {k: v for k, v in CORPORATE.items() if k != "phone_number"}
    assert (await client.post("/enquiries/corporate", json=missing_phone)).status_code == 422
    bad_size = CORPORATE | {"company_size": "lots"}
    assert (await client.post("/enquiries/corporate", json=bad_size)).status_code == 422
    unknown_state = CORPORATE | {"state_id": 9999}
    assert (await client.post("/enquiries/corporate", json=unknown_state)).status_code == 404

    lagos = await make_state("Lagos")
    ok = await client.post("/enquiries/corporate", json=CORPORATE | {"state_id": lagos})
    assert ok.status_code == 201


async def test_staff_list_filter_and_search(client: AsyncClient, people: dict[str, Any]) -> None:
    await client.post("/enquiries/contact", json=CONTACT)
    await client.post("/enquiries/corporate", json=CORPORATE)

    everything = await client.get("/manage/enquiries", headers=people["admin_h"])
    assert everything.json()["data"]["total"] == 2

    corporate = await client.get(
        "/manage/enquiries", params={"kind": "corporate"}, headers=people["admin_h"]
    )
    [item] = corporate.json()["data"]["items"]
    assert item["company_name"] == "Acme Oil Ltd"
    assert item["subject"] == "Corporate enquiry: Acme Oil Ltd"
    assert item["status"] == "new"

    found = await client.get(
        "/manage/enquiries", params={"q": "NGOZI"}, headers=people["director_h"]
    )
    assert [i["email"] for i in found.json()["data"]["items"]] == ["ngozi@example.com"]


async def test_only_staff_can_read_enquiries(client: AsyncClient, people: dict[str, Any]) -> None:
    assert (await client.get("/manage/enquiries", headers=people["patient_h"])).status_code == 403
    assert (await client.get("/manage/enquiries")).status_code == 401


async def test_staff_update_records_who_handled_it(
    client: AsyncClient, people: dict[str, Any]
) -> None:
    await client.post("/enquiries/contact", json=CONTACT)
    listed = await client.get("/manage/enquiries", headers=people["admin_h"])
    enquiry_id = listed.json()["data"]["items"][0]["id"]

    response = await client.patch(
        f"/manage/enquiries/{enquiry_id}",
        json={"status": "in_progress", "staff_note": "Called back, sending proposal"},
        headers=people["admin_h"],
    )
    assert response.status_code == 200
    enquiry = response.json()["data"]
    assert enquiry["status"] == "in_progress"
    assert enquiry["staff_note"] == "Called back, sending proposal"
    assert enquiry["handled_by"]["id"] == str(people["admin"].id)
    assert enquiry["handled_at"] is not None

    closed = await client.get(
        "/manage/enquiries", params={"status": "closed"}, headers=people["admin_h"]
    )
    assert closed.json()["data"]["total"] == 0
