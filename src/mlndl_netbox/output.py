"""トポロジーを YAML に書く (ADR-0031 D9 の冪等性)

mlndl の YAML エクスポーターと違い、空の一覧と空の層を書かない。キーの順はモデルの順、一覧の順は transform が決めた順。
"""

from __future__ import annotations

from typing import Any

import yaml
from mlndl import MLNDLTopology


def dump_topology(topology: MLNDLTopology) -> str:
    data = topology.model_dump(mode="json", exclude_none=True, exclude_unset=True, by_alias=True)
    return yaml.safe_dump(_prune(data), allow_unicode=True, sort_keys=False, width=1000)


def _prune(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            v = _prune(v)
            if v in ([], {}) and k != "network_types":
                continue
            out[k] = v
        return out
    if isinstance(value, list):
        return [_prune(v) for v in value]
    return value
