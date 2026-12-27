"""Loads the YAML settings. The engine receives them as arguments."""

from pathlib import Path

import yaml

from deallens.schemas import Assumptions, LearnedModel, MarketRates

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"


def _read(name: str, config_dir: Path) -> dict:
    return yaml.safe_load((config_dir / name).read_text(encoding="utf-8"))


def load_assumptions(config_dir: Path = CONFIG_DIR) -> Assumptions:
    assumptions = Assumptions.model_validate(_read("assumptions.yaml", config_dir))
    model = config_dir / "pricing_model.json"
    if model.exists():
        assumptions.learned = LearnedModel.model_validate_json(model.read_text(encoding="utf-8"))
    return assumptions


def load_market(currency: str, config_dir: Path = CONFIG_DIR) -> MarketRates:
    rates = _read("market.yaml", config_dir)
    if currency not in rates:
        raise ValueError(f"No market rates for {currency}; add it to config/market.yaml")
    return MarketRates.model_validate(rates[currency])
