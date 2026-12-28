from typing import Literal

from pydantic import BaseModel, Field


class CartItem(BaseModel):
    sku: str
    name: str
    quantity: int = Field(gt=0)


class Cart(BaseModel):
    mock: Literal[True] = True
    items: list[CartItem]
