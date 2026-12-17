"""
run_once.py - Chạy 1 lần rồi thoát. GitHub Actions gọi file này mỗi giờ.

MODE=alert    báo các cặp FX / coin có Supertrend H1 đổi màu CÙNG CHIỀU với Supertrend H4 (chạy theo lịch)
MODE=status   gửi bảng màu Supertrend H1 và H4 hiện tại (1 tin FX + 1 tin crypto)
MODE=chat_id  tìm chat ID của những ai vừa nhắn cho bot và nhắn lại cho họ
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

import pandas as pd
import requests

import crypto
import fx_engine as fx


def env(name: str, default: str = "") -> str:
    v = os.getenv(name, "")
    return v.strip() if v and v.strip() else default   # GitHub truyền chuỗi rỗng khi chưa đặt biến


def env_bool(name: str, default: bool) -> bool:
    return env(name, str(default)).lower() in ("1", "true", "yes", "on")


def split(raw: str) -> list[str]:
    return [x for x in re.split(r"[,\s]+", raw) if x]


def parse_pairs(raw: str) -> list[str]:
    wanted = [p.upper().replace("/", "") for p in split(raw)]
    bad = [p for p in wanted if p not in fx.ALL_PAIRS]
    if bad:
        sys.exit(f"Cặp không hợp lệ trong PAIRS: {bad}. Hợp lệ: {', '.join(fx.ALL_PAIRS)}")
    return wanted or list(fx.ALL_PAIRS)


def parse_coins(raw: str, quote: str) -> list[str]:
    if raw.lower() in ("off", "none", "false", "0"):
        return []
    coins = []
    for c in split(raw.upper()) or crypto.DEFAULT_COINS:
        c = c.replace("/", "").replace("-", "")
        if c.endswith(quote) and len(c) > len(quote):   # cho phép ghi BTCUSDT hoặc BTC
            c = c[: -len(quote)]
        coins.append(c)
    return list(dict.fromkeys(coins))


TOKEN = env("TELEGRAM_BOT_TOKEN")
CHAT_IDS = split(env("TELEGRAM_CHAT_ID"))
MODE = env("MODE", "alert").lower()
ATR_PERIOD = int(env("ATR_PERIOD", "10"))
MULTIPLIER = float(env("MULTIPLIER", "3"))
H4_FILTER = env_bool("H4_FILTER", True)                 # chỉ báo khi H1 đổi màu cùng chiều H4
H4_MODE = env("H4_MODE", "live").lower()               # live: tính cả nến H4 đang chạy; closed: chỉ nến H4 đã đóng
H4_ATR_PERIOD = int(env("H4_ATR_PERIOD", str(ATR_PERIOD)))
H4_MULTIPLIER = float(env("H4_MULTIPLIER", str(MULTIPLIER)))
FX_ENABLED = env_bool("FX_ENABLED", True)
PAIRS = parse_pairs(env("PAIRS"))
CRYPTO_QUOTE = env("CRYPTO_QUOTE", "USDT").upper()
COINS = parse_coins(env("CRYPTO"), CRYPTO_QUOTE)
NOTIFY_NO_SIGNAL = env_bool("NOTIFY_NO_SIGNAL", False)
SHOW_STRENGTH = env_bool("SHOW_STRENGTH", True)
MAX_SIGNAL_AGE = pd.Timedelta(hours=float(env("MAX_SIGNAL_AGE_HOURS", "3")))
TZ_NAME = env("DISPLAY_TZ", "Asia/Ho_Chi_Minh")
TZ = ZoneInfo(TZ_NAME)
STATE_FILE = Path(env("STATE_FILE", "state.json"))
if H4_MODE not in ("live", "closed"):
    sys.exit("H4_MODE chỉ nhận live hoặc closed")


# --------------------------------------------------------------------------- #
# Telegram
# --------------------------------------------------------------------------- #
def _hide(s: str) -> str:
    return s.replace(TOKEN, "***") if TOKEN else s


def _api(method: str) -> str:
    return f"https://api.telegram.org/bot{TOKEN}/{method}"


def tg_send(text: str, chats: list[str] | None = None) -> None:
    if not TOKEN:
        sys.exit("Thiếu secret TELEGRAM_BOT_TOKEN (Settings → Secrets and variables → Actions).")
    chats = chats if chats is not None else CHAT_IDS
    if not chats:
        sys.exit("Thiếu secret TELEGRAM_CHAT_ID. Chạy workflow với chế độ chat_id để lấy.")
    errors = []
    for chat in chats:
        try:
            r = requests.post(_api("sendMessage"), timeout=20,
                              json={"chat_id": chat, "text": text, "parse_mode": "HTML"})
            data = r.json()
            if not data.get("ok"):
                errors.append(f"{chat}: {data.get('description')}")
        except Exception as e:
            errors.append(f"{chat}: {_hide(str(e))}")
    if errors:
        raise RuntimeError("Gửi Telegram lỗi: " + "; ".join(errors))


# --------------------------------------------------------------------------- #
# Hai nhóm: FX và crypto
# --------------------------------------------------------------------------- #
@dataclass
class Report:
    last_bar: pd.Timestamp
    flips: list[fx.Flip]
    status: list[fx.PairStatus]
    frames: dict[str, pd.DataFrame]     # nến H1 đã đóng của từng cặp (để dựng H4)
    anchor: str                         # mốc nến H4: "fx" (17:00 New York) hoặc "utc"
    footer: str = ""                    # dòng cuối tin nhắn (lực tiền tệ / % 24h)
    notes: str = ""                     # ghi chú nguồn dữ liệu
    _h4_cache: dict = field(default_factory=dict)

    def h4(self, pair: str, upto: pd.Timestamp) -> int | None:
        """Màu Supertrend H4 của cặp ngay lúc nến H1 mở lúc `upto` vừa đóng."""
        key = (pair, upto)
        if key not in self._h4_cache:
            frame = self.frames.get(pair)
            self._h4_cache[key] = None if frame is None else fx.h4_direction(
                frame, upto, H4_ATR_PERIOD, H4_MULTIPLIER, self.anchor, H4_MODE)
        return self._h4_cache[key]


def fx_report() -> Report:
    res = fx.scan(atr_period=ATR_PERIOD, multiplier=MULTIPLIER, pairs=PAIRS, keep_frames=True,
                  fetcher=fx.fetch_leg_yahoo)
    footer = ("💪 Lực 24h: " + " · ".join(f"{c} {v:+.2f}" for c, v in res.strength.items())) if SHOW_STRENGTH else ""
    return Report(res.last_bar, res.flips, res.status, res.frames, "fx", footer)


def crypto_report() -> Report:
    res = crypto.scan(COINS, CRYPTO_QUOTE, ATR_PERIOD, MULTIPLIER)
    footer = ""
    if SHOW_STRENGTH:
        ranked = sorted(res.status, key=lambda s: s.change_24h, reverse=True)
        footer = "📈 24h: " + " · ".join(f"{s.pair[:-len(CRYPTO_QUOTE)] if s.pair.endswith(CRYPTO_QUOTE) else s.pair[:-3]}"
                                        f" {s.change_24h:+.1f}%" for s in ranked)
    notes = []
    yahoo = [c for c, src in res.sources.items() if src == "Yahoo"]
    if yahoo:
        notes.append(f"ℹ️ Binance không trả dữ liệu, đang dùng giá Yahoo cho: {', '.join(yahoo)}")
    if res.errors:
        notes.append(f"⚠️ Không lấy được: {', '.join(res.errors)}")
        print("Lỗi từng coin:", res.errors)
    return Report(res.last_bar, res.flips, res.status, res.frames, "utc", footer, "\n".join(notes))


def fx_market_closed(now: pd.Timestamp) -> bool:
    """Thứ 7 và chủ nhật trước 21h UTC: FX đóng cửa, không cần tải dữ liệu."""
    return now.dayofweek == 5 or (now.dayofweek == 6 and now.hour < 21)


# --------------------------------------------------------------------------- #
# Định dạng tin nhắn
# --------------------------------------------------------------------------- #
def fx_price(pair: str, x: float) -> str:
    return f"{x:.3f}" if pair.endswith("JPY") else f"{x:.5f}"


def crypto_price(pair: str, x: float) -> str:
    return crypto.price(x)


GROUPS = [
    # khóa state, nhãn, hàm quét, hàm định dạng giá, có bật không
    ("fx", "FX", fx_report, fx_price, lambda: FX_ENABLED),
    ("crypto", "Crypto", crypto_report, crypto_price, lambda: bool(COINS)),
]


def bar_label(start: pd.Timestamp) -> str:
    s = pd.Timestamp(start).tz_convert(TZ)
    return f"{s:%H:%M}–{s + fx.BAR:%H:%M} {s:%d/%m}"


def params() -> str:
    p = f"ST({ATR_PERIOD}, {MULTIPLIER:g})"
    if (H4_ATR_PERIOD, H4_MULTIPLIER) != (ATR_PERIOD, MULTIPLIER):
        p += f", H4 ST({H4_ATR_PERIOD}, {H4_MULTIPLIER:g})"
    return p


def unit(label: str) -> str:
    return "cặp" if label == "FX" else "coin"


def color(d: int | None) -> str:
    return "xanh" if d == 1 else "đỏ" if d == -1 else "?"


def format_flips(label: str, flips: list[fx.Flip], price: Callable, footer: str = "") -> str:
    head = "Supertrend H1 đổi màu cùng chiều H4" if H4_FILTER else "Supertrend H1 đổi màu"
    lines = [f"🔔 <b>{label} · {head}</b> · {params()}"]
    w = max(len(f.pair) for f in flips)
    by_bar: dict[pd.Timestamp, list[fx.Flip]] = {}
    for f in flips:
        by_bar.setdefault(f.bar_start, []).append(f)
    for bar, items in sorted(by_bar.items()):
        lines.append(f"\n🕐 Nến H1 {bar_label(bar)} (giờ {TZ_NAME})")
        for d, title in ((1, "🟢 <b>Sang XANH (tăng)</b>"), (-1, "🔴 <b>Sang ĐỎ (giảm)</b>")):
            group = [f for f in items if f.direction == d]
            if group:
                title += ", H4 cũng xanh" if (H4_FILTER and d == 1) else ", H4 cũng đỏ" if H4_FILTER else ""
                lines.append(title)
                lines.append("<pre>" + "\n".join(
                    f"{f.pair:<{w}}  {price(f.pair, f.close):>10}   ST {price(f.pair, f.line)}" for f in group) + "</pre>")
    if footer:
        lines.append("\n" + footer)
    return "\n".join(lines)


def format_status(label: str, rep: Report, price: Callable, footer: str = "") -> str:
    lines = [f"📊 <b>{label} · Supertrend H1 + H4</b> · {params()}",
             f"Nến H1 đã đóng gần nhất: {bar_label(rep.last_bar)} (giờ {TZ_NAME})"]
    w = max(len(s.pair) for s in rep.status)
    groups = [((1, 1), "🟢🟢 <b>H1 xanh, H4 xanh</b>"), ((-1, -1), "🔴🔴 <b>H1 đỏ, H4 đỏ</b>"),
              ((1, -1), "🟢🔴 <b>H1 xanh, H4 đỏ</b>"), ((-1, 1), "🔴🟢 <b>H1 đỏ, H4 xanh</b>"),
              ((1, None), "🟢 <b>H1 xanh, H4 chưa đủ dữ liệu</b>"), ((-1, None), "🔴 <b>H1 đỏ, H4 chưa đủ dữ liệu</b>")]
    for (d1, d4), title in groups:
        items = sorted((s for s in rep.status if s.direction == d1 and rep.h4(s.pair, rep.last_bar) == d4),
                       key=lambda s: (s.bars_since_flip if s.bars_since_flip is not None else 10**9, s.pair))
        if not items:
            continue
        lines.append(f"\n{title} – {len(items)} {unit(label)}")
        rows = []
        for s in items:
            n = s.bars_since_flip
            ago = "đổi màu từ lâu" if n is None else "⚡ VỪA ĐỔI MÀU" if n == 0 else f"đổi {n} nến trước"
            rows.append(f"{s.pair:<{w}}  {price(s.pair, s.close):>10}  {ago}")
        lines.append("<pre>" + "\n".join(rows) + "</pre>")
    if footer:
        lines.append("\n" + footer)
    return "\n".join(lines)


def no_signal_text(label: str, last_bar: pd.Timestamp) -> str:
    what = "đổi màu H1 cùng chiều H4" if H4_FILTER else "đổi màu Supertrend"
    return f"✅ {label} · nến {bar_label(last_bar)}: không có {unit(label)} nào {what} ({params()})."


def plain(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def summary(text: str) -> None:
    """In ra log và ghi vào trang tóm tắt của lần chạy trên GitHub."""
    print(text)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("```\n" + text + "\n```\n")


# --------------------------------------------------------------------------- #
# Trạng thái giữa các lần chạy (GitHub Actions lưu file này bằng cache)
# --------------------------------------------------------------------------- #
def load_state() -> dict:
    try:
        state = json.loads(STATE_FILE.read_text())
    except Exception:
        return {}
    if "last_bar" in state or "failing" in state:   # file trạng thái của bản chỉ có FX
        state = {"fx": {k: state[k] for k in ("last_bar", "failing") if k in state}}
    return state


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state))


# --------------------------------------------------------------------------- #
# Các chế độ
# --------------------------------------------------------------------------- #
def alert_group(key: str, label: str, make_report, price, state: dict) -> None:
    st = state.setdefault(key, {})
    try:
        rep = make_report()
    except Exception as e:
        summary(f"[{label}] Không lấy được dữ liệu: {e}")
        if not st.get("failing"):  # chỉ báo lỗi 1 lần, không nhắn mỗi giờ
            tg_send(f"⚠️ {label}: không lấy được dữ liệu: <code>{html.escape(str(e))[:300]}</code>\n"
                    "Bot sẽ tự thử lại vào giờ sau.")
            st["failing"] = True
        return

    if st.get("failing"):
        tg_send(f"✅ {label}: đã lấy lại được dữ liệu, bot hoạt động bình thường.")
        st["failing"] = False

    since = pd.Timestamp(st["last_bar"]) if st.get("last_bar") else None
    now = pd.Timestamp.now(tz="UTC")
    # nến mới hơn lần báo trước (bù cả lần chạy bị GitHub bỏ lỡ), không quá MAX_SIGNAL_AGE
    fresh = [f for f in rep.flips
             if (since is None or f.bar_start > since) and f.bar_start + fx.BAR >= now - MAX_SIGNAL_AGE]
    send = [f for f in fresh if not H4_FILTER or rep.h4(f.pair, f.bar_start) == f.direction]
    skipped = [f for f in fresh if f not in send]
    if skipped:
        summary(f"[{label}] Bỏ qua vì ngược chiều H4: " + ", ".join(
            f"{f.pair} H1 sang {color(f.direction)}, H4 {color(rep.h4(f.pair, f.bar_start))}" for f in skipped))

    if send:
        text = format_flips(label, send, price, "\n".join(x for x in (rep.footer, rep.notes) if x))
        tg_send(text)
        summary(plain(text))
    else:
        if NOTIFY_NO_SIGNAL and (since is None or rep.last_bar > since):
            tg_send(no_signal_text(label, rep.last_bar))
        summary(f"[{label}] Nến {bar_label(rep.last_bar)}: không có tín hiệu mới.\n"
                + plain(format_status(label, rep, price, rep.notes)))
    st["last_bar"] = rep.last_bar.isoformat()


def run_alert() -> None:
    state = load_state()
    now = pd.Timestamp.now(tz="UTC")
    for key, label, make_report, price, enabled in GROUPS:
        if not enabled():
            continue
        if key == "fx" and fx_market_closed(now):
            summary("[FX] Cuối tuần, thị trường đóng cửa: bỏ qua.")
            continue
        try:
            alert_group(key, label, make_report, price, state)
        finally:
            save_state(state)   # nhóm này lỗi gửi Telegram thì nhóm trước vẫn được lưu


def run_status() -> None:
    errors = []
    for key, label, make_report, price, enabled in GROUPS:
        if not enabled():
            continue
        try:
            rep = make_report()
        except Exception as e:
            errors.append(f"⚠️ {label}: không lấy được dữ liệu: {html.escape(str(e))[:300]}")
            continue
        text = format_status(label, rep, price, "\n".join(x for x in (rep.footer, rep.notes) if x))
        tg_send(text)
        summary(plain(text))
    if errors:
        tg_send("\n".join(errors))
        summary("\n".join(errors))


def run_chat_id() -> None:
    if not TOKEN:
        sys.exit("Thiếu secret TELEGRAM_BOT_TOKEN.")
    try:
        data = requests.get(_api("getUpdates"), timeout=20).json()
    except Exception as e:
        sys.exit(f"Không gọi được Telegram: {_hide(str(e))}")
    if not data.get("ok"):
        sys.exit(f"Telegram báo lỗi: {data.get('description')} (token có đúng không?)")
    chats: dict[int, str] = {}
    for u in data.get("result", []):
        for key in ("message", "edited_message", "channel_post", "my_chat_member", "chat_member"):
            chat = (u.get(key) or {}).get("chat")
            if chat:
                name = chat.get("title") or " ".join(
                    x for x in (chat.get("first_name"), chat.get("last_name")) if x) or chat.get("username") or ""
                chats[chat["id"]] = f"{name} ({chat.get('type')})"
    if not chats:
        summary("Chưa thấy tin nhắn nào gửi tới bot.\n"
                "Mở Telegram, nhắn /start cho bot (hoặc gõ /start trong group có bot), rồi chạy lại chế độ chat_id.")
        return
    lines = ["Các chat vừa nhắn cho bot:"] + [f"  {cid}   {name}" for cid, name in chats.items()]
    lines.append("\nDán số cần dùng vào secret TELEGRAM_CHAT_ID (nhiều số thì cách nhau bằng dấu phẩy).")
    summary("\n".join(lines))
    for cid in chats:
        tg_send(f"👋 Chat ID của bạn là <code>{cid}</code>\n"
                "Dán số này vào secret <b>TELEGRAM_CHAT_ID</b> trên GitHub để nhận cảnh báo.", [str(cid)])


def main() -> None:
    modes = {"alert": run_alert, "status": run_status, "chat_id": run_chat_id}
    if MODE not in modes:
        sys.exit(f"MODE không hợp lệ: {MODE}. Dùng một trong: {', '.join(modes)}")
    modes[MODE]()


if __name__ == "__main__":
    main()
