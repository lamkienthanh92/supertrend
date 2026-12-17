"""
crypto.py - Supertrend H1 cho crypto.

Lấy nến H1 từ Binance qua data-api.binance.vision. Đây là địa chỉ Binance dành riêng cho dữ liệu thị trường,
dùng được cả khi api.binance.com chặn IP Mỹ (máy của GitHub). Nếu Binance lỗi, bot tự lấy giá từ Yahoo.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import requests

import fx_engine as fx

DEFAULT_COINS = ["BTC", "ETH", "BNB", "SOL", "XRP", "DOGE", "ADA", "LINK"]
BINANCE_KLINES = "https://data-api.binance.vision/api/v3/klines"


def fetch_binance(coin: str, quote: str = "USDT", limit: int = 1000) -> pd.DataFrame:
    r = requests.get(BINANCE_KLINES, timeout=20,
                     params={"symbol": f"{coin}{quote}", "interval": "1h", "limit": limit})
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code} {r.text[:120]}")
    rows = r.json()
    if not rows:
        raise RuntimeError("không có dữ liệu")
    df = pd.DataFrame([row[:5] for row in rows], columns=["t", "open", "high", "low", "close"])
    df.index = pd.to_datetime(df["t"].astype("int64"), unit="ms", utc=True)
    return df[["open", "high", "low", "close"]].astype(float)


def fetch_yahoo(coin: str) -> pd.DataFrame:
    import yfinance as yf

    df = yf.Ticker(f"{coin}-USD").history(interval="1h", period="60d")
    if df is None or df.empty:
        raise RuntimeError(f"{coin}-USD không có dữ liệu")
    df = df[["Open", "High", "Low", "Close"]].astype(float)
    df.columns = ["open", "high", "low", "close"]
    idx = pd.DatetimeIndex(df.index)
    df.index = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    return df


def price(x: float) -> str:
    if x >= 100:
        return f"{x:.2f}"
    if x >= 1:
        return f"{x:.4f}"
    if x >= 0.01:
        return f"{x:.5f}"
    return f"{x:.8f}"


@dataclass
class CryptoResult:
    last_bar: pd.Timestamp
    flips: list[fx.Flip]
    status: list[fx.PairStatus]
    sources: dict[str, str] = field(default_factory=dict)   # coin -> "Binance" / "Yahoo"
    errors: dict[str, str] = field(default_factory=dict)    # coin -> lỗi (khi cả 2 nguồn đều lỗi)
    frames: dict[str, pd.DataFrame] = field(default_factory=dict)  # nến H1 đã đóng của từng cặp


def scan(coins: list[str], quote: str = "USDT", atr_period: int = 10, multiplier: float = 3.0,
         recent_bars: int = 6, now: pd.Timestamp | None = None) -> CryptoResult:
    now = pd.Timestamp.now(tz="UTC") if now is None else now
    sources_order = [("Binance", lambda c: fetch_binance(c, quote)), ("Yahoo", fetch_yahoo)]
    flips: list[fx.Flip] = []
    status: list[fx.PairStatus] = []
    sources: dict[str, str] = {}
    errors: dict[str, str] = {}
    frames: dict[str, pd.DataFrame] = {}
    last_bars = []

    for coin in coins:
        df, errs = None, []
        for name, fetch in sources_order:
            try:
                df = fetch(coin)
                sources[coin] = name
                break
            except Exception as e:
                errs.append(f"{name}: {e}")
        if df is None:
            errors[coin] = "; ".join(errs)
            continue
        df = df[~df.index.duplicated(keep="last")].sort_index()
        df = df[df.index + fx.BAR <= now]          # bỏ nến đang chạy, chỉ dùng nến đã đóng
        if len(df) < atr_period * 3:
            errors[coin] = f"chỉ có {len(df)} nến"
            continue

        pair = f"{coin}{quote}" if sources[coin] == "Binance" else f"{coin}USD"
        st = fx.supertrend(df, atr_period, multiplier)
        d = st["direction"]
        changed = (d.ne(d.shift()) & d.notna() & d.shift().notna()).to_numpy()
        flip_times = d.index[changed]
        recent_from = df.index[-min(recent_bars, len(df))]
        for t in flip_times:
            if t >= recent_from:
                flips.append(fx.Flip(pair, t, int(d[t]), float(df["close"][t]), float(st["line"][t])))
        since, last_flip = None, None
        if len(flip_times):
            last_flip = flip_times[-1]
            since = len(d) - 1 - d.index.get_loc(last_flip)
        closes = df["close"]
        k = min(24, len(closes) - 1)
        chg = float((closes.iloc[-1] / closes.iloc[-1 - k] - 1) * 100)
        status.append(fx.PairStatus(pair, int(d.iloc[-1]), float(closes.iloc[-1]), float(st["line"].iloc[-1]),
                                    since, last_flip, chg))
        last_bars.append(df.index[-1])
        frames[pair] = df

    if not status:
        raise RuntimeError("không lấy được coin nào (" + "; ".join(f"{c}: {e}" for c, e in errors.items())[:400] + ")")
    flips.sort(key=lambda f: (f.bar_start, -f.direction, f.pair))
    return CryptoResult(max(last_bars), flips, status, sources, errors, frames)
