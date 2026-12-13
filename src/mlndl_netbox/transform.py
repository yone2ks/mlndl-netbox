"""IR + 補足 + 設定 → mlndl のトポロジー + 報告 (ADR-0031 D2)

transform は純粋関数。NetBox の API を読まず、ファイルも書かない。入力が同じなら出力も報告も同じ (D4・D9)。

実装 1 の範囲 (L1): Device・Site・Interface・Cable・LAG・Virtual Chassis・Circuit。
実装 2 の範囲 (L2 / L3 と VM) は layer23.py。
写像の規則は ADR-0032 (informative)。規則を変えたら ADR-0032 を直す。
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any

from mlndl import LANGUAGE_VERSION, MLNDLTopology, validate
from pydantic import ValidationError

from . import ids
from .config import AdapterConfig
from .ir import CablePath, Device, Interface, NetBoxIR
from .layer23 import Layer23Mixin
from .report import Report
from .speed import format_kbps, kbps_to_link_speed
from .supplement import Supplement

MIN_NETBOX_VERSION = (4, 5)

# ADR-0032 D2 #18・D3: mlndl に書かない Interface の種類 (無線・セルラー・スタック)
_OUT_OF_SCOPE_TYPE = re.compile(
    r"^(ieee802\.11|other-wireless|ieee802\.15|gsm|cdma|lte|4g|5g|"
    r"cisco-stackwise|cisco-nexus-fabric|juniper-vcp|extreme-summitstack|stacking)"
)

LAYER1_COLLECTIONS = ("nodes", "interfaces", "links", "lags", "ethernet_segments")


@dataclass
class _Node:
    id: str
    devices: list[Device]                 # 畳んだ VC ならメンバー全部
    folded_vc: int | None = None          # 畳んだ VC の PK
    entry: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Box:
    """事業者網の箱 (ADR-0017 D7・ADR-0032 D2 #36・#37)"""

    id: str
    entry: dict[str, Any]
    source: tuple[str, int]
    port_names: set[str] = field(default_factory=set)


def transform(
    ir: NetBoxIR,
    supplement: Supplement | None,
    config: AdapterConfig,
) -> tuple[MLNDLTopology | None, Report]:
    """ADR-0031 D2 の変換の本体。fatal があればトポロジーは None"""
    report = Report()
    topology = _Transformer(ir, supplement or Supplement(), config, report).run()
    return topology, report


class _Transformer(Layer23Mixin):
    def __init__(self, ir: NetBoxIR, supplement: Supplement, config: AdapterConfig, report: Report) -> None:
        self.ir = ir
        self.sup = supplement
        self.config = config
        self.report = report
        self.alloc = ids.IdAllocator()
        self.source_refs: dict[str, set[tuple[str, int]]] = {}
        self.sites_used: dict[str, str] = {}

        self.sites = {s.id: s for s in ir.sites}
        self.tenants = {t.id: t for t in ir.tenants}
        self.roles = {r.id: r for r in ir.device_roles}
        self.platforms = {p.id: p for p in ir.platforms}
        self.device_types = {d.id: d for d in ir.device_types}
        self.vcs = {v.id: v for v in ir.virtual_chassis}
        self.devices = {d.id: d for d in ir.devices}
        self.interfaces = {i.id: i for i in ir.interfaces}
        self.paths: dict[int, CablePath] = {p.origin: p for p in ir.cable_paths}
        self.devices_with_interfaces = {i.device for i in ir.interfaces}
        self.circuits = {c.id: c for c in ir.circuits}
        self.terminations = {t.id: t for t in ir.circuit_terminations}
        self.provider_networks = {p.id: p for p in ir.provider_networks}
        self.term_objects = {
            "dcim.region": {r.id: r for r in ir.regions},
            "dcim.sitegroup": {g.id: g for g in ir.site_groups},
            "dcim.location": {loc.id: loc for loc in ir.locations},
        }

        self.node_of_device: dict[int, _Node] = {}
        self.l1_if: dict[int, str] = {}           # Interface の PK → L1 IF の id
        self.if_entries: dict[int, dict] = {}
        self.lag_entries: dict[int, dict] = {}
        self.link_entries: list[dict] = []
        self.boxes: dict[tuple[str, int], _Box] = {}
        self.box_ports: list[dict] = []
        self.stack_pairs: dict[tuple[int, int], CablePath] = {}
        self.supplied_names: dict[int, str] = {}  # 補足の netbox.device_names で名前を与えた Device の PK → 名前
        self._init_l23()

    # ── 全体の流れ ─────────────────────────────────────────────

    def run(self) -> MLNDLTopology | None:
        if not self._check_version():
            return None
        in_scope = self._apply_device_names(self._select_devices())
        if self.report.has_fatal:
            return None
        nodes = self._build_nodes(in_scope)
        if self.report.has_fatal:
            return None
        self._build_interfaces(nodes)
        if self.report.has_fatal:
            return None
        self._build_links()
        self._build_vms()
        if self.report.has_fatal:
            return None
        self._build_layer23()
        if self.report.has_fatal:
            return None
        data = self._assemble(nodes)
        self._apply_supplement(data)
        self._after_supplement_l23(data)
        if self.report.has_fatal:
            return None
        return self._finish(data)

    def _check_version(self) -> bool:
        m = re.match(r"^v?(\d+)\.(\d+)", self.ir.netbox_version.strip())
        if not m:
            self.report.add("fatal", "netbox.version",
                            f"NetBox の版 {self.ir.netbox_version!r} を読めません (ADR-0031 D10)")
            return False
        version = (int(m.group(1)), int(m.group(2)))
        if version < MIN_NETBOX_VERSION:
            self.report.add("fatal", "netbox.version",
                            f"NetBox {self.ir.netbox_version} は対象外です。4.5 以降が要ります (試験する版は 4.7。ADR-0031 D10)")
            return False
        return True

    # ── 範囲 (ADR-0031 D3) ────────────────────────────────────

    def _skipped(self, tags: list[str], custom_fields: dict[str, object]) -> bool:
        if self.config.skip_tag and self.config.skip_tag in tags:
            return True
        cf = self.config.custom_fields.skip
        return bool(cf and custom_fields.get(cf))

    def _select_devices(self) -> list[Device]:
        scope = self.config.scope
        selected: list[Device] = []
        for dev in sorted(self.ir.devices, key=lambda d: d.id):
            if self._skipped(dev.tags, dev.custom_fields):
                self.report.add("out_of_scope", "scope.skipped",
                                f"機器 {dev.name!r} に写さない印が付いています", source=("dcim.device", dev.id))
                continue
            if self._is_patch_panel(dev):
                self.report.add("out_of_scope", "device.patch-panel",
                                f"機器 {dev.name!r} は IF がなく前面 / 背面のポートだけを持つので、盤とみなして書きません。"
                                f"盤はケーブルの経路として畳み、リンクの description に残します (ADR-0005 D3-2)",
                                source=("dcim.device", dev.id))
                continue
            if not scope.empty and not self._matches(dev):
                self.report.add("out_of_scope", "scope.excluded",
                                f"機器 {dev.name!r} は範囲の選び方に当たりません", source=("dcim.device", dev.id))
                continue
            selected.append(dev)
        return selected

    # ── 補足で与える機器の名前 (ADR-0031 D7 の device_names) ────────

    def _apply_device_names(self, selected: list[Device]) -> list[Device]:
        """名前のない Device に補足の名前を当てる。NetBox の名前は上書きしない"""
        entries = self.sup.netbox.device_names
        if not entries:
            return selected
        in_scope = {d.id for d in selected}
        unfold = set(self.sup.netbox.vc_unfold)
        for entry in entries:
            pk, name = entry.target.pk, entry.name
            source = ("dcim.device", pk)
            dev = self.devices.get(pk)
            if dev is None:
                unnamed = sorted(d.id for d in self.ir.devices if not d.name)
                hint = f"名前のない機器の PK: {unnamed}" if unnamed else "IR に名前のない機器はありません"
                self.report.add("fatal", "supplement.unknown-target",
                                f"netbox.device_names の target (dcim.device {pk}) が IR にありません。{hint}",
                                source=source)
                continue
            if dev.name:
                self.report.add("fatal", "device.named-in-netbox",
                                f"Device {pk} には NetBox の名前 {dev.name!r} があるので、補足の名前 {name!r} は使えません。"
                                f"device_names は名前のない機器のためのものです。id を変えたいときは NetBox の名前を直してください",
                                source=source)
                continue
            if pk not in in_scope:
                self.report.add("dropped", "supplement.target-out-of-scope",
                                f"補足の名前 {name!r} を与えた Device {pk} は範囲の外か写さない印が付いているので、使いませんでした",
                                source=source)
                continue
            vc = self.vcs.get(dev.virtual_chassis) if dev.virtual_chassis else None
            if vc and vc.name not in unfold:
                self.report.add("dropped", "supplement.target-folded",
                                f"Device {pk} は VC {vc.name!r} のメンバーで、VC の名前の 1 台に畳むので、補足の名前 {name!r} は使いませんでした。"
                                f"メンバーを別の機器にするなら netbox.vc_unfold に {vc.name!r} を書いてください (ADR-0032 D5)",
                                source=source)
                continue
            self.supplied_names[pk] = name
        if not self.supplied_names:
            return selected
        named = []
        for dev in selected:
            if dev.id in self.supplied_names:
                dev = dev.model_copy(update={"name": self.supplied_names[dev.id]})
                self.devices[dev.id] = dev
            named.append(dev)
        return named

    def _is_patch_panel(self, dev: Device) -> bool:
        """IF を 1 つも持たず、前面 / 背面のポートを持つ機器。名前や role では決めない"""
        has_ports = dev.front_port_count > 0 or dev.rear_port_count > 0
        return has_ports and dev.id not in self.devices_with_interfaces

    def _matches(self, dev: Device) -> bool:
        scope = self.config.scope
        site = self.sites.get(dev.site) if dev.site else None
        tenant = self.tenants.get(dev.tenant) if dev.tenant else None
        return bool(
            (site and site.slug in scope.sites)
            or (tenant and tenant.slug in scope.tenants)
            or set(dev.tags) & set(scope.tags)
            or (dev.name and dev.name in scope.devices)
        )

    # ── 機器 (ADR-0032 D2-1・D5) ──────────────────────────────

    def _build_nodes(self, devices: list[Device]) -> list[_Node]:
        unfold = set(self.sup.netbox.vc_unfold)
        groups: dict[int, list[Device]] = {}
        singles: list[Device] = []
        for dev in devices:
            vc = self.vcs.get(dev.virtual_chassis) if dev.virtual_chassis else None
            if vc and vc.name not in unfold:
                groups.setdefault(vc.id, []).append(dev)
            else:
                singles.append(dev)
                if vc:
                    self.report.add("transformed", "vc.unfolded",
                                    f"VC {vc.name!r} は補足の netbox.vc_unfold にあるので畳まず、"
                                    f"メンバー {dev.name!r} を 1 台の機器にしました (ADR-0032 D5)",
                                    source=("dcim.device", dev.id))

        # (出どころのモデル, PK) の順に払い出す。衝突したら後のほうに -N が付く
        candidates: list[tuple[str, int, str | None, list[Device]]] = []
        for dev in singles:
            candidates.append(("dcim.device", dev.id, dev.name, [dev]))
        for vc_id, members in groups.items():
            candidates.append(("dcim.virtualchassis", vc_id, self.vcs[vc_id].name, members))
        candidates.sort(key=lambda c: (c[0], c[1]))

        # 補足の名前から作る id は、NetBox の名前から作る id と重なったら止める (黙って -N を付けない)
        netbox_bases: dict[str, int] = {}
        for model, pk, name, _ in candidates:
            if name and not (model == "dcim.device" and pk in self.supplied_names):
                netbox_bases.setdefault(ids.normalize(name), pk)
        supplied_bases: dict[str, int] = {}

        nodes: list[_Node] = []
        for model, pk, name, members in candidates:
            if not name:
                self.report.add("fatal", "device.no-name",
                                "Device に name がないので id を作れません。NetBox で名前を付けるか、"
                                f"補足の netbox.device_names に {{target: {{model: dcim.device, pk: {pk}}}, name: ...}} と書いてください "
                                "(ADR-0002 D6 の 5・ADR-0031 D7)",
                                source=(model, pk))
                continue
            base = ids.normalize(name)
            supplied = model == "dcim.device" and pk in self.supplied_names
            if supplied:
                other = netbox_bases.get(base, supplied_bases.get(base))
                if other is not None:
                    self.report.add("fatal", "device.name-collision",
                                    f"補足の名前 {name!r} から作る id {base!r} が、Device {other} の id と重なります。"
                                    f"補足の名前を変えてください (補足の名前には -N を付けません。ADR-0031 D7)",
                                    source=(model, pk))
                    continue
                supplied_bases[base] = pk
            if not ids.ID_PATTERN.match(base):
                self.report.add("fatal", "id.invalid",
                                f"名前 {name!r} から id を作れません (正規化すると {base!r})。"
                                f"英字で始まる名前にしてください (ADR-0002 D6 の 5)",
                                source=(model, pk))
                continue
            node_id = self._allocate(base, (model, pk), "layer1.nodes", f"機器の名前 {name!r}")
            node = _Node(id=node_id, devices=members, folded_vc=pk if model == "dcim.virtualchassis" else None)
            if node.folded_vc is not None and not self._fold_vc(node, name):
                continue
            node.entry = self._node_entry(node, name)
            if supplied:
                self.report.add("transformed", "device.name-from-supplement",
                                f"NetBox で名前のない Device {pk} に、補足の名前 {name!r} を与えました。"
                                f"NetBox にも同じ名前を付けると、補足から外せます (ADR-0031 D7)",
                                source=(model, pk), target=("layer1.nodes", node_id))
            for dev in members:
                self.node_of_device[dev.id] = node
                self._ref(node_id, "dcim.device", dev.id)
            nodes.append(node)
        return nodes

    def _fold_vc(self, node: _Node, name: str) -> bool:
        vc = self.vcs[node.folded_vc]
        source = ("dcim.virtualchassis", vc.id)
        master = self.devices.get(vc.master) if vc.master else None
        if master is None:
            self.report.add("fatal", "vc.no-master",
                            f"VC {name!r} に master がないので、master から取る値 (site・device_type など) が決まりません。"
                            f"NetBox で master を決めるか、補足の netbox.vc_unfold に書いてください (ADR-0032 D5)",
                            source=source)
            return False
        for attr, label in (("site", "Site"), ("device_type", "DeviceType")):
            values = {getattr(d, attr) for d in node.devices}
            if len(values) > 1:
                self.report.add("fatal", "vc.member-mismatch",
                                f"VC {name!r} のメンバーで {label} が食い違います。NetBox のモデリングを確かめてください (ADR-0032 D5)",
                                source=source)
                return False
        self.report.add("transformed", "vc.collapsed",
                        f"VC {name!r} のメンバー {len(node.devices)} 台を 1 台の機器に畳みました。"
                        f"site・role・device_type は master {master.name!r} から取ります",
                        source=source, target=("layer1.nodes", node.id))
        return True

    def _node_entry(self, node: _Node, name: str) -> dict[str, Any]:
        if node.folded_vc is not None:
            rep = self.devices[self.vcs[node.folded_vc].master]   # master (_fold_vc で確かめた)
        else:
            rep = node.devices[0]
        entry: dict[str, Any] = {"id": node.id, "name": name, "implementation": "physical"}
        role = self.roles.get(rep.role) if rep.role else None
        if role:
            entry["role"] = role.slug
        device_type = self._device_type(rep)
        if device_type:
            entry["device_type"] = device_type
        labels: dict[str, str] = {}
        site = self.sites.get(rep.site) if rep.site else None
        if site:
            slug = ids.normalize(site.slug)
            labels["site"] = slug
            self.sites_used[slug] = site.name
        tenant = self.tenants.get(rep.tenant) if rep.tenant else None
        if tenant:
            labels["tenant"] = ids.normalize(tenant.slug)
        if labels:
            entry["labels"] = labels
        return entry

    def _device_type(self, dev: Device) -> str | None:
        cf = self.config.custom_fields.device_type
        if cf and isinstance(dev.custom_fields.get(cf), str) and dev.custom_fields[cf]:
            return str(dev.custom_fields[cf])
        if dev.platform and dev.platform in self.platforms:
            return self.platforms[dev.platform].slug
        if dev.device_type and dev.device_type in self.device_types:
            return self.device_types[dev.device_type].slug
        return None

    # ── IF と LAG (ADR-0032 D2-2・D3・D5) ─────────────────────

    def _build_interfaces(self, nodes: list[_Node]) -> None:
        renames = self._vc_renames(nodes)
        for iface in sorted(self.ir.interfaces, key=lambda i: i.id):
            node = self.node_of_device.get(iface.device)
            if node is None:
                continue                                  # 範囲の外の機器の IF
            source = ("dcim.interface", iface.id)
            if self._skipped(iface.tags, iface.custom_fields):
                self.report.add("out_of_scope", "scope.skipped",
                                f"IF {iface.name!r} に写さない印が付いています", source=source)
                continue
            kind = self._classify(iface)
            if kind is None:
                continue
            name = renames.get(iface.id, iface.name)
            if kind == "virtual":
                self.virtual_ifaces[iface.id] = name
            elif kind == "lag":
                if iface.lag is not None:
                    self.report.add("fatal", "lag.nested",
                                    f"LAG {iface.name!r} が別の LAG のメンバーです。mlndl の LAG の members は L1 IF だけです (ADR-0032 D2 #9)",
                                    source=source)
                    continue
                lag_id = self._allocate(ids.join("lag", node.id, name), source, "layer1.lags", f"LAG {name!r}")
                entry = {"id": lag_id, "node": node.id, "name": name}
                if iface.description:
                    entry["description"] = iface.description
                self.lag_entries[iface.id] = entry
                self._ref(lag_id, *source)
            else:
                if_id = self._allocate(ids.join(node.id, name), source, "layer1.interfaces", f"IF {name!r}")
                entry = {"id": if_id, "node": node.id, "name": name}
                if iface.description:
                    entry["description"] = iface.description
                self.if_entries[iface.id] = entry
                self.l1_if[iface.id] = if_id
                self._ref(if_id, *source)
                if iface.mgmt_only:
                    self.report.add("out_of_scope", "interface.mgmt-only",
                                    "mgmt_only は写しません。管理のリンクは補足で link_role: management と書けます (ADR-0032 D2 #14)",
                                    source=source)
            if iface.id in renames and kind != "virtual":
                self.report.add("transformed", "vc.member-rename",
                                f"VC を畳んだので、メンバーどうしで同じ名前の IF {iface.name!r} を {name!r} にしました (ADR-0032 D5)",
                                source=source, target=("layer1.lags" if kind == "lag" else "layer1.interfaces",
                                                       (self.lag_entries if kind == "lag" else self.if_entries)[iface.id]["id"]))
        self._fill_lag_members()

    def _classify(self, iface: Interface) -> str | None:
        """'l1' / 'lag' / 'virtual' / None (写さない。報告は済ませる)"""
        source = ("dcim.interface", iface.id)
        t = iface.type
        if t == "lag":
            return "lag"
        if t == "bridge" or iface.bridge is not None:
            self.report.add("dropped", "interface.bridge",
                            f"IF {iface.name!r} は bridge です。bridge か vSwitch のどちらかを決められないので、補足で書いてください (ADR-0032 D1)",
                            source=source)
            return None
        if t == "virtual":
            return "virtual"            # サブ IF・ループバック・SVI・トンネルの端。L2 / L3 で写す (layer23.py)
        if t == "channel" or (iface.parent is not None and t != "virtual"):
            self.report.add("dropped", "interface.breakout",
                            f"IF {iface.name!r} はブレークアウト (親の IF を持つ物理の IF) です。ブレークアウトは先送りしました (ADR-0032 D2 #17)",
                            source=source)
            return None
        if _OUT_OF_SCOPE_TYPE.match(t):
            self.report.add("out_of_scope", "interface.type",
                            f"IF {iface.name!r} の type {t!r} (無線・セルラー・スタック) は mlndl に書きません (ADR-0032 D2 #18)",
                            source=source)
            return None
        return "l1"

    def _vc_renames(self, nodes: list[_Node]) -> dict[int, str]:
        """畳んだ VC で、メンバーどうしで同じ名前になる IF を <name>-member<vc_position> にする"""
        renames: dict[int, str] = {}
        for node in nodes:
            if node.folded_vc is None:
                continue
            by_name: dict[str, list[Interface]] = {}
            member_ids = {d.id for d in node.devices}
            for iface in self.ir.interfaces:
                if iface.device in member_ids:
                    by_name.setdefault(iface.name, []).append(iface)
            for name, group in by_name.items():
                if len({i.device for i in group}) < 2:
                    continue
                for iface in group:
                    pos = self.devices[iface.device].vc_position
                    if pos is None:
                        self.report.add("fatal", "vc.no-position",
                                        f"VC のメンバー {self.devices[iface.device].name!r} に vc_position がないので、"
                                        f"同じ名前の IF {name!r} を改名できません (ADR-0032 D5)",
                                        source=("dcim.device", iface.device))
                        continue
                    renames[iface.id] = f"{name}-member{pos}"
        return renames

    def _fill_lag_members(self) -> None:
        members: dict[int, list[int]] = {}
        for pk in sorted(self.l1_if):
            iface = self.interfaces[pk]
            if iface.lag is not None and iface.lag in self.lag_entries:
                members.setdefault(iface.lag, []).append(pk)
        for lag_pk in list(self.lag_entries):
            entry = self.lag_entries[lag_pk]
            ok: list[str] = []
            for pk in members.get(lag_pk, []):
                if_entry = self.if_entries[pk]
                if if_entry["node"] != entry["node"]:
                    self.report.add("dropped", "lag.member-other-node",
                                    f"LAG {entry['name']!r} のメンバー {if_entry['name']!r} が別の機器にあります。"
                                    f"mlndl の LAG は機器 1 台です。複数の機器の脚は補足の ethernet_segments で束ねてください (ADR-0023)",
                                    source=("dcim.interface", pk), target=("layer1.lags", entry["id"]))
                    continue
                ok.append(if_entry["id"])
            if not ok:
                self.report.add("dropped", "lag.no-members",
                                f"LAG {entry['name']!r} に写せるメンバーがないので、LAG を書きません (mlndl の LAG の members は 1 つ以上。ADR-0028)",
                                source=("dcim.interface", lag_pk), target=("layer1.lags", entry["id"]))
                self.source_refs.pop(entry["id"], None)
                del self.lag_entries[lag_pk]
                continue
            entry["members"] = sorted(ok)

    # ── ケーブルと回線 (ADR-0032 D10・D2-5) ────────────────────

    def _build_links(self) -> None:
        pairs: dict[tuple[int, int], CablePath] = {}
        to_boxes: list[tuple[CablePath, tuple[str, int]]] = []
        for pk in sorted(self.l1_if):
            iface = self.interfaces[pk]
            source = ("dcim.interface", pk)
            path = self.paths.get(pk)
            if path is None:
                if iface.mark_connected:
                    self.report.add("dropped", "link.mark-connected",
                                    f"IF {iface.name!r} はケーブルなしで接続済みの印 (mark_connected) です。相手が分からないので L1 リンクを作りません (ADR-0032 D2 #15)",
                                    source=source)
                continue
            if path.split or len(path.destinations) > 1:
                self.report.add("dropped", "link.split",
                                f"IF {iface.name!r} からの経路が分かれています。L1 リンクを作りません (ADR-0032 D10)",
                                source=source)
                continue
            if not path.destinations:
                self.report.add("dropped", "link.incomplete",
                                f"IF {iface.name!r} からの経路が途切れています。L1 リンクを作りません (ADR-0032 D10)",
                                source=source)
                continue
            dest = path.destinations[0]
            if dest.model == "dcim.interface":
                self._pair(pk, dest.pk, path, pairs)
            elif dest.model == "circuits.providernetwork":
                to_boxes.append((path, ("circuits.providernetwork", dest.pk)))
            else:
                box_key = self._termination_box(dest.pk, iface)
                if box_key is not None:
                    to_boxes.append((path, box_key))

        for (a, b), path in sorted(pairs.items()):
            self._link_between(a, b, path)
        for key, path in sorted(self.stack_pairs.items()):
            self._stack_cable(key, path)
        for path, box_key in sorted(to_boxes, key=lambda x: x[0].origin):
            self._link_to_box(path, box_key)

    def _pair(self, a: int, b: int, path: CablePath, pairs: dict) -> None:
        iface = self.interfaces[a]
        peer = self.interfaces.get(b)
        source = ("dcim.interface", a)
        if peer is None or peer.device not in self.node_of_device:
            self.report.add("dropped", "link.peer-out-of-scope",
                            f"IF {iface.name!r} の相手の機器は範囲の外です。L1 リンクを作りません (ADR-0031 D3)",
                            source=source)
            return
        if b not in self.l1_if:
            self.report.add("dropped", "link.peer-not-l1",
                            f"IF {iface.name!r} の相手の IF {peer.name!r} は L1 IF として写していません。L1 リンクを作りません",
                            source=source)
            return
        node_a = self.node_of_device[iface.device]
        node_b = self.node_of_device[peer.device]
        key = (min(a, b), max(a, b))
        if node_a is node_b and node_a.folded_vc is not None and iface.device != peer.device:
            self.stack_pairs.setdefault(key, path)
            return
        pairs.setdefault(key, path)

    def _termination_box(self, term_pk: int, iface: Interface) -> tuple[str, int] | None:
        term = self.terminations.get(term_pk)
        source = ("dcim.interface", iface.id)
        if term and term.termination_type in self.term_objects and term.termination_id is not None:
            return (term.termination_type, term.termination_id)
        if term and term.termination_type == "circuits.providernetwork" and term.termination_id is not None:
            return ("circuits.providernetwork", term.termination_id)
        self.report.add("dropped", "link.incomplete",
                        f"IF {iface.name!r} からの回線の向こう側がどの機器にもつながっていません。L1 リンクを作りません (ADR-0032 D10)",
                        source=source)
        return None

    def _link_between(self, a: int, b: int, path: CablePath) -> None:
        ia, ib = self.interfaces[a], self.interfaces[b]
        # 経路は origin から見た向き。回線の終端の順も origin の側から並ぶ
        if path.origin != a:
            ia, ib = ib, ia
        ends = sorted([self.l1_if[a], self.l1_if[b]])
        nodes = sorted([self.if_entries[a]["node"], self.if_entries[b]["node"]])
        source = ("dcim.cable", path.cables[0]) if path.cables else ("dcim.interface", a)
        link_id = self._allocate(ids.join("link", *nodes), source, "layer1.links", f"{nodes[0]} と {nodes[1]} の間のリンク")
        entry: dict[str, Any] = {"id": link_id, "endpoints": ends}
        terms = path.circuit_terminations
        speed = self._speed(link_id, [(ia, terms[0] if terms else None), (ib, terms[-1] if terms else None)])
        if speed:
            entry["link_speed"] = speed
        desc = self._description(path)
        if desc:
            entry["description"] = desc
        self.link_entries.append(entry)
        self._refs_of_path(link_id, path)

    def _stack_cable(self, key: tuple[int, int], path: CablePath) -> None:
        a, b = key
        self.report.add("out_of_scope", "vc.stack-cable",
                        f"畳んだ VC のメンバーどうしを結ぶケーブル ({self.interfaces[a].name} ↔ {self.interfaces[b].name}) は、"
                        f"1 台の中の線になるので L1 リンクにしません (ADR-0032 D5)",
                        source=("dcim.cable", path.cables[0]) if path.cables else ("dcim.interface", a))

    def _link_to_box(self, path: CablePath, box_key: tuple[str, int]) -> None:
        iface = self.interfaces[path.origin]
        box = self._box(box_key)
        node_entry = self.node_of_device[iface.device].entry
        site = node_entry.get("labels", {}).get("site") or node_entry["id"]
        port_name = site
        n = 2
        while port_name in box.port_names:
            port_name = f"{site}-{n}"
            n += 1
        box.port_names.add(port_name)
        port_source = ("circuits.circuittermination", path.circuit_terminations[-1]) \
            if path.circuit_terminations else box.source
        port_id = self._allocate(ids.join(box.id, port_name), port_source, "layer1.interfaces", f"箱のポート {port_name!r}")
        self.box_ports.append({"id": port_id, "node": box.id, "name": port_name})
        if path.circuit_terminations:
            self._ref(port_id, *port_source)

        node_id = self.if_entries[path.origin]["node"]
        link_id = self._allocate(ids.join("link", *sorted([node_id, box.id])), port_source, "layer1.links",
                                  f"{node_id} と {box.id} の間のリンク")
        entry: dict[str, Any] = {"id": link_id, "endpoints": sorted([self.l1_if[path.origin], port_id])}
        speed = self._speed(link_id, [(iface, path.circuit_terminations[0] if path.circuit_terminations else None)])
        if speed:
            entry["link_speed"] = speed
        desc = self._description(path)
        if desc:
            entry["description"] = desc
        self.link_entries.append(entry)
        self._refs_of_path(link_id, path)

    def _box(self, key: tuple[str, int]) -> _Box:
        if key in self.boxes:
            return self.boxes[key]
        model, pk = key
        if model == "circuits.providernetwork":
            pn = self.provider_networks.get(pk)
            name = pn.name if pn else f"provider-network-{pk}"
        else:
            obj = self.term_objects[model].get(pk)
            name = obj.name if obj else f"{model.split('.')[-1]}-{pk}"
        base = ids.normalize(name)
        if not ids.ID_PATTERN.match(base):
            base = ids.join("net", name)
        box_id = self._allocate(base, key, "layer1.nodes", f"箱の名前 {name!r}")
        entry = {"id": box_id, "name": name, "role": "provider-network"}
        box = _Box(id=box_id, entry=entry, source=key)
        self.boxes[key] = box
        self._ref(box_id, *key)
        if model != "circuits.providernetwork":
            self.report.add("transformed", "circuit.non-provider-box",
                            f"回線の終端が {model} の {name!r} です。事業者網そのものではありませんが、"
                            f"相手の設備のまとまりとして箱 (role: provider-network) にしました (ADR-0032 D2 #37)",
                            source=key, target=("layer1.nodes", box_id))
        return box

    def _speed(self, link_id: str, ends: list[tuple[Interface, int | None]]) -> str | None:
        speeds: list[int] = []
        for iface, term_pk in ends:
            if iface.speed:
                speeds.append(iface.speed)
                continue
            term = self.terminations.get(term_pk) if term_pk is not None else None
            if term and term.port_speed:
                speeds.append(term.port_speed)
                self.report.add("transformed", "link.speed-from-port-speed",
                                f"IF {iface.name!r} に速度がないので、回線の終端の port_speed ({format_kbps(term.port_speed)}) を使いました (ADR-0032 D10)",
                                source=("circuits.circuittermination", term.id), target=("layer1.links", link_id))
        if not speeds:
            return None
        if len(set(speeds)) > 1:
            self.report.add("transformed", "link.speed-mismatch",
                            f"両端の速度が食い違います ({' / '.join(format_kbps(s) for s in speeds)})。小さいほうを書きました (ADR-0032 D10)",
                            source=("dcim.interface", ends[0][0].id), target=("layer1.links", link_id))
        return kbps_to_link_speed(min(speeds))

    def _description(self, path: CablePath) -> str | None:
        """通った盤と回線 (ADR-0005 D3-2・ADR-0017 D4)。書式はアダプターが決め、下流は読み取らない"""
        parts: list[str] = []
        if path.via:
            parts.append("via " + " -> ".join(path.via))
        seen: set[int] = set()
        for term_pk in path.circuit_terminations:
            term = self.terminations.get(term_pk)
            if term is None or term.circuit in seen:
                continue
            seen.add(term.circuit)
            circuit = self.circuits.get(term.circuit)
            if circuit is None:
                continue
            detail = circuit.provider
            if circuit.commit_rate:
                detail += f", commit {format_kbps(circuit.commit_rate)}"
            parts.append(f"circuit {circuit.cid} ({detail})")
        return "; ".join(parts) or None

    def _refs_of_path(self, link_id: str, path: CablePath) -> None:
        for cable in path.cables:
            self._ref(link_id, "dcim.cable", cable)
        for term_pk in path.circuit_terminations:
            term = self.terminations.get(term_pk)
            if term:
                self._ref(link_id, "circuits.circuit", term.circuit)

    # ── 組み立てと補足 (ADR-0031 D6・D7・D9) ──────────────────

    def _assemble(self, nodes: list[_Node]) -> dict[str, Any]:
        layer1 = {
            "nodes": [n.entry for n in nodes] + [b.entry for b in self.boxes.values()] + self.vm_nodes,
            "interfaces": list(self.if_entries.values()) + self.box_ports + list(self.vm_if_entries.values()),
            "links": self.link_entries,
            "lags": list(self.lag_entries.values()),
        }
        meta: dict[str, Any] = {}
        if self.config.meta.name:
            meta["name"] = self.config.meta.name
        sections = self._layer23_sections()
        types = ["l1-physical"]
        if any(sections["layer2"].values()):
            types.append("l2-network")
        if any(sections["layer3"].values()):
            types.append("l3-unicast")
        meta["network_types"] = types
        return {"ndl_version": LANGUAGE_VERSION, "meta": meta, "layer1": layer1, **sections}

    def _apply_supplement(self, data: dict[str, Any]) -> None:
        for path, items in sorted(self.sup.entries.items()):
            section, collection = path.split(".", 1)
            target = data.setdefault(section, {}).setdefault(collection, [])
            if not isinstance(target, list):
                self.report.add("fatal", "supplement.invalid", f"補足の {path} は mlndl の一覧ではありません")
                continue
            position = {e.get("id"): n for n, e in enumerate(target)}
            for item in items:
                if item["id"] in position:
                    target[position[item["id"]]] = item
                    self.report.add("transformed", "supplement.replaced",
                                    f"{path} の {item['id']!r} を補足のエントリで丸ごと置き換えました (ADR-0031 D7)",
                                    target=(path, item["id"]))
                else:
                    target.append(item)

    def _finish(self, data: dict[str, Any]) -> MLNDLTopology | None:
        for section in ("layer1", "layer2", "layer3", "control_plane"):
            body = data.get(section)
            if not body:
                continue
            for collection, items in body.items():
                if isinstance(items, list) and all(isinstance(e, dict) and "id" in e for e in items):
                    items.sort(key=lambda e: e["id"])
        data["meta"]["netbox"] = {
            "sites": dict(sorted(self.sites_used.items())),
            "source_refs": {
                k: [{"model": m, "pk": p} for m, p in sorted(v)]
                for k, v in sorted(self.source_refs.items())
            },
        }
        try:
            topology = MLNDLTopology.model_validate(data)
        except ValidationError as exc:
            origin = "補足" if self.sup.entries else "アダプター"
            self.report.add("fatal", "topology.invalid",
                            f"組み立てたトポロジーが mlndl のスキーマに合いません ({origin}の誤りの疑い): {exc}")
            return None
        self._check_supplement_refs(topology, data)
        return None if self.report.has_fatal else topology

    def _check_supplement_refs(self, topology: MLNDLTopology, data: dict[str, Any]) -> None:
        """補足が、生成したトポロジーにない id を指したら fatal。候補を案内に並べる (ADR-0031 D9)"""
        supplement_ids = self.sup.entry_ids()
        if not supplement_ids:
            return
        known = set(topology.index().ids(tuple(topology.index().paths())))
        for err in validate(topology):
            m = re.match(r"^(layer1|layer2|layer3|control_plane)\.(\w+)\[(\d+)\](.*)$", err.path)
            if not m:
                continue
            try:
                entry = data[m.group(1)][m.group(2)][int(m.group(3))]
            except (KeyError, IndexError):
                continue
            if entry.get("id") not in supplement_ids:
                continue
            for value in _strings(_at(entry, m.group(4))):
                if value in known:
                    continue
                candidates = sorted({k for k in known if k.startswith(value + "-")}
                                    | set(difflib.get_close_matches(value, sorted(known), n=5, cutoff=0.6)))
                hint = f"候補: {', '.join(candidates)}" if candidates else "候補はありません"
                self.report.add("fatal", "supplement.unknown-id",
                                f"補足の {m.group(1)}.{m.group(2)} の {entry['id']!r} が、生成したトポロジーにない id {value!r} を指しています。"
                                f"NetBox のデータが増えて id が変わった疑いがあります。{hint} (ADR-0031 D9)",
                                target=(f"{m.group(1)}.{m.group(2)}", entry["id"]))

    # ── 共通 ──────────────────────────────────────────────────

    def _allocate(self, base: str, source: tuple[str, int], entity: str, name: str) -> str:
        new_id, suffixed = self.alloc.allocate(base)
        if suffixed:
            self.report.add("transformed", "id.suffixed",
                            f"{name} から作った id {base!r} がほかの id と重なったので {new_id!r} にしました (ADR-0002 D6 の 3)",
                            source=source, target=(entity, new_id))
        return new_id

    def _ref(self, mlndl_id: str, model: str, pk: int) -> None:
        self.source_refs.setdefault(mlndl_id, set()).add((model, pk))


def _at(value: Any, rest: str) -> Any:
    for token in re.findall(r"\.(\w+)|\[(\d+)\]", rest):
        key, index = token
        try:
            value = value[key] if key else value[int(index)]
        except (KeyError, IndexError, TypeError):
            return None
    return value


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []
