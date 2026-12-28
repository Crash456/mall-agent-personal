import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from mall_service.core.config import SERVICE_DIR, get_settings
from mall_service.models.order import ConfirmOrder, Order
from mall_service.repositories import product_repository


class OrderError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code


class OrderRepository:
    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    id TEXT PRIMARY KEY,
                    sku TEXT NOT NULL,
                    name TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    unit_price INTEGER NOT NULL,
                    total INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending_payment', 'paid'))
                )
                """
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.row_factory = sqlite3.Row
            yield connection

    def quantities_ordered(self) -> dict[str, int]:
        with self._connect() as connection:
            return dict(connection.execute("SELECT sku, SUM(quantity) FROM orders GROUP BY sku"))

    def get(self, order_id: UUID) -> Order | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM orders WHERE id = ?", (str(order_id),)).fetchone()
        return Order(**dict(row)) if row is not None else None

    def confirm(self, order_id: UUID, request: ConfirmOrder) -> Order:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            saved = connection.execute(
                "SELECT * FROM orders WHERE id = ?", (str(order_id),)
            ).fetchone()
            if saved is not None:
                if any(saved[key] != value for key, value in request.model_dump().items()):
                    raise OrderError(409, "这张确认卡已生成其他订单，请重新获取确认卡。")
                return Order(**dict(saved))

            product = product_repository.get(request.sku)
            if product is None:
                raise OrderError(404, "找不到该商品，请重新查询。")
            if request.unit_price != product.price:
                raise OrderError(409, "商品价格已变化，请让导购重新生成确认卡。")
            ordered = connection.execute(
                "SELECT COALESCE(SUM(quantity), 0) FROM orders WHERE sku = ?", (product.sku,)
            ).fetchone()[0]
            if request.quantity > product.stock - ordered:
                raise OrderError(409, "模拟库存不足，请让导购调整数量后再试。")

            order = Order(
                id=order_id,
                name=product.name,
                total=product.price * request.quantity,
                status="pending_payment",
                **request.model_dump(),
            )
            connection.execute(
                """
                INSERT INTO orders (id, sku, name, quantity, unit_price, total, status)
                VALUES (:id, :sku, :name, :quantity, :unit_price, :total, :status)
                """,
                order.model_dump(mode="json"),
            )
            return order

    def pay(self, order_id: UUID) -> Order | None:
        with self._connect() as connection:
            row = connection.execute(
                "UPDATE orders SET status = 'paid' WHERE id = ? RETURNING *", (str(order_id),)
            ).fetchone()
            return Order(**dict(row)) if row is not None else None


@lru_cache
def get_order_repository(database_path: Path) -> OrderRepository:
    return OrderRepository(database_path)


def order_repository() -> OrderRepository:
    return get_order_repository(SERVICE_DIR / get_settings().database_path)
