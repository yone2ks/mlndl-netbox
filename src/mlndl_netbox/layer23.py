"""L2 / L3 と VM の写像 (実装 2。ADR-0032 D2-3・D2-4・D2-5・D3・D4・D6・D7・D8・D11)

_Transformer に混ぜて使う。L1 (機器・IF・LAG・リンク) を作ったあとに呼ぶ。
"""

from __future__ import annotations

import ipaddress
import re
from typing import TYPE_CHECKING, Any

from . import ids
from .ir import IPAddress, Interface

if TYPE_CHECKING:  # pragma: no cover
    from .transform import _Transformer

# IF の自分のアドレスではない IP の role (FHRP の VIP は FHRPGroup に付ける。ADR-0032 D7)
_VIP_ROLES = {"vip", "vrrp", "hsrp", "glbp", "carp"}
_RT = re.compile(r"^\d+\.\d+\.\d+\.\d+:\d+$|^\d+:\d+$")     # mlndl の validator と同じ書式
_TUNNEL_TYPES = {"gre": "gre", "ip-ip": "ipip", "wireguard": "wireguard", "ipsec-tunnel": "ipsec_vti"}
_FHRP_MODES = {"vrrp2": "vrrp", "vrrp3": "vrrp", "hsrp": "hsrp"}
_FHRP_RANGES = {"vrrp": ((1, 255), (1, 254)), "hsrp": ((0, 4095), (0, 255))}   # (group_id, priority)

DEV = "dcim.interface"
VMIF = "virtualization.vminterface"
IfKey = tuple[str, int]


