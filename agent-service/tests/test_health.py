from fastapi.testclient import TestClient
from openai import AsyncOpenAI

from agent_service.core.config import get_settings
from agent_service.main import app
from agent_service.models.purchase_spec import PurchaseSpecSnapshot
from agent_service.services.agent_runtime import build_agent

client = TestClient(app)


def test_health_check() -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "agent-service"
    assert payload["sdk"] == "openai-agents"


def test_agent_runtime_builds() -> None:
    config = get_settings().model
    agent = build_agent(
        config, AsyncOpenAI(api_key="test", base_url=str(config.base_url)), PurchaseSpecSnapshot()
    )

    assert agent.name == "Mall Agent"
    assert [tool.name for tool in agent.tools] == [
        "get_cart",
        "search_products",
        "get_product_inventory",
        "prepare_order",
    ]
