from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

from ratelette.ranges import PriceRange, parse_date, parse_money


STRATEGY_SCHEMA = "ratelette.strategy/v1"
STRATEGY_RANGE_SCHEMA = "ratelette.strategy_ranges/v1"
STRATEGY_RANGE_SOURCE = "strategy-adjusted-v1"
WEEKDAY_NAMES = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}
MONEY_QUANT = Decimal("0.01")


@dataclass(frozen=True)
class StrategyRule:
    name: str
    local_min_multiplier: Decimal
    target_multiplier: Decimal
    local_max_multiplier: Decimal
    start_date: Any | None = None
    end_date: Any | None = None
    weekdays: tuple[int, ...] = ()
    note: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", require_text(self.name, "rule.name"))
        object.__setattr__(
            self,
            "local_min_multiplier",
            parse_multiplier(self.local_min_multiplier, "local_min_multiplier"),
        )
        object.__setattr__(
            self,
            "target_multiplier",
            parse_multiplier(self.target_multiplier, "target_multiplier"),
        )
        object.__setattr__(
            self,
            "local_max_multiplier",
            parse_multiplier(self.local_max_multiplier, "local_max_multiplier"),
        )
        if self.start_date:
            object.__setattr__(self, "start_date", parse_date(self.start_date, "start_date"))
        if self.end_date:
            object.__setattr__(self, "end_date", parse_date(self.end_date, "end_date"))
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError(f"rule {self.name}: start_date must be before or equal to end_date")
        object.__setattr__(self, "weekdays", tuple(sorted(set(parse_weekday(item) for item in self.weekdays))))
        object.__setattr__(self, "note", optional_text(self.note))

    def matches(self, price_range: PriceRange) -> bool:
        if self.start_date and price_range.stay_date < self.start_date:
            return False
        if self.end_date and price_range.stay_date > self.end_date:
            return False
        if self.weekdays and price_range.stay_date.weekday() not in self.weekdays:
            return False
        return True


@dataclass(frozen=True)
class StrategyConfig:
    rules: list[StrategyRule]
    minimum_price_by_currency: dict[str, Decimal]
    maximum_price_by_currency: dict[str, Decimal]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": STRATEGY_SCHEMA,
            "rules": [
                {
                    **asdict(rule),
                    "local_min_multiplier": str(rule.local_min_multiplier),
                    "target_multiplier": str(rule.target_multiplier),
                    "local_max_multiplier": str(rule.local_max_multiplier),
                    "start_date": rule.start_date.isoformat() if rule.start_date else None,
                    "end_date": rule.end_date.isoformat() if rule.end_date else None,
                    "weekdays": list(rule.weekdays),
                }
                for rule in self.rules
            ],
            "minimum_price_by_currency": decimal_map_to_dict(self.minimum_price_by_currency),
            "maximum_price_by_currency": decimal_map_to_dict(self.maximum_price_by_currency),
        }


@dataclass(frozen=True)
class StrategyWarning:
    stay_date: str | None
    message: str


@dataclass(frozen=True)
class StrategyRangeReport:
    ranges: list[PriceRange]
    warnings: list[StrategyWarning]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": STRATEGY_RANGE_SCHEMA,
            "writes_enabled": False,
            "summary": {
                "ranges": len(self.ranges),
                "warnings": len(self.warnings),
            },
            "ranges": [price_range.as_dict() for price_range in self.ranges],
            "warnings": [asdict(warning) for warning in self.warnings],
        }


def load_strategy_config_file(path: str | Path) -> StrategyConfig:
    source_path = Path(path).expanduser().resolve()
    try:
        payload = json.loads(source_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"strategy config not found: {source_path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid strategy config JSON: {exc.msg}") from exc
    return strategy_config_from_mapping(payload)