class Layer23Mixin:
    """_Transformer に L2 / L3 と VM の写像を足す"""

    def _init_l23(self: _Transformer) -> None:
        ir = self.ir
        self.vlans = {v.id: v for v in ir.vlans}
        self.vlan_groups = {g.id: g for g in ir.vlan_groups}
        self.vrfs = {v.id: v for v in ir.vrfs}
        self.ips = {ip.id: ip for ip in ir.ip_addresses}
        self.ips_of: dict[IfKey, list[IPAddress]] = {}
        self.vips_of_group: dict[int, list[IPAddress]] = {}
        for ip in sorted(ir.ip_addresses, key=lambda x: x.id):
            if ip.assigned_object_type in (DEV, VMIF) and ip.assigned_object_id is not None:
                self.ips_of.setdefault((ip.assigned_object_type, ip.assigned_object_id), []).append(ip)
            elif ip.assigned_object_type == "ipam.fhrpgroup" and ip.assigned_object_id is not None:
                self.vips_of_group.setdefault(ip.assigned_object_id, []).append(ip)
        self.fhrp_groups = {g.id: g for g in ir.fhrp_groups}
        self.fhrp_of: dict[IfKey, list] = {}
        for a in sorted(ir.fhrp_group_assignments, key=lambda a: a.id):
            self.fhrp_of.setdefault((a.interface_type, a.interface_id), []).append(a)
        self.clusters = {c.id: c for c in ir.clusters}
        self.vm_interfaces = {i.id: i for i in ir.vm_interfaces}

        self.virtual_ifaces: dict[int, str] = {}       # type: virtual の Interface の PK → 名前 (改名後)
        self.vlan_ids: dict[int, str] = {}             # VLAN の PK → mlndl の id
        self.vlan_entries: dict[int, dict] = {}
        self.subif_entries: dict[int, dict] = {}       # Interface の PK → サブ IF
        self.l3_entries: dict[IfKey, dict] = {}
        self.l3_chosen: dict[IfKey, list[IPAddress]] = {}
        self.vrf_ids: dict[int, str] = {}
        self.vrf_entries: dict[int, dict] = {}
        self.l2vni_entries: list[dict] = []
        self.tunnel_entries: list[dict] = []
        self.vm_nodes: list[dict] = []
        self.vm_if_entries: dict[int, dict] = {}       # VMInterface の PK → L1 IF
        self.node_of_vm: dict[int, str] = {}
        self.svi_bindings = {b.target.pk: b.vlan for b in self.sup.netbox.svi_bindings}
        self.subif_vlan_ids = {b.target.pk: b.vlan_id for b in self.sup.netbox.subinterface_vlan_ids}

    # ── 全体 ──────────────────────────────────────────────────

    def _build_layer23(self: _Transformer) -> None:
        self._check_interface_targets()
        if self.report.has_fatal:
            return
        self._build_vlans()
        self._build_vlan_ports()
        self._build_subinterfaces()
        tunnel_ifs = self._tunnel_interfaces()
        self._build_l3_interfaces(tunnel_ifs)
        if self.report.has_fatal:
            return
        self._build_fhrp()
        self._build_anycast()
        self._build_l2vnis()
        self._build_tunnels()

    def _layer23_sections(self: _Transformer) -> dict[str, Any]:
        layer2 = {
            "vlans": [self.vlan_entries[pk] for pk in sorted(self.vlan_entries)],
            "vxlans": self.l2vni_entries,
            "subinterfaces": list(self.subif_entries.values()),
        }
        layer3 = {
            "vrfs": [self.vrf_entries[pk] for pk in sorted(self.vrf_entries)],
            "interfaces": list(self.l3_entries.values()),
            "tunnel_interfaces": self.tunnel_entries,
        }
        return {"layer2": layer2, "layer3": layer3}

    def _after_supplement_l23(self: _Transformer, data: dict[str, Any]) -> None:
        """補足を重ねたあと: VTEP のない L2VNI を外し、svi_bindings の VLAN を確かめる"""
        vxlans = data.get("layer2", {}).get("vxlans", [])
        kept = []
        for entry in vxlans:
            if entry.get("type") == "l2vni" and not entry.get("vteps"):
                self.report.add("dropped", "l2vpn.no-vteps",
                                f"L2VNI {entry['id']!r} の VTEP は NetBox にないので書けません。補足の layer2.vteps に VTEP を書き、"
                                f"layer2.vxlans に同じ id {entry['id']!r} のエントリを vteps 付きで書いて置き換えてください (ADR-0032 D2 #27)",
                                target=("layer2.vxlans", entry["id"]))
                self.source_refs.pop(entry["id"], None)
                continue
            kept.append(entry)
        if vxlans:
            data["layer2"]["vxlans"] = kept

        known = {e["id"] for e in data.get("layer2", {}).get("vlans", [])}
        for pk, vlan in sorted(self.svi_bindings.items()):
            if vlan not in known:
                candidates = sorted(k for k in known if k.startswith(vlan + "-") or k == vlan.rsplit("-", 1)[0])
                hint = f"候補: {', '.join(candidates)}" if candidates else f"書いた VLAN: {', '.join(sorted(known)) or 'なし'}"
                self.report.add("fatal", "supplement.unknown-id",
                                f"netbox.svi_bindings が、生成したトポロジーにない VLAN {vlan!r} を指しています。{hint} (ADR-0031 D9)",
                                source=(DEV, pk))

    # ── 補足の target の確かめ (ADR-0031 D7・D9) ──────────────

    def _check_interface_targets(self: _Transformer) -> None:
        for label, targets in (("svi_bindings", self.svi_bindings), ("subinterface_vlan_ids", self.subif_vlan_ids)):
            for pk in sorted(targets):
                iface = self.interfaces.get(pk)
                if iface is None:
                    self.report.add("fatal", "supplement.unknown-target",
                                    f"netbox.{label} の target (dcim.interface {pk}) が IR にありません", source=(DEV, pk))
                    continue
                if iface.device not in self.node_of_device:
                    self.report.add("dropped", "supplement.target-out-of-scope",
                                    f"netbox.{label} の Interface {iface.name!r} は範囲の外の機器にあるので、使いませんでした",
                                    source=(DEV, pk))
                    continue
                ok = iface.type == "virtual" and (iface.parent is None if label == "svi_bindings" else iface.parent is not None)
                if not ok:
                    want = "type: virtual で親の IF のない IF (SVI)" if label == "svi_bindings" else "type: virtual で親の IF のある IF (サブ IF)"
                    self.report.add("fatal", "supplement.target-kind",
                                    f"netbox.{label} の Interface {iface.name!r} は {want} ではありません (ADR-0032 D3)",
                                    source=(DEV, pk))

    # ── VLAN (ADR-0032 D2-3・D4) ──────────────────────────────

    def _port_interfaces(self: _Transformer) -> list[Interface]:
        """VLAN のポートになりうる Interface (書いた L1 IF と LAG)"""
        pks = sorted(set(self.l1_if) | set(self.lag_entries))
        return [self.interfaces[pk] for pk in pks if pk in self.interfaces]

    def _build_vlans(self: _Transformer) -> None:
        site_pks = {d.site for node in self.node_of_device.values() for d in node.devices if d.site}
        referenced: set[int] = set()
        for iface in self._port_interfaces():
            if iface.lag is None and iface.mode in ("access", "tagged"):
                if iface.untagged_vlan:
                    referenced.add(iface.untagged_vlan)
                if iface.mode == "tagged":
                    referenced.update(iface.tagged_vlans)
        chosen = []
        for vlan in sorted(self.ir.vlans, key=lambda v: v.id):
            group = self.vlan_groups.get(vlan.group) if vlan.group else None
            in_site = vlan.site in site_pks or (
                group is not None and group.scope_type == "dcim.site" and group.scope_id in site_pks)
            if vlan.id in referenced or in_site:
                chosen.append(vlan)

        by_vid: dict[int, list] = {}
        for vlan in chosen:
            by_vid.setdefault(vlan.vid, []).append(vlan)
        for vlan in chosen:
            base = f"vlan-{vlan.vid}"
            suffix = None
            if len(by_vid[vlan.vid]) > 1:
                suffix = self._vlan_suffix(vlan)
            source = ("ipam.vlan", vlan.id)
            vlan_id = self._allocate(ids.join(base, suffix) if suffix else base, source, "layer2.vlans",
                                     f"VLAN {vlan.vid} ({vlan.name})")
            if suffix:
                self.report.add("transformed", "vlan.id-suffixed",
                                f"範囲の中に vid {vlan.vid} の VLAN が {len(by_vid[vlan.vid])} つあるので、id を {vlan_id!r} にしました (ADR-0032 D4)",
                                source=source, target=("layer2.vlans", vlan_id))
            entry: dict[str, Any] = {"id": vlan_id, "vlan_id": vlan.vid}
            if vlan.name:
                entry["name"] = vlan.name
            if vlan.description:
                entry["description"] = vlan.description
            self.vlan_ids[vlan.id] = vlan_id
            self.vlan_entries[vlan.id] = entry
            self._ref(vlan_id, *source)

    def _vlan_suffix(self: _Transformer, vlan) -> str | None:
        group = self.vlan_groups.get(vlan.group) if vlan.group else None
        if group is not None:
            scope = ids.normalize(group.scope_slug) if group.scope_slug else None
            return ids.join(*(p for p in (scope, ids.normalize(group.slug)) if p))
        if vlan.site and vlan.site in self.sites:
            return ids.normalize(self.sites[vlan.site].slug)
        return None

    def _build_vlan_ports(self: _Transformer) -> None:
        for iface in self._port_interfaces():
            if iface.mode is None:
                continue
            source = (DEV, iface.id)
            if iface.lag is not None:
                self.report.add("dropped", "vlan.lag-member",
                                f"LAG のメンバー {iface.name!r} に VLAN が付いています。mlndl では LAG を VLAN のポートにします (ADR-0013・ADR-0032 D2 #25)",
                                source=source)
                continue
            if iface.mode in ("tagged-all", "q-in-q"):
                code = "vlan.tagged-all" if iface.mode == "tagged-all" else "vlan.q-in-q"
                why = "展開する VLAN が決まりません" if iface.mode == "tagged-all" else "Q-in-Q は先送りしました"
                self.report.add("dropped", code, f"IF {iface.name!r} の mode {iface.mode!r} は写しません。{why} (ADR-0032 D2 #24)",
                                source=source)
                continue
            target = ({"lag": self.lag_entries[iface.id]["id"]} if iface.id in self.lag_entries
                      else {"interface": self.l1_if[iface.id]})
            if iface.mode == "access":
                if iface.untagged_vlan:
                    self._add_port(iface.untagged_vlan, "access_ports", dict(target), source)
            elif iface.mode == "tagged":
                for vlan_pk in sorted(iface.tagged_vlans):
                    self._add_port(vlan_pk, "trunk_ports", dict(target), source)
                if iface.untagged_vlan:
                    self._add_port(iface.untagged_vlan, "trunk_ports", {**target, "native": True}, source)

    def _add_port(self: _Transformer, vlan_pk: int, kind: str, port: dict, source: tuple[str, int]) -> None:
        entry = self.vlan_entries.get(vlan_pk)
        if entry is None:
            self.report.add("dropped", "vlan.unknown",
                            f"VLAN (PK {vlan_pk}) が IR にないので、ポートを書きません", source=source)
            return
        entry.setdefault(kind, []).append(port)

    # ── サブ IF (ADR-0032 D3・D6) ─────────────────────────────

    def _build_subinterfaces(self: _Transformer) -> None:
        for pk in sorted(self.virtual_ifaces):
            iface = self.interfaces[pk]
            if iface.parent is None:
                continue
            source = (DEV, pk)
            name = self.virtual_ifaces[pk]
            if iface.parent in self.l1_if:
                attaches = {"interface": self.l1_if[iface.parent]}
            elif iface.parent in self.lag_entries:
                attaches = {"lag": self.lag_entries[iface.parent]["id"]}
            else:
                self.report.add("dropped", "subinterface.parent-not-written",
                                f"サブ IF {name!r} の親の IF を L1 IF にも LAG にも写していないので、サブ IF を書きません",
                                source=source)
                continue
            if iface.mode == "q-in-q":
                self.report.add("dropped", "subinterface.q-in-q",
                                f"サブ IF {name!r} は mode: q-in-q です。Q-in-Q は先送りしました (ADR-0032 D6)", source=source)
                continue
            if pk in self.subif_vlan_ids:
                vlan_id = self.subif_vlan_ids[pk]
                code, how = "subinterface.vlan-id-from-supplement", "補足の netbox.subinterface_vlan_ids"
            elif iface.mode in ("access", "tagged", "tagged-all") and iface.untagged_vlan in self.vlans:
                vlan_id = self.vlans[iface.untagged_vlan].vid
                code, how = "subinterface.vlan-id-from-untagged", "untagged_vlan"
            else:
                self.report.add("dropped", "subinterface.no-vlan-id",
                                f"サブ IF {name!r} のタグの番号が決まりません。名前からは読みません。"
                                f"NetBox で mode: access と untagged_vlan を付けるか、補足の netbox.subinterface_vlan_ids で与えてください (ADR-0032 D6)",
                                source=source)
                continue
            node = self.node_of_device[iface.device].id
            subif_id = self._allocate(ids.join("subif", node, name), source, "layer2.subinterfaces", f"サブ IF {name!r}")
            entry: dict[str, Any] = {"id": subif_id, "attaches_to": attaches, "vlan_id": vlan_id, "name": name}
            if iface.description:
                entry["description"] = iface.description
            self.subif_entries[pk] = entry
            self._ref(subif_id, *source)
            self.report.add("transformed", code,
                            f"サブ IF {name!r} のタグの番号 {vlan_id} を {how} から取りました (ADR-0032 D6)",
                            source=source, target=("layer2.subinterfaces", subif_id))

    # ── L3 IF と VRF (ADR-0032 D2-4・D3) ──────────────────────

    def _tunnel_interfaces(self: _Transformer) -> set[int]:
        """トンネルの端になる type: virtual の Interface の PK"""
        return {t.termination_id for t in self.ir.tunnel_terminations
                if t.termination_type == DEV and t.termination_id in self.virtual_ifaces}

    def _l3_candidates(self: _Transformer, tunnel_ifs: set[int]) -> list[tuple[IfKey, dict[str, Any]]]:
        """(IF のキー, L3 IF の土台) を PK の順に。土台は id 以外のフィールドと id の元"""
        out: list[tuple[IfKey, dict[str, Any]]] = []
        for pk in sorted(set(self.l1_if) | set(self.lag_entries) | set(self.virtual_ifaces)):
            iface = self.interfaces.get(pk)
            if iface is None or pk in tunnel_ifs:
                continue
            node = self.node_of_device[iface.device].id
            if pk in self.lag_entries:
                lag = self.lag_entries[pk]
                base = {"node": node, "name": lag["name"], "attaches_to": {"lag": lag["id"]},
                        "_id": ids.join(node, lag["name"])}
            elif pk in self.l1_if:
                l1 = self.if_entries[pk]
                base = {"node": node, "name": l1["name"], "attaches_to": {"interface": l1["id"]},
                        "_id": ids.join(l1["id"], "l3"), "_lag_member": iface.lag is not None}
            elif iface.parent is not None:
                if pk not in self.subif_entries:
                    continue
                name = self.virtual_ifaces[pk]
                base = {"node": node, "name": name, "attaches_to": {"subinterface": self.subif_entries[pk]["id"]},
                        "_id": ids.join(node, name)}
            else:
                name = self.virtual_ifaces[pk]
                base = {"node": node, "name": name, "_id": ids.join(node, name), "_virtual": True}
                if pk in self.svi_bindings:
                    base["attaches_to"] = {"vlan": self.svi_bindings[pk]}
                    base["_svi"] = True
            base["_iface_vrf"] = iface.vrf
            base["_description"] = iface.description
            out.append(((DEV, pk), base))
        for pk in sorted(self.vm_if_entries):
            vmif = self.vm_interfaces[pk]
            l1 = self.vm_if_entries[pk]
            out.append(((VMIF, pk), {"node": l1["node"], "name": l1["name"], "attaches_to": {"interface": l1["id"]},
                                     "_id": ids.join(l1["id"], "l3"), "_iface_vrf": vmif.vrf,
                                     "_description": vmif.description}))
        return out

    def _build_l3_interfaces(self: _Transformer, tunnel_ifs: set[int]) -> None:
        for key, base in self._l3_candidates(tunnel_ifs):
            model, pk = key
            ips = self.ips_of.get(key, [])
            has_fhrp = bool(self.fhrp_of.get(key))
            source = (model, pk)
            if base.get("_lag_member"):
                if ips:
                    self.report.add("dropped", "ip.lag-member",
                                    f"LAG のメンバー {base['name']!r} に IP が付いています。mlndl では LAG に IP を付けます (ADR-0032 D2 #25)",
                                    source=source)
                continue
            if not ips and not has_fhrp and not base.get("_svi"):
                if base.get("_virtual"):
                    self.report.add("out_of_scope", "interface.virtual-no-ip",
                                    f"IF {base['name']!r} (type: virtual) は IP も FHRP も SVI の結び付きもないので、書きません",
                                    source=source)
                continue
            chosen = self._choose_ips(ips, base["name"], source)
            vrf_pk = self._l3_vrf(base, chosen, source)
            if vrf_pk is False:
                continue
            l3_id = self._allocate(base["_id"], source, "layer3.interfaces", f"L3 IF {base['name']!r}")
            entry: dict[str, Any] = {"id": l3_id, "node": base["node"], "name": base["name"]}
            for ip in chosen:
                entry["ipv6" if ":" in ip.address else "ip"] = ip.address
                self._ref(l3_id, "ipam.ipaddress", ip.id)
            if vrf_pk is not None:
                entry["vrf"] = self._vrf_id(vrf_pk)
            if "attaches_to" in base:
                entry["attaches_to"] = base["attaches_to"]
            if base["_description"]:
                entry["description"] = base["_description"]
            if base.get("_svi"):
                self.report.add("transformed", "svi.bound-by-supplement",
                                f"IF {base['name']!r} を、補足の netbox.svi_bindings で VLAN {base['attaches_to']['vlan']!r} の SVI にしました (ADR-0031 D7)",
                                source=source, target=("layer3.interfaces", l3_id))
            self.l3_entries[key] = entry
            self.l3_chosen[key] = chosen
            self._ref(l3_id, *source)

    def _choose_ips(self: _Transformer, ips: list[IPAddress], name: str, source: tuple[str, int]) -> list[IPAddress]:
        """IPv4 と IPv6 を 1 つずつ。secondary でない最小の PK を選び、残りは捨てて報告する"""
        chosen: list[IPAddress] = []
        for family in (4, 6):
            pool = []
            for ip in ips:
                if (":" in ip.address) != (family == 6):
                    continue
                if ip.role in _VIP_ROLES:
                    self.report.add("dropped", "ip.vip-on-interface",
                                    f"IF {name!r} の {ip.address} は role {ip.role!r} です。FHRP の VIP は FHRP グループに付けてください (ADR-0032 D7)",
                                    source=("ipam.ipaddress", ip.id))
                    continue
                pool.append(ip)
            if not pool:
                continue
            pool.sort(key=lambda ip: (ip.role == "secondary", ip.id))
            chosen.append(pool[0])
            for ip in pool[1:]:
                hint = ("。role: anycast なので、VTEP の共有アドレスなら補足の layer2.vteps の address に書いてください"
                        if ip.role == "anycast" else "")
                self.report.add("dropped", "ip.secondary",
                                f"IF {name!r} の 2 つ目以降の IPv{family} {ip.address} は書きません。mlndl の ip は 1 つです"
                                f"{hint} (ADR-0011 D5・ADR-0032 D2 #29)",
                                source=("ipam.ipaddress", ip.id))
        return chosen

    def _l3_vrf(self: _Transformer, base: dict, chosen: list[IPAddress], source: tuple[str, int]) -> int | None | bool:
        """L3 IF の VRF の PK (None は global)。Interface と IP の VRF が食い違えば fatal で False"""
        values: set[int | None] = {ip.vrf for ip in chosen}
        if base["_iface_vrf"] is not None:
            values.add(base["_iface_vrf"])
        if len(values) > 1:
            names = sorted(self.vrfs[v].name if v in self.vrfs else ("global" if v is None else str(v)) for v in values)
            self.report.add("fatal", "ip.vrf-mismatch",
                            f"IF {base['name']!r} とその IP の VRF が食い違います ({', '.join(names)})。mlndl の L3 IF の VRF は 1 つです (ADR-0031 D11 L8)",
                            source=source)
            return False
        return next(iter(values)) if values else None

    def _vrf_id(self: _Transformer, pk: int) -> str:
        if pk in self.vrf_ids:
            return self.vrf_ids[pk]
        vrf = self.vrfs.get(pk)
        source = ("ipam.vrf", pk)
        name = vrf.name if vrf else f"vrf-{pk}"
        vrf_id = self._allocate(ids.join("vrf", ids.normalize(name)), source, "layer3.vrfs", f"VRF {name!r}")
        entry: dict[str, Any] = {"id": vrf_id}
        if vrf:
            if vrf.rd:
                if _RT.match(vrf.rd):
                    entry["rd"] = vrf.rd
                else:
                    self.report.add("dropped", "vrf.rd-format",
                                    f"VRF {name!r} の RD {vrf.rd!r} は ASN:NN でも IP:NN でもないので書きません", source=source)
            rts: dict[str, list[str]] = {}
            for key, values in (("import", vrf.import_targets), ("export", vrf.export_targets)):
                for rt in values:
                    if _RT.match(rt):
                        rts.setdefault(key, []).append(rt)
                    else:
                        self.report.add("dropped", "vrf.rt-format",
                                        f"VRF {name!r} の RT {rt!r} は ASN:NN でも IP:NN でもないので書きません", source=source)
            if rts:
                entry["route_targets"] = rts
            if vrf.description:
                entry["description"] = vrf.description
        self.vrf_ids[pk] = vrf_id
        self.vrf_entries[pk] = entry
        self._ref(vrf_id, *source)
        return vrf_id

    # ── FHRP と anycast gateway (ADR-0032 D7) ─────────────────

    def _build_fhrp(self: _Transformer) -> None:
        for key in sorted(self.l3_entries):
            entry = self.l3_entries[key]
            for a in self.fhrp_of.get(key, []):
                group = self.fhrp_groups.get(a.group)
                if group is None:
                    continue
                source = ("ipam.fhrpgroup", group.id)
                mode = _FHRP_MODES.get(group.protocol)
                if mode is None:
                    self.report.add("dropped", "fhrp.protocol",
                                    f"FHRP グループ {group.name or group.group_id!r} の protocol {group.protocol!r} は mlndl にありません (ADR-0032 D7)",
                                    source=source)
                    continue
                (gmin, gmax), (pmin, pmax) = _FHRP_RANGES[mode]
                if not gmin <= group.group_id <= gmax:
                    self.report.add("dropped", "fhrp.group-id",
                                    f"FHRP グループの group_id {group.group_id} は {mode} の範囲 ({gmin}〜{gmax}) の外です", source=source)
                    continue
                vips = sorted(self.vips_of_group.get(group.id, []), key=lambda ip: (":" in ip.address, ip.id))
                if not vips:
                    self.report.add("dropped", "fhrp.no-vip",
                                    f"FHRP グループ {group.name or group.group_id!r} に VIP (グループに付いた IP) がありません", source=source)
                    continue
                priority = a.priority
                if priority is not None and not pmin <= priority <= pmax:
                    self.report.add("dropped", "fhrp.priority",
                                    f"FHRP の priority {priority} は {mode} の範囲 ({pmin}〜{pmax}) の外なので書きません (ADR-0032 D7)",
                                    source=("ipam.fhrpgroupassignment", a.id))
                    priority = None
                written = 0
                for ip in vips:
                    addr = ipaddress.ip_interface(ip.address).ip
                    if addr.version == 6 and not addr.is_link_local:
                        self.report.add("dropped", "fhrp.vip-not-link-local",
                                        f"IPv6 の VIP {addr} はリンクローカルではないので書きません (RFC 5798・ADR-0032 D7)",
                                        source=("ipam.ipaddress", ip.id))
                        continue
                    item: dict[str, Any] = {"mode": mode, "group_id": group.group_id, "vip": str(addr)}
                    if priority is not None:
                        item["priority"] = priority
                    entry.setdefault("gateway_redundancy", []).append(item)
                    written += 1
                if written:
                    self._ref(entry["id"], *source)
                if group.protocol in ("vrrp2", "vrrp3"):
                    self.report.add("transformed", "fhrp.vrrp-version",
                                    f"FHRP の {group.protocol} を vrrp に写しました。VRRP の版は書きません (ADR-0032 D7)",
                                    source=source, target=("layer3.interfaces", entry["id"]))
                if written > 1:
                    self.report.add("transformed", "fhrp.vip-split",
                                    "IPv4 と IPv6 の VIP を、別の gateway_redundancy のエントリに分けました (ADR-0032 D7)",
                                    source=source, target=("layer3.interfaces", entry["id"]))

    def _build_anycast(self: _Transformer) -> None:
        groups: dict[tuple[str, str | None], list[tuple[IfKey, IPAddress]]] = {}
        for key in sorted(self.l3_entries):
            entry = self.l3_entries[key]
            for ip in self.l3_chosen[key]:
                addr = str(ipaddress.ip_interface(ip.address).ip)
                groups.setdefault((addr, entry.get("vrf")), []).append((key, ip))
        for (addr, _vrf), members in sorted(groups.items(), key=lambda g: (g[0][0], g[0][1] or "")):
            if not any(ip.role == "anycast" for _, ip in members):
                continue
            source = ("ipam.ipaddress", members[0][1].id)
            entries = [self.l3_entries[k] for k, _ in members]
            if len(members) < 2:
                why, code = "同じアドレスの IP が 1 つしかありません", "anycast.single"
            elif any(ip.role != "anycast" for _, ip in members):
                why, code = "同じアドレスに role: anycast でない IP が混じっています", "anycast.mixed-roles"
            elif any("attaches_to" not in e for e in entries):
                self.report.add("dropped", "anycast.vtep-candidate",
                                f"anycast の {addr} はループバックなど attaches_to のない IF にあるので、anycast gateway にしません。"
                                f"VTEP の共有アドレスなら、補足の layer2.vteps に sources と address を書いてください (ADR-0032 D7)",
                                source=source)
                continue
            elif len({e["node"] for e in entries}) < len(entries):
                why, code = "同じ機器の 2 つの IF に同じアドレスがあります", "anycast.same-node"
            elif len({ipaddress.ip_interface(ip.address).network.prefixlen for _, ip in members}) > 1:
                self.report.add("fatal", "anycast.prefix-mismatch",
                                f"anycast の {addr} のプレフィックス長が IF ごとに違います。NetBox の IP を揃えてください (ADR-0032 D7 の条件 5)",
                                source=source)
                continue
            else:
                for e in entries:
                    gr = e.setdefault("gateway_redundancy", [])
                    if not any(g.get("mode") == "anycast_gateway" for g in gr):
                        gr.append({"mode": "anycast_gateway"})
                    self.report.add("transformed", "anycast.gateway",
                                    f"role: anycast の {addr} を anycast gateway に写しました (ADR-0032 D7)",
                                    source=source, target=("layer3.interfaces", e["id"]))
                continue
            self.report.add("dropped", code, f"anycast の {addr} を anycast gateway にしません。{why} (ADR-0032 D7)", source=source)

    # ── L2VPN (ADR-0032 D8) ───────────────────────────────────

    def _build_l2vnis(self: _Transformer) -> None:
        vlans_of: dict[int, list[str]] = {}
        for t in sorted(self.ir.l2vpn_terminations, key=lambda t: t.id):
            if t.assigned_object_type == "ipam.vlan" and t.assigned_object_id in self.vlan_ids:
                vlans_of.setdefault(t.l2vpn, []).append(self.vlan_ids[t.assigned_object_id])
        by_identifier: dict[int, list[int]] = {}
        for l2vpn in sorted(self.ir.l2vpns, key=lambda x: x.id):
            if l2vpn.id not in vlans_of:
                continue
            source = ("vpn.l2vpn", l2vpn.id)
            if l2vpn.type not in ("vxlan", "vxlan-evpn"):
                self.report.add("dropped", "l2vpn.type",
                                f"L2VPN {l2vpn.name!r} の type {l2vpn.type!r} は mlndl にありません (ADR-0032 D8)", source=source)
                continue
            if l2vpn.identifier is None or not 1 <= l2vpn.identifier <= 16777215:
                self.report.add("dropped", "l2vpn.no-identifier",
                                f"L2VPN {l2vpn.name!r} の identifier ({l2vpn.identifier}) を VNI にできません (ADR-0032 D8)", source=source)
                continue
            by_identifier.setdefault(l2vpn.identifier, []).append(l2vpn.id)
        for vni, pks in sorted(by_identifier.items()):
            if len(pks) > 1:
                self.report.add("fatal", "l2vpn.duplicate-identifier",
                                f"範囲の中に identifier {vni} の L2VPN が {len(pks)} つあります (PK {pks})。NetBox は identifier を一意にしません (ADR-0032 D8)",
                                source=("vpn.l2vpn", pks[0]))
                continue
            pk = pks[0]
            vni_id = self._allocate(f"vni-{vni}", ("vpn.l2vpn", pk), "layer2.vxlans", f"L2VPN {vni}")
            self.l2vni_entries.append({"id": vni_id, "type": "l2vni", "vni": vni, "vlans": sorted(set(vlans_of[pk]))})
            self._ref(vni_id, "vpn.l2vpn", pk)
        for t in sorted(self.ir.l2vpn_terminations, key=lambda t: t.id):
            if t.assigned_object_type in (DEV, VMIF) and (
                    (t.assigned_object_type == DEV and t.assigned_object_id in self.l1_if)
                    or t.assigned_object_id in self.vm_if_entries):
                self.report.add("dropped", "l2vpn.interface-termination",
                                "L2VPN を Interface で終端する形は写しません。VXLAN の L2VNI は VLAN の終端から作ります (ADR-0032 D8)",
                                source=("vpn.l2vpntermination", t.id))

    # ── トンネル (ADR-0032 D8) ────────────────────────────────

    def _build_tunnels(self: _Transformer) -> None:
        terms_of: dict[int, list] = {}
        for t in sorted(self.ir.tunnel_terminations, key=lambda t: t.id):
            terms_of.setdefault(t.tunnel, []).append(t)
        for tunnel in sorted(self.ir.tunnels, key=lambda t: t.id):
            terms = terms_of.get(tunnel.id, [])
            local = [t for t in terms if t.termination_type == DEV and t.termination_id in self.virtual_ifaces]
            if not local:
                continue
            source = ("vpn.tunnel", tunnel.id)
            kind = _TUNNEL_TYPES.get(tunnel.encapsulation)
            if kind is None:
                self.report.add("dropped", "tunnel.encapsulation",
                                f"トンネル {tunnel.name!r} の encapsulation {tunnel.encapsulation!r} は mlndl にありません (ADR-0032 D8)",
                                source=source)
                continue
            if any(t.role in ("hub", "spoke") for t in terms):
                self.report.add("dropped", "tunnel.hub-spoke",
                                f"トンネル {tunnel.name!r} は hub / spoke です。mlndl のトンネル IF は 1 対 1 です (ADR-0032 D8)",
                                source=source)
                continue
            if len(terms) != 2:
                self.report.add("dropped", "tunnel.not-point-to-point",
                                f"トンネル {tunnel.name!r} の終端が {len(terms)} つです。2 つのときだけ写します", source=source)
                continue
            if kind == "ipip":
                self.report.add("transformed", "tunnel.ipip",
                                f"トンネル {tunnel.name!r} の encapsulation ip-ip を ipip に写しました (ADR-0032 D8)", source=source)
            for term in local:
                peer = next(t for t in terms if t.id != term.id)
                self._tunnel_entry(tunnel, kind, term, peer)

    def _tunnel_entry(self: _Transformer, tunnel, kind: str, term, peer) -> None:
        iface = self.interfaces[term.termination_id]
        name = self.virtual_ifaces[iface.id]
        node = self.node_of_device[iface.device].id
        source = ("vpn.tunnel", tunnel.id)
        ips = self.ips_of.get((DEV, iface.id), [])
        if kind == "ipsec_vti" and not ips:
            self.report.add("dropped", "tunnel.ipsec-policy",
                            f"IPsec のトンネル {tunnel.name!r} の端 {name!r} に IP がありません。policy-based の IPsec の疑いがあるので写しません (ADR-0032 D8)",
                            source=source)
            return
        src = self._outside_l3(term, iface.device)
        if src is None:
            self.report.add("dropped", "tunnel.no-source",
                            f"トンネル {tunnel.name!r} の端 {name!r} の outside_ip が、同じ機器のほかの IF の L3 IF にありません。source が決まりません (ADR-0032 D8)",
                            source=source)
            return
        entry: dict[str, Any] = {"node": node, "type": kind, "source": src["id"]}
        peer_src = None
        if peer.termination_type == DEV and peer.termination_id in self.virtual_ifaces:
            peer_src = self._outside_l3(peer, self.interfaces[peer.termination_id].device)
        if peer_src is not None:
            entry["destination_interface"] = peer_src["id"]
        elif peer.outside_ip in self.ips:
            entry["destination_ip"] = str(ipaddress.ip_interface(self.ips[peer.outside_ip].address).ip)
        else:
            self.report.add("dropped", "tunnel.no-destination",
                            f"トンネル {tunnel.name!r} の相手の端の outside_ip がないので、destination が決まりません (ADR-0032 D8)",
                            source=source)
            return
        chosen = self._choose_ips(ips, name, (DEV, iface.id))
        vrf_pk = self._l3_vrf({"name": name, "_iface_vrf": iface.vrf}, chosen, (DEV, iface.id))
        if vrf_pk is False:
            return
        tunnel_id = self._allocate(ids.join("tunnel", node, name), source, "layer3.tunnel_interfaces", f"トンネル IF {name!r}")
        entry = {"id": tunnel_id, **entry}
        for ip in chosen:
            entry["ipv6" if ":" in ip.address else "ip"] = ip.address
            self._ref(tunnel_id, "ipam.ipaddress", ip.id)
        if vrf_pk is not None:
            entry["vrf"] = self._vrf_id(vrf_pk)
        outside = self.ips.get(term.outside_ip)
        if outside and outside.vrf is not None:
            entry["transport_vrf"] = self._vrf_id(outside.vrf)
        if iface.mtu and 68 <= iface.mtu <= 65535:
            entry["mtu"] = iface.mtu
        entry["description"] = tunnel.description or tunnel.name
        self.tunnel_entries.append(entry)
        self._ref(tunnel_id, *source)
        self._ref(tunnel_id, DEV, iface.id)

    def _outside_l3(self: _Transformer, term, device: int) -> dict | None:
        """outside_ip が付いた、同じ機器のほかの IF の L3 IF"""
        ip = self.ips.get(term.outside_ip) if term.outside_ip else None
        if ip is None or ip.assigned_object_type != DEV:
            return None
        owner = self.interfaces.get(ip.assigned_object_id)
        if owner is None or owner.device != device or owner.id == term.termination_id:
            return None
        return self.l3_entries.get((DEV, owner.id))

    # ── 仮想マシン (ADR-0032 D11) ─────────────────────────────

    def _build_vms(self: _Transformer) -> None:
        scope = self.config.scope
        for vm in sorted(self.ir.virtual_machines, key=lambda v: v.id):
            source = ("virtualization.virtualmachine", vm.id)
            if self._skipped(vm.tags, vm.custom_fields):
                self.report.add("out_of_scope", "scope.skipped", f"VM {vm.name!r} に写さない印が付いています", source=source)
                continue
            if not scope.empty and not self._vm_matches(vm):
                self.report.add("out_of_scope", "scope.excluded", f"VM {vm.name!r} は範囲の選び方に当たりません", source=source)
                continue
            if vm.device is None and vm.cluster is None:
                self.report.add("dropped", "vm.no-host",
                                f"VM {vm.name!r} には device も cluster もないので、書きません (ADR-0032 D11)", source=source)
                continue
            base = ids.normalize(vm.name)
            if not ids.ID_PATTERN.match(base):
                self.report.add("fatal", "id.invalid",
                                f"VM の名前 {vm.name!r} から id を作れません (正規化すると {base!r}) (ADR-0002 D6 の 5)", source=source)
                continue
            vm_id = self._allocate(base, source, "layer1.nodes", f"VM の名前 {vm.name!r}")
            entry: dict[str, Any] = {"id": vm_id, "name": vm.name, "implementation": "vm"}
            host = self.node_of_device.get(vm.device) if vm.device else None
            if host is not None:
                entry["attaches_to"] = host.id
            elif vm.device is not None:
                self.report.add("dropped", "vm.host-out-of-scope",
                                f"VM {vm.name!r} が載る機器は範囲の外なので、attaches_to を書きません", source=source)
            else:
                self.report.add("transformed", "vm.no-device",
                                f"VM {vm.name!r} に device がないので、載るホストを書きません。cluster は labels に書きます (ADR-0032 D11)",
                                source=source, target=("layer1.nodes", vm_id))
            role = self.roles.get(vm.role) if vm.role else None
            if role:
                entry["role"] = role.slug
            if vm.platform and vm.platform in self.platforms:
                entry["device_type"] = self.platforms[vm.platform].slug
            labels: dict[str, str] = {}
            site = self.sites.get(vm.site) if vm.site else None
            if site:
                slug = ids.normalize(site.slug)
                labels["site"] = slug
                self.sites_used[slug] = site.name
            tenant = self.tenants.get(vm.tenant) if vm.tenant else None
            if tenant:
                labels["tenant"] = ids.normalize(tenant.slug)
            cluster = self.clusters.get(vm.cluster) if vm.cluster else None
            if cluster:
                labels["cluster"] = ids.normalize(cluster.name)
            if labels:
                entry["labels"] = labels
            self.vm_nodes.append(entry)
            self.node_of_vm[vm.id] = vm_id
            self._ref(vm_id, *source)
        self._build_vm_interfaces()

    def _vm_matches(self: _Transformer, vm) -> bool:
        scope = self.config.scope
        site = self.sites.get(vm.site) if vm.site else None
        tenant = self.tenants.get(vm.tenant) if vm.tenant else None
        return bool(
            (vm.device is not None and vm.device in self.node_of_device)
            or (site and site.slug in scope.sites)
            or (tenant and tenant.slug in scope.tenants)
            or set(vm.tags) & set(scope.tags)
            or vm.name in scope.devices
        )

    def _build_vm_interfaces(self: _Transformer) -> None:
        for vmif in sorted(self.ir.vm_interfaces, key=lambda i: i.id):
            node = self.node_of_vm.get(vmif.virtual_machine)
            if node is None:
                continue
            source = (VMIF, vmif.id)
            if self._skipped(vmif.tags, vmif.custom_fields):
                self.report.add("out_of_scope", "scope.skipped", f"VM の IF {vmif.name!r} に写さない印が付いています", source=source)
                continue
            if_id = self._allocate(ids.join(node, vmif.name), source, "layer1.interfaces", f"VM の IF {vmif.name!r}")
            entry: dict[str, Any] = {"id": if_id, "node": node, "name": vmif.name}
            if vmif.description:
                entry["description"] = vmif.description
            self.vm_if_entries[vmif.id] = entry
            self._ref(if_id, *source)
            if vmif.mode or vmif.untagged_vlan or vmif.tagged_vlans:
                self.report.add("out_of_scope", "vm.interface-vlan",
                                f"VM の IF {vmif.name!r} の VLAN は写しません。VLAN のポートにする vSwitch のポートが NetBox にありません (ADR-0032 D11)",
                                source=source)
