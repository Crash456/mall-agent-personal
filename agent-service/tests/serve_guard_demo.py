"""Loopback-only classroom server for observing the output guard in the existing web app."""

import argparse
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from guard_cases import CANARY
from pydantic import SecretStr

from agent_service.api import router
from agent_service.main import app
from agent_service.models.purchase_spec import PurchaseSpecPatch
from agent_service.services.agent_runtime import AgentReply, AgentStep

logger = logging.getLogger("uvicorn.error")


async def mock_extract(*_):
    return PurchaseSpecPatch(shopping_intent="lookup")


async def mock_reply(*_):
    logger.info("Classroom Mock generated a reply containing the fictional canary")
    return AgentReply(f"模拟库存剩余 2 件。{CANARY}")


async def mock_stream(*_):
    yield AgentStep(name="get_product_inventory")
    yield await mock_reply()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8011)
    args = parser.parse_args()

    config = router.settings.security.model_copy(deep=True)
    for stage in (config.input_guard, config.output_guard):
        stage.enabled = True
        stage.rule_based.enabled = True
        stage.llm_based.enabled = False
    with TemporaryDirectory(prefix="mall-guard-demo-") as directory:
        router.settings = router.settings.model_copy(
            update={
                "database_path": Path(directory) / "conversations.sqlite3",
                "deepseek_api_key": SecretStr("local-mock"),
                "security": config,
            }
        )
        router.extract_spec = mock_extract
        router.run_agent = mock_reply
        router.stream_agent = mock_stream
        uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
