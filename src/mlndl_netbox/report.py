"""変換の報告 (ADR-0031 D5)

報告の語は 5 つ。mlndl の severity (error / warning / info) とは別の集合。

| 語            | 動詞             | 変換を続けるか | 既定で報告に出すか   |
|---------------|------------------|----------------|----------------------|
| fatal         | 止める           | 止める         | 出す                 |
| dropped       | 捨てて報告する   | 続ける         | 出す                 |
| out_of_scope  | 範囲外として外す | 続ける         | 出さない (件数だけ)  |
| transformed   | 書き換えた       | 続ける         | 出す                 |
| inferred      | 推定で埋めた     | 続ける         | 出さない (1.0 では使わない) |

code は `<領域>.<事象>`。一覧は docs/report-codes.md。
"""

from __future__ import annotations

from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

REPORT_SCHEMA = "mlndl-netbox-report/1"

Severity = Literal["fatal", "dropped", "out_of_scope", "transformed", "inferred"]
SEVERITIES: tuple[Severity, ...] = ("fatal", "dropped", "out_of_scope", "transformed", "inferred")
DEFAULT_SHOWN: frozenset[str] = frozenset({"fatal", "dropped", "transformed"})


class SourceRef(BaseModel):
    """NetBox のオブジェクト。model は `<app_label>.<model>` (dcim.device など)"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str
    pk: int


class Target(BaseModel):
    """mlndl のエントリ。entity はコレクションのパス (layer1.nodes など)"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    entity: str
    id: str


class ReportItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    severity: Severity
    code: str
    source: SourceRef | None = None
    target: Target | None = None
    message: str


class Report(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ReportItem] = []

    def add(
        self,
        severity: Severity,
        code: str,
        message: str,
        source: tuple[str, int] | None = None,
        target: tuple[str, str] | None = None,
    ) -> None:
        self.items.append(ReportItem(
            severity=severity,
            code=code,
            message=message,
            source=SourceRef(model=source[0], pk=source[1]) if source else None,
            target=Target(entity=target[0], id=target[1]) if target else None,
        ))

    @property
    def has_fatal(self) -> bool:
        return any(i.severity == "fatal" for i in self.items)

    def counts(self) -> dict[str, int]:
        return {s: sum(1 for i in self.items if i.severity == s) for s in SEVERITIES}

    def sorted_items(self) -> list[ReportItem]:
        """決まった順 (ADR-0031 D9 の冪等性)。語の順、code、出どころ、行き先の順"""
        rank = {s: n for n, s in enumerate(SEVERITIES)}

        def key(i: ReportItem) -> tuple:
            src = (i.source.model, i.source.pk) if i.source else ("", -1)
            tgt = (i.target.entity, i.target.id) if i.target else ("", "")
            return (rank[i.severity], i.code, src, tgt, i.message)

        return sorted(self.items, key=key)

    def to_dict(self, shown: frozenset[str] | set[str] = DEFAULT_SHOWN) -> dict:
        """報告のファイルの形。summary は全件を数え、items は shown の語だけを並べる"""
        return {
            "schema": REPORT_SCHEMA,
            "summary": self.counts(),
            "items": [
                i.model_dump(mode="json", exclude_none=True)
                for i in self.sorted_items()
                if i.severity in shown
            ],
        }

    def to_yaml(self, shown: frozenset[str] | set[str] = DEFAULT_SHOWN) -> str:
        return yaml.safe_dump(self.to_dict(shown), allow_unicode=True, sort_keys=False, width=1000)
