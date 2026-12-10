"""アダプターの設定 (ADR-0031 D3・D5・D8)

```yaml
scope:                      # どれかに当たる機器を範囲に入れる (OR)。どれも書かなければ全部
  sites: [tokyo-dc]         # Site の slug
  tags: [mlndl]             # タグの slug
  tenants: [acme]           # Tenant の slug
  devices: [core1]          # Device の name
custom_fields:              # 名前は利用者が決める (D8)。どれも任意
  skip: mlndl_skip          # 真なら写さない
  device_type: mlndl_device_type   # device_type の上書き
skip_tag: mlndl-skip        # このタグの付いた機器と IF は写さない
fail_on: [fatal]            # CLI の終了コードを 0 以外にする語。fatal は常に含む
report_show: [fatal, dropped, transformed]   # 報告のファイルに 1 件ずつ並べる語
meta:
  name: dc1                 # 出力の meta.name
```
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .report import DEFAULT_SHOWN, Severity


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sites: list[str] = []
    tags: list[str] = []
    tenants: list[str] = []
    devices: list[str] = []

    @property
    def empty(self) -> bool:
        return not (self.sites or self.tags or self.tenants or self.devices)


class CustomFieldNames(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skip: str | None = None
    device_type: str | None = None


class MetaConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None


class AdapterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Scope = Field(default_factory=Scope)
    custom_fields: CustomFieldNames = Field(default_factory=CustomFieldNames)
    skip_tag: str | None = None
    fail_on: list[Severity] = ["fatal"]
    report_show: list[Severity] = sorted(DEFAULT_SHOWN)
    meta: MetaConfig = Field(default_factory=MetaConfig)


def load_config(path: str | Path | None) -> AdapterConfig:
    if path is None:
        return AdapterConfig()
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return AdapterConfig.model_validate(data)
