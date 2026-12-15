from pydantic import BaseModel, ConfigDict


class StateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class LGARead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    state_id: int
    name: str
