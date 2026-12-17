"""
fx_engine.py - Lõi xử lý của bot.

1. Chỉ tải 7 cặp so với USD (EURUSD, GBPUSD, AUDUSD, NZDUSD, USDCAD, USDCHF, USDJPY).
2. Quy mỗi đồng tiền về "giá trị theo USD": EUR = EURUSD, JPY = 1/USDJPY, USD = 1 ...
   -> Cặp bất kỳ A/B = giá trị(A) / giá trị(B)  => đủ 28 cặp của 8 đồng tiền chính.
3. Gộp nến 5 phút thành nến H1, tính Supertrend (giống ta.supertrend của TradingView),
   tìm các cặp đổi màu ở những nến H1 đã đóng.
"""
from __future__ import annotations

import itertools
import logging
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

# Thứ tự ưu tiên đứng trước (base) theo quy ước thị trường -> ra đúng tên 28 cặp chuẩn
CURRENCIES = ["EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "JPY"]
ALL_PAIRS = [a + b for a, b in itertools.combinations(CURRENCIES, 2)]

# Đồng tiền -> (mã Yahoo, có phải lấy nghịch đảo không)
LEGS: dict[str, tuple[str, bool]] = {
    "EUR": ("EURUSD=X", False),
    "GBP": ("GBPUSD=X", False),
    "AUD": ("AUDUSD=X", False),
    "NZD": ("NZDUSD=X", False),
    "CAD": ("USDCAD=X", True),
    "CHF": ("USDCHF=X", True),
    "JPY": ("USDJPY=X", True),
}

SUB_INTERVAL = "5m"                 # khung dữ liệu tải về (Yahoo cho tối đa 60 ngày với 5m)
SUB = pd.Timedelta(minutes=5)
HISTORY_PERIOD = "59d"              # Yahoo cho nến 5m tối đa 60 ngày: ~1000 nến H1, ~250 nến H4
BAR = pd.Timedelta(hours=1)         # khung tính Supertrend
LATE_GRACE = pd.Timedelta(minutes=20)

Fetcher = Callable[[str], pd.DataFrame]


# --------------------------------------------------------------------------- #
# 1. Tải dữ liệu
# --------------------------------------------------------------------------- #
def fetch_leg_yahoo(ticker: str, retries: int = 3) -> pd.DataFrame:
    """Nến 5 phút của 1 cặp từ Yahoo. Trả về cột Open/High/Low/Close, index giờ UTC.

    Muốn đổi nguồn dữ liệu (OANDA, Twelve Data, MT5...) chỉ cần viết hàm khác
    trả về đúng định dạng này và truyền vào scan(fetcher=...).
    """
    import yfinance as yf

    err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            df = yf.Ticker(ticker).history(interval=SUB_INTERVAL, period=HISTORY_PERIOD)
            if df is not None and not df.empty:
                df = df[["Open", "High", "Low", "Close"]].astype(float)
                idx = pd.DatetimeIndex(df.index)
                df.index = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
                return df
            err = RuntimeError("Yahoo trả về dữ liệu rỗng")
        except Exception as e:  # lỗi mạng, bị giới hạn tần suất...
            err = e
        log.warning("Tải %s lỗi (lần %d/%d): %s", ticker, attempt, retries, err)
        if attempt < retries:
            time.sleep(3 * attempt)
    raise RuntimeError(f"Không tải được {ticker}: {err}")


def fetch_usd_values(fetcher: Fetcher = fetch_leg_yahoo) -> dict[str, pd.DataFrame]:
    """4 bảng o/h/l/c (cột = 8 đồng tiền), giá trị = số USD đổi được 1 đơn vị đồng tiền."""
    cols: dict[str, dict[str, pd.Series]] = {k: {} for k in "ohlc"}
    for cur, (ticker, inverted) in LEGS.items():
        df = fetcher(ticker)
        df = df.where(df > 0)  # bỏ tick lỗi (0 hoặc âm)
        if inverted:  # USDJPY -> JPY = 1/USDJPY, high/low đổi chỗ cho nhau
            o, h, l, c = 1 / df["Open"], 1 / df["Low"], 1 / df["High"], 1 / df["Close"]
        else:
            o, h, l, c = df["Open"], df["High"], df["Low"], df["Close"]
        for k, s in zip("ohlc", (o, h, l, c)):
            cols[k][cur] = s

    wide = {}
    for k, d in cols.items():
        f = pd.DataFrame(d).sort_index()
        wide[k] = f[~f.index.duplicated(keep="last")]

    # Đồng bộ thời gian giữa 7 cặp: thiếu vài nến 5m thì coi như giá đứng yên
    close = wide["c"].ffill(limit=3)
    frames = {"o": wide["o"].fillna(close), "h": wide["h"].fillna(close),
              "l": wide["l"].fillna(close), "c": close}
    ok = np.logical_and.reduce([f.notna().all(axis=1).to_numpy() for f in frames.values()])

    out = {}
    for k, f in frames.items():
        f = f.loc[ok].copy()
        f["USD"] = 1.0
        out[k] = f
    if out["c"].empty:
        raise RuntimeError("Không đồng bộ được dữ liệu 7 cặp gốc")
    return out


# --------------------------------------------------------------------------- #
# 2. Dựng nến H1 cho cặp bất kỳ
# --------------------------------------------------------------------------- #
def pair_hourly(v: dict[str, pd.DataFrame], pair: str) -> pd.DataFrame:
    base, quote = pair[:3], pair[3:]
    o = v["o"][base] / v["o"][quote]
    c = v["c"][base] / v["c"][quote]
    if "USD" in (base, quote):
        # cặp có USD: High/Low là dữ liệu thật
        h = v["h"][base] / v["l"][quote]
        l = v["l"][base] / v["h"][quote]
    else:
        # cặp chéo: không suy được High/Low chính xác từ 2 cặp gốc,
        # nên lấy theo đường đi giá lấy mẫu mỗi 5 phút (open/close từng nến 5m)
        h = np.maximum(o, c)
        l = np.minimum(o, c)
    sub = pd.DataFrame({"open": o, "high": h, "low": l, "close": c})
    sub["high"] = sub[["open", "high", "close"]].max(axis=1)
    sub["low"] = sub[["open", "low", "close"]].min(axis=1)
    return sub.resample("1h", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}
    ).dropna()


