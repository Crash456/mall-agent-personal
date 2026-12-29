from datetime import datetime

from pydantic import BaseModel

type ConfigurationValue = str | int | float | bool


class OrderHistoryEntry(BaseModel):
    order_id: str
    purchased_at: datetime
    product_id: str
    product_name: str
    category_id: str
    configuration: dict[str, ConfigurationValue]


class BrowsingEntry(BaseModel):
    browsed_at: datetime
    product_id: str
    product_name: str
