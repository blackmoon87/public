"""Minimal typed module demonstrating a plan-first codemap workflow."""
import math


def parse_values(raw: str) -> list[float]:
    values: list[float] = []
    for line in raw.splitlines():
        token = line.strip()
        if not token:
            continue
        num = float(token)
        if not math.isfinite(num):
            raise ValueError(f"non-finite value: {token}")
        values.append(num)
    return values


def summarize(raw: str, low: float, high: float) -> dict[str, int | float]:
    if not (math.isfinite(low) and math.isfinite(high)):
        raise ValueError("bounds must be finite")
    if low > high:
        raise ValueError("low must be <= high")
    values = parse_values(raw)
    kept = [v for v in values if low <= v <= high]
    mean = (sum(kept) / len(kept)) if kept else 0.0
    return {
        "total": len(values),
        "kept": len(kept),
        "dropped": len(values) - len(kept),
        "mean": mean,
    }
