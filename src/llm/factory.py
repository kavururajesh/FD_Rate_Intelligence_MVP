"""Pick the language engine: GigaChat when configured, otherwise the offline rules (the app keeps working, every number
still comes from the analytics code). No other AI provider exists in this application."""

from src.config import settings as S
from src.llm.client import GigaChatClient
from src.llm.offline import OfflineLLM


def get_llm(mode=None):
    """mode: 'auto' (GigaChat if configured, else offline rules) | 'gigachat' (always GigaChat) | 'offline'."""
    mode = (mode or S.LLM_MODE).lower()
    if mode not in ("auto", "gigachat", "offline"):
        raise ValueError(f"LLM_MODE={mode} is not supported: use auto, gigachat or offline")
    if mode == "offline":
        return OfflineLLM()
    giga = GigaChatClient()
    return giga if mode == "gigachat" or not giga.problems() else OfflineLLM()


def llm_status(llm) -> str:
    return "Rule-based engine (no LLM connected)" if llm.is_offline else "GigaChat"
