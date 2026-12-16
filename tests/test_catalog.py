from typing import Any

from httpx import AsyncClient

MANAGE = "/manage/services"


async def _create(client: AsyncClient, headers: dict[str, str], **fields: Any) -> Any:
    body = {"name": "General Consultation", "summary": "See a doctor about any complaint"}
    return await client.post(MANAGE, json=body | fields, headers=headers)


async def test_director_adds_a_service_and_the_public_sees_it(
    client: AsyncClient, people: dict[str, Any]
) -> None:
    created = await _create(
        client, people["director_h"],
        description='<p>Book a GP.</p><script>alert(1)</script>',
    )  # fmt: skip
    assert created.status_code == 201
    service = created.json()["data"]
    assert service["slug"] == "general-consultation"
    assert service["description"] == "<p>Book a GP.</p>"
    assert service["is_active"] is True
    assert "price" not in service  # the admin sets the fee on each booking

    listed = (await client.get("/services")).json()["data"]
    assert [s["slug"] for s in listed] == ["general-consultation"]
    detail = await client.get("/services/general-consultation")
    assert detail.json()["data"]["id"] == service["id"]


async def test_only_the_director_manages_the_catalogue(
    client: AsyncClient, people: dict[str, Any]
) -> None:
    assert (await _create(client, people["admin_h"])).status_code == 403
    assert (await _create(client, people["patient_h"])).status_code == 403
    service_id = (await _create(client, people["director_h"])).json()["data"]["id"]
    update = await client.patch(
        f"{MANAGE}/{service_id}", json={"is_active": False}, headers=people["admin_h"]
    )
    assert update.status_code == 403
    # Admins can still read the full catalogue.
    assert (await client.get(MANAGE, headers=people["admin_h"])).status_code == 200
    assert (await client.get(MANAGE, headers=people["patient_h"])).status_code == 403


async def test_service_names_are_unique_ignoring_case(
    client: AsyncClient, people: dict[str, Any]
) -> None:
    await _create(client, people["director_h"])
    duplicate = await _create(client, people["director_h"], name="general CONSULTATION")
    assert duplicate.status_code == 409


async def test_deactivated_services_leave_the_public_site(
    client: AsyncClient, people: dict[str, Any]
) -> None:
    service_id = (await _create(client, people["director_h"])).json()["data"]["id"]
    response = await client.patch(
        f"{MANAGE}/{service_id}", json={"is_active": False}, headers=people["director_h"]
    )
    assert response.status_code == 200
    assert response.json()["data"]["is_active"] is False

    assert (await client.get("/services")).json()["data"] == []
    assert (await client.get("/services/general-consultation")).status_code == 404

    inactive = await client.get(MANAGE, params={"is_active": "false"}, headers=people["director_h"])
    assert inactive.json()["data"]["total"] == 1


async def test_update_changes_only_the_fields_sent(
    client: AsyncClient, people: dict[str, Any]
) -> None:
    service_id = (await _create(client, people["director_h"])).json()["data"]["id"]
    response = await client.patch(
        f"{MANAGE}/{service_id}",
        json={"name": "GP Consultation", "slug": "gp", "summary": None},
        headers=people["director_h"],
    )
    service = response.json()["data"]
    assert (service["name"], service["slug"]) == ("GP Consultation", "gp")
    assert service["summary"] == "See a doctor about any complaint"  # null ignored

    bad_slug = await client.patch(
        f"{MANAGE}/{service_id}", json={"slug": "Not A Slug"}, headers=people["director_h"]
    )
    assert bad_slug.status_code == 422


async def test_services_are_listed_in_display_order(
    client: AsyncClient, people: dict[str, Any]
) -> None:
    for name, order in (("Physiotherapy", 2), ("Home Visit", 1), ("Dental Care", 2)):
        await _create(client, people["director_h"], name=name, display_order=order)
    listed = (await client.get("/services")).json()["data"]
    assert [s["name"] for s in listed] == ["Home Visit", "Dental Care", "Physiotherapy"]


async def test_unknown_image_is_rejected(client: AsyncClient, people: dict[str, Any]) -> None:
    response = await _create(
        client, people["director_h"], image_id="00000000-0000-0000-0000-000000000000"
    )
    assert response.status_code == 404
    assert response.json()["message"] == "Image not found"
