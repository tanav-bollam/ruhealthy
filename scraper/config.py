"""config.yaml loader."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_config(path: Path | None = None) -> dict:
    return yaml.safe_load((path or ROOT / "config.yaml").read_text(encoding="utf-8"))


def user_agent(cfg: dict) -> str:
    ua = cfg["scraper"]["user_agent"]
    contact = (cfg["scraper"].get("contact") or "").strip()
    if contact:
        ua = ua[:-1] + f"; {contact})" if ua.endswith(")") else f"{ua} ({contact})"
    return ua


def meal_key(cfg: dict, tab: str) -> str:
    """Site tab text -> our meal key ('Late NIght' -> 'late_night'); unknown tabs are slugged."""
    return cfg["meals"].get(tab) or tab.strip().lower().replace(" ", "_")
