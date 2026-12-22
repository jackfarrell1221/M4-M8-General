"""Local open-weights LLM client (Ollama) with graceful offline fallback."""

from __future__ import annotations

import os

from core.project import Project
from modules.agents.model_client import post_json


def query_ollama(
    prompt: str,
    model: str | None = None,
    timeout_s: float = 8.0,
    project: Project | None = None,
) -> tuple[str | None, bool]:
    """Query local Ollama server; returns (response_text, True) or (None, False) if unavailable.

    Without a project the address must be on this computer."""
    url = os.environ.get("OLLAMA_URL", "http://localhost:11434/api/generate")
    chosen_model = model or os.environ.get("OLLAMA_MODEL", "llama3.1:8b")
    try:
        data = post_json(url, {"model": chosen_model, "prompt": prompt, "stream": False}, project, timeout=timeout_s)
        text = data.get("response", "").strip()
        return (text, True) if text else (None, False)
    except Exception:
        return None, False

