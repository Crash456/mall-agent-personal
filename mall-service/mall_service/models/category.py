from typing import Literal

from pydantic import BaseModel


class Category(BaseModel):
    id: str
    name: str
    aliases: list[str]


class CategoryAttribute(BaseModel):
    key: str
    label: str
    type: Literal["text", "number", "boolean"]
    unit: str | None = None
    aliases: list[str]


class CategoryAttributes(BaseModel):
    mock: Literal[True] = True
    category_id: str
    attributes: list[CategoryAttribute]