def closed_bars(sub_index: pd.DatetimeIndex, now: pd.Timestamp) -> pd.DatetimeIndex:
    """Giờ mở cửa của các nến H1 đã đóng và đủ dữ liệu."""
    s = pd.Series(sub_index, index=sub_index)
    last_sub = s.groupby(sub_index.floor("1h")).max()  # nến 5m cuối cùng trong mỗi giờ
    start = last_sub.index
    end = pd.Series(start + BAR, index=start)
    closed = end <= now
    # nến vừa đóng mà nguồn chưa trả đủ 5m cuối -> đợi lần quét sau
    complete = (last_sub >= end - 2 * SUB) | (end + LATE_GRACE <= now)
    return start[(closed & complete).to_numpy()]


# --------------------------------------------------------------------------- #
# 3. Supertrend (cùng công thức ta.supertrend của TradingView)
# --------------------------------------------------------------------------- #
def supertrend(df: pd.DataFrame, period: int = 10, multiplier: float = 3.0) -> pd.DataFrame:
    """Trả về cột line (đường Supertrend) và direction (+1 xanh/tăng, -1 đỏ/giảm)."""
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    close = df["close"].to_numpy(float)
    n = len(close)
    line = np.full(n, np.nan)
    direction = np.full(n, np.nan)
    if n < period + 1:
        return pd.DataFrame({"line": line, "direction": direction}, index=df.index)

    prev_close = np.roll(close, 1)
    tr = np.maximum.reduce([high - low, np.abs(high - prev_close), np.abs(low - prev_close)])
    tr[0] = high[0] - low[0]

    # ATR kiểu Wilder (RMA), khởi tạo bằng SMA như TradingView
    atr = np.full(n, np.nan)
    atr[period - 1] = tr[:period].mean()
    for i in range(period, n):
        atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period

    hl2 = (high + low) / 2
    upper_raw = hl2 + multiplier * atr
    lower_raw = hl2 - multiplier * atr

    upper = lower = 0.0
    d = -1
    for i in range(period - 1, n):
        if i == period - 1:
            upper, lower, d = upper_raw[i], lower_raw[i], -1
        else:
            if lower_raw[i] > lower or close[i - 1] < lower:
                lower = lower_raw[i]
            if upper_raw[i] < upper or close[i - 1] > upper:
                upper = upper_raw[i]
            if d == -1:
                d = 1 if close[i] > upper else -1
            else:
                d = -1 if close[i] < lower else 1
        direction[i] = d
        line[i] = lower if d == 1 else upper
    return pd.DataFrame({"line": line, "direction": direction}, index=df.index)


# --------------------------------------------------------------------------- #
# 3b. Khung H4 (gộp từ nến H1)
# --------------------------------------------------------------------------- #
H4 = pd.Timedelta(hours=4)
_OHLC = {"open": "first", "high": "max", "low": "min", "close": "last"}


def _h4_frame_times(index: pd.DatetimeIndex, anchor: str):
    """Giờ của từng nến H1 và giờ mở nến H4 chứa nó, cùng hệ giờ.

    anchor="fx":  nến H4 bắt đầu lúc 17:00 giờ New York (giờ mở phiên FX, như TradingView/broker),
                  tức 01, 05, 09, 13, 17, 21h New York, tự theo giờ mùa hè/mùa đông.
    anchor="utc": nến H4 bắt đầu 00, 04, 08, 12, 16, 20h UTC (như Binance / TradingView crypto).
    """
    if anchor == "fx":
        local = index.tz_convert("America/New_York").tz_localize(None)
        return local, (local - pd.Timedelta(hours=1)).floor("4h") + pd.Timedelta(hours=1)
    return index, index.floor("4h")