def strategy_config_from_mapping(payload: dict[str, Any]) -> StrategyConfig:
    if not isinstance(payload, dict):
        raise ValueError("strategy config must be a JSON object")
    schema_version = payload.get("schema_version")
    if schema_version != STRATEGY_SCHEMA:
        raise ValueError(f"unsupported strategy schema_version: {schema_version!r}")

    rules = []
    for section in ("event_windows", "weekday_rules"):
        raw_rules = payload.get(section, [])
        if not isinstance(raw_rules, list):
            raise ValueError(f"{section} must be a list")
        for index, raw_rule in enumerate(raw_rules, start=1):
            if not isinstance(raw_rule, dict):
                raise ValueError(f"{section}[{index}] must be an object")
            rules.append(strategy_rule_from_mapping(raw_rule, section=section, index=index))

    minimums: dict[str, Decimal] = {}
    maximums: dict[str, Decimal] = {}
    cost_constraints = payload.get("cost_constraints") or {}
    owner_constraints = payload.get("owner_constraints") or {}
    if not isinstance(cost_constraints, dict):
        raise ValueError("cost_constraints must be an object")
    if not isinstance(owner_constraints, dict):
        raise ValueError("owner_constraints must be an object")
    minimums.update(parse_money_map(cost_constraints.get("minimum_price_by_currency"), "cost_constraints.minimum_price_by_currency"))
    minimums.update(parse_money_map(owner_constraints.get("minimum_price_by_currency"), "owner_constraints.minimum_price_by_currency"))
    maximums.update(parse_money_map(owner_constraints.get("maximum_price_by_currency"), "owner_constraints.maximum_price_by_currency"))

    return StrategyConfig(
        rules=rules,
        minimum_price_by_currency=minimums,
        maximum_price_by_currency=maximums,
    )


def strategy_rule_from_mapping(payload: dict[str, Any], *, section: str, index: int) -> StrategyRule:
    name = payload.get("name") or f"{section}-{index}"
    weekdays = payload.get("weekdays") or ()
    if isinstance(weekdays, str):
        weekdays = [weekdays]
    if not isinstance(weekdays, (list, tuple)):
        raise ValueError(f"{section}[{index}].weekdays must be a list")
    return StrategyRule(
        name=name,
        start_date=payload.get("start_date"),
        end_date=payload.get("end_date"),
        weekdays=tuple(weekdays),
        local_min_multiplier=payload.get("local_min_multiplier") or payload.get("multiplier") or "1",
        target_multiplier=payload.get("target_multiplier") or payload.get("multiplier") or "1",
        local_max_multiplier=payload.get("local_max_multiplier") or payload.get("multiplier") or "1",
        note=payload.get("note"),
    )


def apply_strategy_to_ranges(
    ranges: Iterable[PriceRange],
    config: StrategyConfig,
) -> StrategyRangeReport:
    warnings: list[StrategyWarning] = []
    adjusted = []
    for price_range in ranges:
        matching_rules = [rule for rule in config.rules if rule.matches(price_range)]
        local_min = price_range.local_min
        target = price_range.target
        local_max = price_range.local_max
        for rule in matching_rules:
            local_min = quantize_money(local_min * rule.local_min_multiplier)
            target = quantize_money(target * rule.target_multiplier)
            local_max = quantize_money(local_max * rule.local_max_multiplier)
        target = max(target, local_min)
        local_max = max(local_max, target)

        local_min, target, local_max = apply_constraints(
            price_range,
            local_min=local_min,
            target=target,
            local_max=local_max,
            config=config,
            warnings=warnings,
        )
        rule_names = [rule.name for rule in matching_rules]
        adjusted.append(
            PriceRange(
                listing_id=price_range.listing_id,
                stay_date=price_range.stay_date,
                currency=price_range.currency,
                local_min=local_min,
                target=target,
                local_max=local_max,
                source=STRATEGY_RANGE_SOURCE,
                evidence_ref=price_range.evidence_ref,
                evidence_observed_at=price_range.evidence_observed_at,
                valid_from=price_range.valid_from,
                valid_to=price_range.valid_to,
                note=build_strategy_note(price_range.note, rule_names),
            )
        )
    return StrategyRangeReport(ranges=adjusted, warnings=warnings)


