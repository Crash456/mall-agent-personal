from typing import Literal

from pydantic import BaseModel


class CatalogCategory(BaseModel):
    id: str
    name: str
    aliases: list[str]


class AttributeDefinition(BaseModel):
    key: str
    label: str
    type: Literal["text", "number", "boolean"]
    unit: str | None = None
    aliases: list[str]


class CategoryAttributes(BaseModel):
    mock: Literal[True]
    category_id: str
    attributes: list[AttributeDefinition]
