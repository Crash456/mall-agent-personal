from typing import Literal

from pydantic import BaseModel, Field


class Product(BaseModel):
    sku: str
    name: str
    price: int = Field(ge=0, description="Price in CNY")
    stock: int = Field(ge=0)
    category_id: str
    condition: Literal["全新", "二手", "翻新"]
    attributes: dict[str, str | int | float | bool] = Field(default_factory=dict)
