from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.locations.data import NIGERIA_STATES_AND_LGAS
from app.modules.locations.service import seed_locations

# Official LGA counts per state (774 in total).
EXPECTED_LGA_COUNTS = {
    "Abia": 17, "Adamawa": 21, "Akwa Ibom": 31, "Anambra": 21, "Bauchi": 20, "Bayelsa": 8,
    "Benue": 23, "Borno": 27, "Cross River": 18, "Delta": 25, "Ebonyi": 13, "Edo": 18,
    "Ekiti": 16, "Enugu": 17, "Federal Capital Territory": 6, "Gombe": 11, "Imo": 27,
    "Jigawa": 27, "Kaduna": 23, "Kano": 44, "Katsina": 34, "Kebbi": 21, "Kogi": 21,
    "Kwara": 16, "Lagos": 20, "Nasarawa": 13, "Niger": 25, "Ogun": 20, "Ondo": 18,
    "Osun": 30, "Oyo": 33, "Plateau": 17, "Rivers": 23, "Sokoto": 23, "Taraba": 16,
    "Yobe": 17, "Zamfara": 14,
}  # fmt: skip


def test_reference_data_matches_official_counts() -> None:
    counts = {state: len(lgas) for state, lgas in NIGERIA_STATES_AND_LGAS.items()}
    assert counts == EXPECTED_LGA_COUNTS
    assert sum(counts.values()) == 774


def test_reference_data_has_no_duplicate_lgas_within_a_state() -> None:
    for state, lgas in NIGERIA_STATES_AND_LGAS.items():
        assert len(set(lgas)) == len(lgas), f"duplicate LGA in {state}"


async def test_seeding_is_idempotent(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory() as db:
        assert await seed_locations(db) == (37, 774)
    async with session_factory() as db:
        assert await seed_locations(db) == (0, 0)


async def test_public_state_and_lga_endpoints(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    async with session_factory() as db:
        await seed_locations(db)

    states = (await client.get("/locations/states")).json()["data"]
    assert len(states) == 37
    assert [s["name"] for s in states] == sorted(s["name"] for s in states)

    lagos = next(s for s in states if s["name"] == "Lagos")
    lgas = (await client.get(f"/locations/states/{lagos['id']}/lgas")).json()["data"]
    assert len(lgas) == 20
    assert "Ikeja" in {lga["name"] for lga in lgas}


async def test_lgas_for_unknown_state_returns_404(client: AsyncClient) -> None:
    response = await client.get("/locations/states/9999/lgas")
    assert response.status_code == 404
    assert response.json()["status"] == "error"
