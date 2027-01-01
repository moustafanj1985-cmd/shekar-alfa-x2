"""Shadow-mode 1-hour Stochastic (14,3,3) crossover detector.

Input bars must be chronological (oldest first) and contain high, low, close.
No candle synthesis or resampling is performed here. Callers must provide
validated 60-minute OHLC bars from the existing intraday data pipeline.
"""
from __future__ import annotations

from math import isfinite
from typing import Any, Iterable

DEFAULT_PERIOD = 14
DEFAULT_K_SMOOTH = 3
DEFAULT_D_SMOOTH = 3
MIN_BARS = DEFAULT_PERIOD + DEFAULT_K_SMOOTH + DEFAULT_D_SMOOTH


def _validated_bars(bars: Iterable[dict[str, Any]]) -> list[tuple[float, float, float]]:
    result: list[tuple[float, float, float]] = []
    for index, bar in enumerate(bars):
        try:
            high = float(bar["high"])
            low = float(bar["low"])
            close = float(bar["close"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"invalid OHLC bar at index {index}") from exc
        if not all(isfinite(v) for v in (high, low, close)):
            raise ValueError(f"non-finite OHLC value at index {index}")
        if low > high or close < low or close > high:
            raise ValueError(f"inconsistent OHLC range at index {index}")
        result.append((high, low, close))
    return result


def _sma(values: list[float], period: int) -> list[float | None]:
    output: list[float | None] = [None] * len(values)
    for i in range(period - 1, len(values)):
        window = values[i - period + 1:i + 1]
        output[i] = sum(window) / period
    return output


def stochastic_1433(
    bars: Iterable[dict[str, Any]],
    *,
    current_bar_closed: bool = True,
    period: int = DEFAULT_PERIOD,
    k_smooth: int = DEFAULT_K_SMOOTH,
    d_smooth: int = DEFAULT_D_SMOOTH,
) -> dict[str, Any]:
    """Return current/previous K,D and crossover state.

    The input is oldest-to-newest. If current_bar_closed is False, the last
    bar is excluded from the confirmed signal and returned separately as
    provisional data. At least 20 bars are required for a two-point crossover.
    """
    if min(period, k_smooth, d_smooth) < 1:
        raise ValueError("periods must be positive integers")
    data = _validated_bars(bars)
    minimum = period + k_smooth + d_smooth
    if len(data) < minimum:
        return {
            "status": "insufficient_data",
            "requiredBars": minimum,
            "availableBars": len(data),
            "signal": "none",
            "confirmed": False,
        }

    def calculate(series: list[tuple[float, float, float]]) -> dict[str, float] | None:
        raw: list[float] = []
        for i in range(period - 1, len(series)):
            window = series[i - period + 1:i + 1]
            highest = max(item[0] for item in window)
            lowest = min(item[1] for item in window)
            if highest <= lowest:
                raw.append(0.0)
            else:
                raw.append(100.0 * (series[i][2] - lowest) / (highest - lowest))
        k_values = _sma(raw, k_smooth)
        valid_k = [value for value in k_values if value is not None]
        d_values = _sma(valid_k, d_smooth)
        valid = [value for value in d_values if value is not None]
        if len(valid) < 2 or len(valid_k) < 2:
            return None
        # K and D are aligned at the tail of their respective arrays.
        return {
            "k": valid_k[-1],
            "d": valid[-1],
            "previousK": valid_k[-2],
            "previousD": valid[-2],
        }

    confirmed_bars = data if current_bar_closed else data[:-1]
    values = calculate(confirmed_bars)
    if values is None:
        return {
            "status": "insufficient_data",
            "requiredBars": minimum,
            "availableBars": len(confirmed_bars),
            "signal": "none",
            "confirmed": False,
        }

    cross_up = values["k"] > values["d"] and values["previousK"] <= values["previousD"]
    cross_down = values["k"] < values["d"] and values["previousK"] >= values["previousD"]
    signal = "cross_up" if cross_up else "cross_down" if cross_down else "none"
    result: dict[str, Any] = {
        "status": "ok",
        **{key: round(value, 4) for key, value in values.items()},
        "signal": signal,
        "confirmed": bool(current_bar_closed),
        "barsUsed": len(confirmed_bars),
    }
    if not current_bar_closed:
        provisional = calculate(data)
        if provisional:
            result["provisional"] = {
                key: round(value, 4) for key, value in provisional.items()
            }
            result["provisionalSignal"] = (
                "cross_up" if provisional["k"] > provisional["d"] and
                provisional["previousK"] <= provisional["previousD"] else
                "cross_down" if provisional["k"] < provisional["d"] and
                provisional["previousK"] >= provisional["previousD"] else "none"
            )
    return result
