"""System prompts for every model call, read from prompts.toml next to this file.

Loaded once at import, so a missing file or prompt stops the server at start-up instead of failing mid-chat.
Restart the server after editing prompts.toml.
"""
import tomllib
from pathlib import Path

PATH = Path(__file__).with_name("prompts.toml")

with PATH.open("rb") as f:
    PROMPTS: dict = tomllib.load(f)


def get(section: str, name: str) -> str:
    """One prompt, e.g. get("socratic", "judge"). KeyError names the missing entry."""
    try:
        return PROMPTS[section][name]
    except KeyError:
        raise KeyError(f"{PATH.name} has no prompt [{section}] {name}") from None
