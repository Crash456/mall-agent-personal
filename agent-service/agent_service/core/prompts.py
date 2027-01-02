from pathlib import Path

from agent_service.core.config import SERVICE_DIR

PROMPTS_DIR = SERVICE_DIR / "prompts"


def business_prompt(path: Path) -> str:
    prompt = path.read_text(encoding="utf-8").strip()
    protection = (PROMPTS_DIR / "business-security.md").read_text(encoding="utf-8").strip()
    return f"{protection}\n\n{prompt}"
