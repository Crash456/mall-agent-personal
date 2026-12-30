from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class CartItem(BaseModel):
    sku: str
    name: str
    quantity: int = Field(gt=0)


class Cart(BaseModel):
    mock: Literal[True]
    items: list[CartItem]


class Product(BaseModel):
    sku: str
    name: str
    price: int = Field(ge=0, description="Price in CNY")
    stock: int = Field(ge=0)
    category_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    condition: Literal["全新", "二手", "翻新"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    attributes: dict[str, str | int | float | bool] = Field(
        default_factory=dict, exclude_if=lambda v: not v
    )
    brand: str | None = None
    tags: list[str] = Field(default_factory=list)
    features: list[str] = Field(default_factory=list)
    use_cases: list[str] = Field(default_factory=list)


class ProductSearchResult(BaseModel):
    products: list[Product]


class ConfirmOrder(BaseModel):
    sku: str = Field(min_length=1, max_length=64)
    quantity: int = Field(gt=0, strict=True)
    unit_price: int = Field(ge=0, strict=True)


class Order(ConfirmOrder):
    id: UUID
    name: str
    total: int
    status: Literal["pending_payment", "paid"]
