"""mlndl の id を作る (ADR-0002 D6・ADR-0031 D9)

- 決定的: 同じ入力から同じ id。呼び出す順を決めるのは呼び出し側 (PK の昇順など)
- 正規化 (D6 の 4): 小文字にし、英小文字と数字以外の並びを 1 つの `-` にし、両端の `-` を外す。
  NetBox の名前には `/`・`.`・`:` が入る (`GigabitEthernet1/0/1`) ので、`_` だけでなくそれらも `-` にする
- 63 文字を超えたら末尾を切る
- 衝突したら 2 つ目から `-2`・`-3` … (D6 の 3)。id はトポロジー全体で一意 (ADR-0002 D5)
"""

from __future__ import annotations

import re

ID_PATTERN = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
MAX_ID_LENGTH = 63


def normalize(text: str) -> str:
    """ADR-0002 D6 の 4 の正規化。結果が id の文法を満たすかは見ない (is_valid_id で見る)"""
    lowered = text.lower()
    dashed = re.sub(r"[^a-z0-9]+", "-", lowered)
    return dashed.strip("-")


def join(*parts: str) -> str:
    """正規化した部分を `-` でつなぐ。空の部分は飛ばす"""
    return "-".join(p for p in (normalize(x) for x in parts) if p)


def truncate(base: str, limit: int = MAX_ID_LENGTH) -> str:
    return base[:limit].rstrip("-")


def is_valid_id(value: str) -> bool:
    return len(value) <= MAX_ID_LENGTH and bool(ID_PATTERN.match(value))


class IdAllocator:
    """トポロジー全体の id を払い出す。払い出した順に衝突を解く"""

    def __init__(self) -> None:
        self._used: set[str] = set()

    def __contains__(self, value: str) -> bool:
        return value in self._used

    def reserve(self, value: str) -> None:
        """補足で書かれた id など、外から決まった id を予約する"""
        self._used.add(value)

    def allocate(self, base: str) -> tuple[str, bool]:
        """(id, 接尾辞を付けたか) を返す。base は正規化済みで、文法を満たすこと"""
        candidate = truncate(base)
        if candidate not in self._used:
            self._used.add(candidate)
            return candidate, False
        n = 2
        while True:
            suffix = f"-{n}"
            candidate = truncate(base, MAX_ID_LENGTH - len(suffix)) + suffix
            if candidate not in self._used:
                self._used.add(candidate)
                return candidate, True
            n += 1
