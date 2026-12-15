"""Load Nigeria's states and LGAs into the database. Safe to run repeatedly.

Usage:
    uv run python -m app.scripts.seed_locations
"""

import asyncio

from app.core.database import SessionLocal
from app.modules.locations.service import seed_locations


async def _seed() -> None:
    async with SessionLocal() as db:
        states_added, lgas_added = await seed_locations(db)
    print(f"Seeded {states_added} new states and {lgas_added} new LGAs.")


def main() -> None:
    asyncio.run(_seed())


if __name__ == "__main__":
    main()
