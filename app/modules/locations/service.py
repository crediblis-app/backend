from collections.abc import Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.modules.locations.data import NIGERIA_STATES_AND_LGAS
from app.modules.locations.models import LGA, State


async def list_states(db: AsyncSession) -> list[State]:
    result = await db.scalars(select(State).order_by(State.name))
    return list(result)


async def get_state(db: AsyncSession, state_id: int) -> State:
    state = await db.get(State, state_id)
    if state is None:
        raise NotFoundError("State not found")
    return state


async def get_states(db: AsyncSession, state_ids: Sequence[int]) -> list[State]:
    """Fetch several states by id, ordered by name. Raises if any id is unknown."""
    result = await db.scalars(select(State).where(State.id.in_(state_ids)).order_by(State.name))
    states = list(result)
    missing = set(state_ids) - {s.id for s in states}
    if missing:
        ids = ", ".join(str(i) for i in sorted(missing))
        raise NotFoundError(f"State not found: {ids}")
    return states


async def list_lgas(db: AsyncSession, state_id: int) -> list[LGA]:
    await get_state(db, state_id)
    result = await db.scalars(select(LGA).where(LGA.state_id == state_id).order_by(LGA.name))
    return list(result)


async def seed_locations(
    db: AsyncSession,
    data: Mapping[str, Sequence[str]] = NIGERIA_STATES_AND_LGAS,
) -> tuple[int, int]:
    """Insert any missing states and LGAs. Safe to run repeatedly.

    Returns (states_added, lgas_added).
    """
    existing_states = {s.name: s for s in await db.scalars(select(State))}
    states_added = 0
    for name in data:
        if name not in existing_states:
            state = State(name=name)
            db.add(state)
            existing_states[name] = state
            states_added += 1
    await db.flush()  # assign ids to new states

    existing_lgas = {(lga.state_id, lga.name) for lga in await db.scalars(select(LGA))}
    lgas_added = 0
    for state_name, lga_names in data.items():
        state_id = existing_states[state_name].id
        for lga_name in lga_names:
            if (state_id, lga_name) not in existing_lgas:
                db.add(LGA(state_id=state_id, name=lga_name))
                lgas_added += 1

    await db.commit()
    return states_added, lgas_added
