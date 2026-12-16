from typing import Any

from httpx import AsyncClient

MANAGE = "/manage/health-hub/articles"
BODY = "<h2>Signs</h2><p>Fever, chills and headache.</p><p>See a doctor early.</p>"


async def _draft(client: AsyncClient, headers: dict[str, str], **fields: Any) -> dict[str, Any]:
    body = {"title": "Malaria: What to Know", "body": BODY}
    response = await client.post(MANAGE, json=body | fields, headers=headers)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


async def _publish(client: AsyncClient, headers: dict[str, str], article_id: str) -> Any:
    return await client.post(f"{MANAGE}/{article_id}/publish", headers=headers)


async def test_draft_publish_flow(client: AsyncClient, people: dict[str, Any]) -> None:
    draft = await _draft(client, people["admin_h"])
    assert draft["status"] == "draft"
    assert draft["slug"] == "malaria-what-to-know"
    assert draft["author"]["id"] == str(people["admin"].id)
    assert draft["published_at"] is None

    # Drafts are invisible to the public.
    assert (await client.get("/health-hub/articles")).json()["data"]["total"] == 0
    assert (await client.get("/health-hub/articles/malaria-what-to-know")).status_code == 404

    published = await _publish(client, people["admin_h"], draft["id"])
    assert published.status_code == 200
    assert published.json()["data"]["status"] == "published"
    assert published.json()["data"]["published_at"] is not None

    page = (await client.get("/health-hub/articles")).json()["data"]
    [item] = page["items"]
    assert item["summary"] == "Signs Fever, chills and headache. See a doctor early."
    assert item["reading_minutes"] == 1
    assert "body" not in item
    assert item["author"] == {"first_name": "Ada", "last_name": "Obi"}  # no email in public

    article = (await client.get("/health-hub/articles/malaria-what-to-know")).json()["data"]
    assert article["body"] == BODY


async def test_body_is_sanitised(client: AsyncClient, people: dict[str, Any]) -> None:
    draft = await _draft(
        client, people["admin_h"], body='<p onmouseover="x()">Hi</p><script>steal()</script>'
    )
    assert draft["body"] == "<p>Hi</p>"


async def test_empty_articles_cannot_be_published(
    client: AsyncClient, people: dict[str, Any]
) -> None:
    draft = await _draft(client, people["admin_h"], body="<p>  </p>")
    response = await _publish(client, people["admin_h"], draft["id"])
    assert response.status_code == 400
    assert response.json()["message"] == "Add some content before publishing"


async def test_only_the_author_or_director_can_change_an_article(
    client: AsyncClient, people: dict[str, Any]
) -> None:
    draft = await _draft(client, people["admin_h"])
    url = f"{MANAGE}/{draft['id']}"

    other = people["admin2_h"]
    assert (await client.patch(url, json={"title": "Hijacked"}, headers=other)).status_code == 403
    assert (await _publish(client, other, draft["id"])).status_code == 403
    assert (await client.delete(url, headers=other)).status_code == 403
    # Other admins can still read it, so they don't write the same article twice.
    assert (await client.get(url, headers=other)).status_code == 200

    edited = await client.patch(url, json={"excerpt": "Edited"}, headers=people["director_h"])
    assert edited.status_code == 200
    assert (await _publish(client, people["director_h"], draft["id"])).status_code == 200

    patient = people["patient_h"]
    assert (await client.post(MANAGE, json={"title": "Nope"}, headers=patient)).status_code == 403


async def test_slug_is_locked_once_published(client: AsyncClient, people: dict[str, Any]) -> None:
    draft = await _draft(client, people["admin_h"])
    url, headers = f"{MANAGE}/{draft['id']}", people["admin_h"]

    renamed = await client.patch(url, json={"slug": "malaria-guide"}, headers=headers)
    assert renamed.json()["data"]["slug"] == "malaria-guide"

    await _publish(client, headers, draft["id"])
    await client.post(f"{url}/unpublish", headers=headers)
    locked = await client.patch(url, json={"slug": "another"}, headers=headers)
    assert locked.status_code == 400

    # The title can still change; the link stays the same.
    retitled = await client.patch(url, json={"title": "Malaria in 2027"}, headers=headers)
    assert retitled.json()["data"]["slug"] == "malaria-guide"


async def test_duplicate_titles_get_unique_slugs(
    client: AsyncClient, people: dict[str, Any]
) -> None:
    first = await _draft(client, people["admin_h"])
    second = await _draft(client, people["admin2_h"])
    assert (first["slug"], second["slug"]) == ("malaria-what-to-know", "malaria-what-to-know-2")


async def test_unpublish_and_delete(client: AsyncClient, people: dict[str, Any]) -> None:
    draft = await _draft(client, people["admin_h"])
    url, headers = f"{MANAGE}/{draft['id']}", people["admin_h"]
    await _publish(client, headers, draft["id"])

    assert (await client.delete(url, headers=headers)).status_code == 400  # unpublish first
    unpublished = await client.post(f"{url}/unpublish", headers=headers)
    assert unpublished.json()["data"]["status"] == "draft"
    assert (await client.get("/health-hub/articles")).json()["data"]["total"] == 0

    deleted = await client.delete(url, headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["data"] is None
    assert (await client.get(url, headers=headers)).status_code == 404


async def test_categories_and_filters(client: AsyncClient, people: dict[str, Any]) -> None:
    categories = "/manage/health-hub/categories"
    headers = people["admin_h"]
    created = await client.post(categories, json={"name": "Maternal Health"}, headers=headers)
    assert created.status_code == 201
    category = created.json()["data"]
    assert category["slug"] == "maternal-health"

    duplicate = await client.post(categories, json={"name": "maternal health"}, headers=headers)
    assert duplicate.status_code == 409
    renamed = await client.patch(
        f"{categories}/{category['id']}", json={"name": "Mother & Child"}, headers=headers
    )
    assert renamed.json()["data"]["slug"] == "maternal-health"  # links keep working

    in_category = await _draft(
        client, headers, title="Antenatal Visits", category_id=category["id"]
    )
    other = await _draft(client, headers, title="Malaria Prevention")
    for article in (in_category, other):
        await _publish(client, headers, article["id"])

    by_category = await client.get("/health-hub/articles", params={"category": "maternal-health"})
    assert [a["title"] for a in by_category.json()["data"]["items"]] == ["Antenatal Visits"]
    by_search = await client.get("/health-hub/articles", params={"q": "MALARIA"})
    assert [a["title"] for a in by_search.json()["data"]["items"]] == ["Malaria Prevention"]

    public_categories = (await client.get("/health-hub/categories")).json()["data"]
    assert [c["name"] for c in public_categories] == ["Mother & Child"]

    drafts = await client.get(MANAGE, params={"status": "draft"}, headers=headers)
    assert drafts.json()["data"]["total"] == 0
    unknown = await client.post(
        MANAGE, json={"title": "X y z", "category_id": 999}, headers=headers
    )
    assert unknown.status_code == 404


async def test_publishing_is_audited(client: AsyncClient, people: dict[str, Any]) -> None:
    draft = await _draft(client, people["admin_h"])
    await _publish(client, people["admin_h"], draft["id"])
    logs = await client.get(
        "/audit-logs", params={"action": "article.published"}, headers=people["director_h"]
    )
    [entry] = logs.json()["data"]["items"]
    assert entry["entity_id"] == draft["id"]
    assert entry["actor_id"] == str(people["admin"].id)
