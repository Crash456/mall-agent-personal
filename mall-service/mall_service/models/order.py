from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ConfirmOrder(BaseModel):
    sku: str = Field(min_length=1, max_length=64)
    quantity: int = Field(gt=0, strict=True)
    unit_price: int = Field(ge=0, strict=True)


class Order(ConfirmOrder):
    id: UUID
    name: str
    total: int
    status: Literal["pending_payment", "paid"]
