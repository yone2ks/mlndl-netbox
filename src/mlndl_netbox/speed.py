"""NetBox の速度 (Kbps) を mlndl の link_speed に書き換える (ADR-0021・ADR-0032 D10)

link_speed は `<数値><K|M|G|T>` (10 進のビット毎秒)。正規形は数値が 1 以上 1000 未満になる単位。
"""

from __future__ import annotations

from decimal import Decimal

_UNITS = [("T", 10**12), ("G", 10**9), ("M", 10**6), ("K", 10**3)]


def kbps_to_link_speed(kbps: int) -> str | None:
    """Kbps を正規形の link_speed にする。0 以下は書かない (None)"""
    if kbps <= 0:
        return None
    bits = Decimal(kbps) * 1000
    for unit, scale in _UNITS:
        if bits >= scale:
            value = bits / scale
            return f"{_plain(value)}{unit}"
    return None  # 1 Kbps 未満は Kbps の整数からは起きない


def format_kbps(kbps: int) -> str:
    """description に書く帯域の表記 (commit_rate など)。link_speed と同じ形"""
    return kbps_to_link_speed(kbps) or f"{kbps}K"


def _plain(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text
