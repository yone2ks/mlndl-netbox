"""補足 YAML (ADR-0031 D7)

NetBox のコアにない情報を与える。mlndl のトポロジーではない (ndl_version がない)。

    supplement_version: "mlndl-netbox-supplement/1"
    layer1: {ethernet_segments: [...]}      # 1. mlndl と同じ区画名。エントリの id ごとの全置換
    layer2: {vteps: [...]}
    netbox:                                 # 2. NetBox のオブジェクトに値を足す
      svi_bindings: [{target: {model: dcim.interface, pk: 3101}, vlan: vlan-100}]
      subinterface_vlan_ids: [{target: {model: dcim.interface, pk: 4201}, vlan_id: 200}]
      vc_unfold: ["dc1-mlag-pair"]
      device_names: [{target: {model: dcim.device, pk: 106}, name: app-server-1}]

- 複数のファイルに分けてよい。全部を読んでから重ねるので、分け方と読む順は結果に影響しない
- 区画名の口の中で同じ id を 2 回書いた、netbox: 区画の中で同じ target に 2 つの値を書いた → fatal
- 消す口はない
- device_names は NetBox で名前のない Device に名前を与える。区画名の口は id で指すので、id のまだない機器を指せない
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .report import Report, SourceRef

SUPPLEMENT_VERSION = "mlndl-netbox-supplement/1"
SECTIONS = ("layer1", "layer2", "layer3", "control_plane")


class SviBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: SourceRef
    vlan: str                    # mlndl の VLAN の id


class SubinterfaceVlanId(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: SourceRef
    vlan_id: int = Field(ge=1, le=4094)


class DeviceName(BaseModel):
    """名前のない Device に与える名前。NetBox の Device.name と同じ扱いで、id は正規化して作る"""

    model_config = ConfigDict(extra="forbid")

    target: SourceRef
    name: str = Field(min_length=1)


class NetBoxSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    svi_bindings: list[SviBinding] = []
    subinterface_vlan_ids: list[SubinterfaceVlanId] = []
    vc_unfold: list[str] = []
    device_names: list[DeviceName] = []


class Supplement(BaseModel):
    """読んだ補足を 1 つにまとめたもの

    entries: {"layer1.ethernet_segments": [エントリ, ...]} (区画名の口)
    """

    model_config = ConfigDict(extra="forbid")

    entries: dict[str, list[dict[str, Any]]] = {}
    netbox: NetBoxSection = Field(default_factory=NetBoxSection)

    def entry_ids(self) -> set[str]:
        return {e["id"] for items in self.entries.values() for e in items}


def load_supplements(paths: list[str | Path], report: Report) -> Supplement | None:
    """ファイルを読み、1 つの Supplement にする。問題は fatal で報告し、None を返す"""
    if not paths:
        return None
    docs: list[tuple[str, dict]] = []
    for p in paths:
        data = yaml.safe_load(Path(p).read_text(encoding="utf-8"))
        docs.append((str(p), data))
    return merge_documents(docs, report)


def merge_documents(docs: list[tuple[str, Any]], report: Report) -> Supplement | None:
    entries: dict[str, list[dict[str, Any]]] = {}
    seen_ids: dict[str, str] = {}
    netbox = NetBoxSection()
    ok = True

    for name, data in docs:
        if not isinstance(data, dict):
            report.add("fatal", "supplement.invalid", f"補足 {name} の最上位がマッピングではありません")
            ok = False
            continue
        version = data.get("supplement_version")
        if version != SUPPLEMENT_VERSION:
            report.add("fatal", "supplement.version",
                       f"補足 {name} の supplement_version が {version!r} です。"
                       f"先頭に supplement_version: \"{SUPPLEMENT_VERSION}\" を書いてください")
            ok = False
            continue
        unknown = set(data) - {"supplement_version", "netbox", *SECTIONS}
        if unknown:
            report.add("fatal", "supplement.invalid",
                       f"補足 {name} に知らないキー {sorted(unknown)} があります。"
                       f"書けるのは {', '.join(SECTIONS)} と netbox です")
            ok = False
        for section in SECTIONS:
            body = data.get(section)
            if body is None:
                continue
            if not isinstance(body, dict):
                report.add("fatal", "supplement.invalid", f"補足 {name} の {section} がマッピングではありません")
                ok = False
                continue
            for collection, items in body.items():
                path = f"{section}.{collection}"
                if not isinstance(items, list):
                    report.add("fatal", "supplement.invalid", f"補足 {name} の {path} がリストではありません")
                    ok = False
                    continue
                for item in items:
                    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                        report.add("fatal", "supplement.invalid",
                                   f"補足 {name} の {path} に id のないエントリがあります。区画名の口は id ごとに重ねます")
                        ok = False
                        continue
                    if item["id"] in seen_ids:
                        report.add("fatal", "supplement.duplicate-id",
                                   f"補足の id {item['id']!r} を 2 回書いています ({seen_ids[item['id']]} と {name})")
                        ok = False
                        continue
                    seen_ids[item["id"]] = name
                    entries.setdefault(path, []).append(item)
        if data.get("netbox") is not None:
            try:
                part = NetBoxSection.model_validate(data["netbox"])
            except ValidationError as exc:
                report.add("fatal", "supplement.invalid", f"補足 {name} の netbox: 区画: {exc}")
                ok = False
                continue
            netbox.svi_bindings.extend(part.svi_bindings)
            netbox.subinterface_vlan_ids.extend(part.subinterface_vlan_ids)
            netbox.vc_unfold.extend(part.vc_unfold)
            netbox.device_names.extend(part.device_names)

    for label, targets in (
        ("svi_bindings", [b.target for b in netbox.svi_bindings]),
        ("subinterface_vlan_ids", [b.target for b in netbox.subinterface_vlan_ids]),
        ("device_names", [b.target for b in netbox.device_names]),
    ):
        seen: set[SourceRef] = set()
        for t in targets:
            if t in seen:
                report.add("fatal", "supplement.duplicate-target",
                           f"netbox.{label} に同じ対象 ({t.model} {t.pk}) を 2 回書いています",
                           source=(t.model, t.pk))
                ok = False
            seen.add(t)

    for entry in netbox.device_names:
        if entry.target.model != "dcim.device":
            report.add("fatal", "supplement.invalid",
                       f"netbox.device_names の target は dcim.device だけを指せます ({entry.target.model} {entry.target.pk})。"
                       f"VC と VM は NetBox で名前が必須です",
                       source=(entry.target.model, entry.target.pk))
            ok = False

    if not ok:
        return None
    return Supplement(entries=entries, netbox=netbox)