def apply_constraints(
    price_range: PriceRange,
    *,
    local_min: Decimal,
    target: Decimal,
    local_max: Decimal,
    config: StrategyConfig,
    warnings: list[StrategyWarning],
) -> tuple[Decimal, Decimal, Decimal]:
    floor = config.minimum_price_by_currency.get(price_range.currency)
    cap = config.maximum_price_by_currency.get(price_range.currency)
    if floor is not None and cap is not None and floor > cap:
        warnings.append(
            StrategyWarning(
                stay_date=price_range.stay_date.isoformat(),
                message=f"conflicting constraints for {price_range.currency}: minimum {floor} exceeds maximum {cap}",
            )
        )
        return price_range.local_min, price_range.target, price_range.local_max

    if floor is not None:
        local_min = max(local_min, floor)
        target = max(target, local_min)
        local_max = max(local_max, target)
    if cap is not None:
        local_max = min(local_max, cap)
        target = min(target, local_max)
        local_min = min(local_min, target)
    return quantize_money(local_min), quantize_money(target), quantize_money(local_max)


def render_strategy_ranges_json(report: StrategyRangeReport) -> str:
    return json.dumps(report.as_dict(), indent=2, sort_keys=True) + "\n"


def render_strategy_ranges_text(report: StrategyRangeReport) -> str:
    lines = [
        "Ratelette strategy ranges",
        "Mode: read-only",
        "Writes enabled: no",
        f"Ranges: {len(report.ranges)}",
        f"Warnings: {len(report.warnings)}",
    ]
    for price_range in report.ranges:
        lines.append(
            f"{price_range.stay_date.isoformat()} {price_range.listing_id} "
            f"{price_range.local_min}/{price_range.target}/{price_range.local_max} "
            f"{price_range.currency}"
        )
    for warning in report.warnings:
        prefix = f"{warning.stay_date}: " if warning.stay_date else ""
        lines.append(f"warning: {prefix}{warning.message}")
    return "\n".join(lines) + "\n"


def parse_money_map(value: Any, name: str) -> dict[str, Decimal]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    parsed = {}
    for currency, amount in value.items():
        code = require_text(currency, f"{name}.currency").upper()
        if len(code) != 3 or not code.isalpha():
            raise ValueError(f"{name}: currency must be a 3-letter code")
        parsed[code] = quantize_money(parse_money(amount, name))
    return parsed


def parse_multiplier(value: Any, name: str) -> Decimal:
    multiplier = parse_money(value, name)
    if multiplier <= 0:
        raise ValueError(f"{name} must be positive")
    return multiplier


def parse_weekday(value: Any) -> int:
    if isinstance(value, int):
        parsed = value
    else:
        text = require_text(value, "weekday").lower()
        if text.isdigit():
            parsed = int(text)
        elif text in WEEKDAY_NAMES:
            parsed = WEEKDAY_NAMES[text]
        else:
            raise ValueError(f"unknown weekday: {value}")
    if parsed < 0 or parsed > 6:
        raise ValueError("weekday must be between 0 and 6")
    return parsed


def build_strategy_note(existing_note: str | None, rule_names: list[str]) -> str | None:
    parts = []
    if existing_note:
        parts.append(existing_note)
    if rule_names:
        parts.append("strategy rules: " + ", ".join(rule_names))
    return "; ".join(parts) if parts else existing_note


def decimal_map_to_dict(values: dict[str, Decimal]) -> dict[str, str]:
    return {key: str(value) for key, value in sorted(values.items())}


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_QUANT)


def require_text(value: Any, name: str) -> str:
    text = optional_text(value)
    if text is None:
        raise ValueError(f"{name} is required")
    return text


def optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
