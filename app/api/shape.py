from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Column


class Shape(BaseModel):
    model_config = ConfigDict(extra="forbid")


def one_of(column: Column) -> type:
    return Literal[tuple(column.type.enums)]