def to_h4(h1: pd.DataFrame, anchor: str) -> tuple[pd.DataFrame, bool]:
    """Gộp nến H1 thành H4. Trả về (bảng H4, nến H4 cuối đã đủ 4 giờ hay chưa)."""
    times, keys = _h4_frame_times(h1.index, anchor)
    h4 = h1[["open", "high", "low", "close"]].groupby(keys).agg(_OHLC)
    complete = bool(times[-1] + BAR == keys[-1] + H4)
    return h4, complete


def h4_direction(h1: pd.DataFrame, upto: pd.Timestamp, atr_period: int, multiplier: float,
                 anchor: str, mode: str = "live") -> int | None:
    """Màu Supertrend H4 ngay lúc nến H1 (mở lúc `upto`) vừa đóng.

    mode="live":   tính cả nến H4 đang chạy, giống nhìn biểu đồ H4 trên TradingView lúc đó.
    mode="closed": chỉ dùng nến H4 đã đóng.
    """
    sub = h1.loc[:upto]
    if sub.empty:
        return None
    h4, complete = to_h4(sub, anchor)
    if mode == "closed" and not complete:
        h4 = h4.iloc[:-1]
    if len(h4) < atr_period * 3:
        return None
    d = supertrend(h4, atr_period, multiplier)["direction"].iloc[-1]
    return int(d) if np.isfinite(d) else None


# --------------------------------------------------------------------------- #
# 4. Quét toàn bộ
# --------------------------------------------------------------------------- #
@dataclass
class Flip:
    pair: str
    bar_start: pd.Timestamp   # giờ mở nến H1 (UTC)
    direction: int            # +1 sang xanh, -1 sang đỏ
    close: float
    line: float


@dataclass
class PairStatus:
    pair: str
    direction: int
    close: float
    line: float
    bars_since_flip: int | None       # 0 = vừa đổi ở nến mới nhất; None = chưa đổi trong dữ liệu
    last_flip: pd.Timestamp | None = None
    change_24h: float = 0.0           # % thay đổi giá 24 nến H1


@dataclass
class ScanResult:
    last_bar: pd.Timestamp
    flips: list[Flip]                 # các lần đổi màu (vài nến gần nhất, hoặc toàn bộ lịch sử)
    status: list[PairStatus]
    strength: pd.Series               # lực tiền tệ (% so với trung bình rổ 8 đồng)
    frames: dict[str, pd.DataFrame] = field(default_factory=dict)  # nến H1 + supertrend từng cặp


def scan(
    atr_period: int = 10,
    multiplier: float = 3.0,
    pairs: list[str] | None = None,
    recent_bars: int | None = 6,
    strength_bars: int = 24,
    warmup_bars: int = 100,
    keep_frames: bool = False,
    now: pd.Timestamp | None = None,
    fetcher: Fetcher = fetch_leg_yahoo,
) -> ScanResult:
    """recent_bars=None: trả về mọi lần đổi màu sau `warmup_bars` nến đầu (để lưu lịch sử)."""
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now).tz_convert("UTC")
    pairs = pairs or ALL_PAIRS

    v = fetch_usd_values(fetcher)
    bars = closed_bars(v["c"].index, now)
    if len(bars) < atr_period * 3:
        raise RuntimeError(f"Mới có {len(bars)} nến H1 đã đóng, chưa đủ để tính Supertrend")
    if recent_bars is None:
        # bỏ vùng đầu dữ liệu: ATR/Supertrend chưa ổn định, đổi màu ở đó có thể không thật
        valid_from = bars[min(warmup_bars, len(bars) - 1)]
    else:
        valid_from = bars[-min(recent_bars, len(bars))]

    flips: list[Flip] = []
    status: list[PairStatus] = []
    frames: dict[str, pd.DataFrame] = {}
    for pair in pairs:
        h1 = pair_hourly(v, pair).reindex(bars).dropna()
        st = supertrend(h1, atr_period, multiplier)
        d = st["direction"]
        changed = d.ne(d.shift()) & d.notna() & d.shift().notna()
        flip_times = d.index[changed.to_numpy()]
        for t in flip_times:
            if t >= valid_from:
                flips.append(Flip(pair, t, int(d[t]), float(h1["close"][t]), float(st["line"][t])))
        since, last_flip = None, None
        if len(flip_times):
            last_flip = flip_times[-1]
            since = len(d) - 1 - d.index.get_loc(last_flip)
        closes = h1["close"]
        k = min(strength_bars, len(closes) - 1)
        chg = float((closes.iloc[-1] / closes.iloc[-1 - k] - 1) * 100)
        status.append(PairStatus(pair, int(d.iloc[-1]), float(closes.iloc[-1]),
                                 float(st["line"].iloc[-1]), since, last_flip, chg))
        if keep_frames:
            frames[pair] = h1.join(st)

    hc = v["c"].resample("1h", label="left", closed="left").last().reindex(bars).dropna()
    k = min(strength_bars, len(hc) - 1)
    r = np.log(hc.iloc[-1] / hc.iloc[-1 - k]) * 100
    strength = (r - r.mean()).sort_values(ascending=False)

    flips.sort(key=lambda f: (f.bar_start, -f.direction, f.pair))
    return ScanResult(last_bar=bars[-1], flips=flips, status=status, strength=strength, frames=frames)
