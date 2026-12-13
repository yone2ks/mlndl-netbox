"""NetBox の REST API から IR を取り出す (ADR-0031 D2・D4・D10)

- 変換の本体と分けた層。ここだけが NetBox に触る
- REST を標準ライブラリ (urllib) で読む。ページングは `next` をたどる
- ケーブルの経路は Interface の trace (`/api/dcim/interfaces/<id>/trace/`) を読んで畳み、IR の cable_paths に書く
- トークンは引数で受け取る (CLI は環境変数から渡す。シェルの履歴に残さない)

L1 の取り出しは公開のデモ (NetBox 4.7.7) で確かめた。L2 / L3 と VM の取り出し (実装 2) は、
NetBox の REST の文書と偽の応答の試験だけで書いている。
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from typing import Any, Callable

from .config import Scope
from .ir import IR_SCHEMA

Fetch = Callable[[str], Any]          # URL → JSON

# REST の URL のパス → IR の model の名前
_MODEL_OF_PATH = {
    "dcim/interfaces": "dcim.interface",
    "dcim/front-ports": "dcim.frontport",
    "dcim/rear-ports": "dcim.rearport",
    "circuits/circuit-terminations": "circuits.circuittermination",
    "circuits/provider-networks": "circuits.providernetwork",
    "dcim/console-ports": "dcim.consoleport",
    "dcim/power-ports": "dcim.powerport",
}


class NetBoxClient:
    """NetBox の REST を読む最小のクライアント"""

    def __init__(self, url: str, token: str, timeout: float = 30.0) -> None:
        self.base = url.rstrip("/")
        if not self.base.endswith("/api"):
            self.base += "/api"
        scheme = "Bearer" if token.startswith("nbt_") else "Token"   # 4.5 からの v2 トークンは Bearer
        self.headers = {"Authorization": f"{scheme} {token}", "Accept": "application/json"}
        self.timeout = timeout

    def fetch(self, url: str) -> Any:
        if not url.startswith("http"):
            url = f"{self.base}/{url.lstrip('/')}"
        req = urllib.request.Request(url, headers=self.headers)
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 (URL は利用者が渡す)
            return json.load(resp)


def list_all(fetch: Fetch, path: str, params: dict[str, Any] | None = None) -> list[dict]:
    query = dict(params or {})
    query.setdefault("limit", 1000)
    url: str | None = f"{path}?{urllib.parse.urlencode(query, doseq=True)}"
    results: list[dict] = []
    while url:
        page = fetch(url)
        results.extend(page["results"])
        url = page.get("next")
    return results


def extract(fetch: Fetch, scope: Scope) -> dict[str, Any]:
    """NetBox から IR (dict) を作る。範囲の機器と、それに要るものだけを取り出す"""
    status = fetch("status/")
    devices = _devices(fetch, scope)
    # 範囲に入った VC のメンバーは、範囲の外でも master の値を引くために取り出す
    vc_ids = sorted({d["virtual_chassis"]["id"] for d in devices.values() if d.get("virtual_chassis")})
    if vc_ids:
        for d in list_all(fetch, "dcim/devices/", {"virtual_chassis_id": vc_ids}):
            devices.setdefault(d["id"], d)
    device_ids = sorted(devices)

    interfaces = []
    for chunk in _chunks(device_ids, 100):
        interfaces.extend(list_all(fetch, "dcim/interfaces/", {"device_id": chunk}))

    terminations = list_all(fetch, "circuits/circuit-terminations/")
    circuit_ids = sorted({t["circuit"]["id"] for t in terminations})
    circuits = [c for c in list_all(fetch, "circuits/circuits/") if c["id"] in circuit_ids]

    paths = []
    for iface in sorted(interfaces, key=lambda i: i["id"]):
        if iface.get("cable"):
            paths.append(_trace(fetch, iface))

    site_ids = sorted({_id(d.get("site")) for d in devices.values() if d.get("site")})
    l23 = _layer23(fetch, scope, devices, interfaces, site_ids)

    return {
        "schema": IR_SCHEMA,
        "netbox_version": str(status.get("netbox-version", "")),
        "sites": [_named(s) for s in list_all(fetch, "dcim/sites/")],
        "regions": [_named(s) for s in list_all(fetch, "dcim/regions/")],
        "site_groups": [_named(s) for s in list_all(fetch, "dcim/site-groups/")],
        "locations": [_named(s) for s in list_all(fetch, "dcim/locations/")],
        "tenants": [_named(s) for s in list_all(fetch, "tenancy/tenants/")],
        "device_roles": [_named(s) for s in list_all(fetch, "dcim/device-roles/")],
        "platforms": [_named(s) for s in list_all(fetch, "dcim/platforms/")],
        "device_types": [{"id": s["id"], "name": s["model"], "slug": s["slug"]}
                         for s in list_all(fetch, "dcim/device-types/")],
        "virtual_chassis": [
            {"id": v["id"], "name": v["name"], "master": _id(v.get("master"))}
            for v in list_all(fetch, "dcim/virtual-chassis/") if v["id"] in vc_ids
        ],
        "devices": [_device(devices[k]) for k in device_ids],
        "interfaces": [_interface(i) for i in sorted(interfaces, key=lambda i: i["id"])],
        "cable_paths": paths,
        "circuits": [
            {"id": c["id"], "cid": c["cid"], "provider": (c.get("provider") or {}).get("name", ""),
             "commit_rate": c.get("commit_rate")}
            for c in circuits
        ],
        "circuit_terminations": [_termination(t) for t in terminations],
        "provider_networks": [{"id": p["id"], "name": p["name"]}
                              for p in list_all(fetch, "circuits/provider-networks/")],
        **l23,
    }


def _layer23(fetch: Fetch, scope: Scope, devices: dict[int, dict], interfaces: list[dict],
             site_ids: list[int]) -> dict[str, Any]:
    """L2 / L3 と VM (実装 2)。範囲の機器と VM の IF から引けるものだけを取り出す"""
    vms = _virtual_machines(fetch, scope, sorted(devices), site_ids)
    vm_ids = sorted(vms)
    vm_interfaces: list[dict] = []
    for chunk in _chunks(vm_ids, 100):
        vm_interfaces.extend(list_all(fetch, "virtualization/interfaces/", {"virtual_machine_id": chunk}))
    if_ids = sorted(i["id"] for i in interfaces)
    vmif_ids = sorted(i["id"] for i in vm_interfaces)

    ips: dict[int, dict] = {}
    for chunk in _chunks(if_ids, 100):
        for ip in list_all(fetch, "ipam/ip-addresses/", {"interface_id": chunk}):
            ips[ip["id"]] = ip
    for chunk in _chunks(vmif_ids, 100):
        for ip in list_all(fetch, "ipam/ip-addresses/", {"vminterface_id": chunk}):
            ips[ip["id"]] = ip

    assignments: list[dict] = []
    for itype, ids_ in (("dcim.interface", if_ids), ("virtualization.vminterface", vmif_ids)):
        for chunk in _chunks(ids_, 100):
            assignments.extend(list_all(fetch, "ipam/fhrp-group-assignments/",
                                        {"interface_type": itype, "interface_id": chunk}))
    group_ids = sorted({_id(a["group"]) for a in assignments})
    groups = [g for chunk in _chunks(group_ids, 100) for g in list_all(fetch, "ipam/fhrp-groups/", {"id": chunk})]
    for chunk in _chunks(group_ids, 100):
        for ip in list_all(fetch, "ipam/ip-addresses/", {"fhrpgroup_id": chunk}):
            ips[ip["id"]] = ip

    tunnel_terms = [t for t in list_all(fetch, "vpn/tunnel-terminations/")
                    if (t.get("termination_type"), t.get("termination_id")) in
                    {("dcim.interface", i) for i in if_ids} | {("virtualization.vminterface", i) for i in vmif_ids}]
    tunnel_ids = sorted({_id(t["tunnel"]) for t in tunnel_terms})
    tunnels = [t for chunk in _chunks(tunnel_ids, 100) for t in list_all(fetch, "vpn/tunnels/", {"id": chunk})]
    # 範囲の外の相手の終端も取る (相手の outside_ip を destination_ip にするため)
    for chunk in _chunks(tunnel_ids, 100):
        for t in list_all(fetch, "vpn/tunnel-terminations/", {"tunnel_id": chunk}):
            if t["id"] not in {x["id"] for x in tunnel_terms}:
                tunnel_terms.append(t)
    outside = sorted({_id(t.get("outside_ip")) for t in tunnel_terms if t.get("outside_ip")} - set(ips))
    for chunk in _chunks(outside, 100):
        for ip in list_all(fetch, "ipam/ip-addresses/", {"id": chunk}):
            ips[ip["id"]] = ip

    vlan_ids: set[int] = set()
    for i in interfaces + vm_interfaces:
        if i.get("untagged_vlan"):
            vlan_ids.add(_id(i["untagged_vlan"]))
        vlan_ids.update(_id(v) for v in i.get("tagged_vlans") or [])
    vlans: dict[int, dict] = {}
    for chunk in _chunks(site_ids, 100):
        for v in list_all(fetch, "ipam/vlans/", {"site_id": chunk}):
            vlans[v["id"]] = v
    missing = sorted(vlan_ids - set(vlans))
    for chunk in _chunks(missing, 100):
        for v in list_all(fetch, "ipam/vlans/", {"id": chunk}):
            vlans[v["id"]] = v

    l2vpn_terms: dict[int, dict] = {}
    for key, ids_ in (("vlan_id", sorted(vlans)), ("interface_id", if_ids), ("vminterface_id", vmif_ids)):
        for chunk in _chunks(ids_, 100):
            for t in list_all(fetch, "vpn/l2vpn-terminations/", {key: chunk}):
                l2vpn_terms[t["id"]] = t
    l2vpn_ids = sorted({_id(t["l2vpn"]) for t in l2vpn_terms.values()})
    l2vpns = [x for chunk in _chunks(l2vpn_ids, 100) for x in list_all(fetch, "vpn/l2vpns/", {"id": chunk})]
    # 範囲の VLAN に付いた L2VPN の、ほかの VLAN の終端も読む (VNI の重複を見つけるため)
    for chunk in _chunks(l2vpn_ids, 100):
        for t in list_all(fetch, "vpn/l2vpn-terminations/", {"l2vpn_id": chunk}):
            l2vpn_terms.setdefault(t["id"], t)

    group_ids_v = sorted({_id(v["group"]) for v in vlans.values() if v.get("group")})
    vlan_groups = [g for chunk in _chunks(group_ids_v, 100) for g in list_all(fetch, "ipam/vlan-groups/", {"id": chunk})]

    vrf_ids = sorted({_id(x.get("vrf")) for x in [*interfaces, *vm_interfaces, *ips.values()] if x.get("vrf")})
    vrfs = [v for chunk in _chunks(vrf_ids, 100) for v in list_all(fetch, "ipam/vrfs/", {"id": chunk})]

    cluster_ids = sorted({_id(v["cluster"]) for v in vms.values() if v.get("cluster")})
    clusters = [c for chunk in _chunks(cluster_ids, 100) for c in list_all(fetch, "virtualization/clusters/", {"id": chunk})]

    return {
        "vlan_groups": [_vlan_group(g) for g in sorted(vlan_groups, key=lambda g: g["id"])],
        "vlans": [{"id": v["id"], "vid": v["vid"], "name": v.get("name") or "", "group": _id(v.get("group")),
                   "site": _id(v.get("site")), "description": v.get("description") or ""}
                  for v in sorted(vlans.values(), key=lambda v: v["id"])],
        "vrfs": [{"id": v["id"], "name": v["name"], "rd": v.get("rd") or None,
                  "import_targets": [t["name"] for t in v.get("import_targets") or []],
                  "export_targets": [t["name"] for t in v.get("export_targets") or []],
                  "description": v.get("description") or ""}
                 for v in sorted(vrfs, key=lambda v: v["id"])],
        "ip_addresses": [{"id": ip["id"], "address": ip["address"], "vrf": _id(ip.get("vrf")),
                          "role": _value(ip.get("role")) or None,
                          "assigned_object_type": ip.get("assigned_object_type"),
                          "assigned_object_id": ip.get("assigned_object_id")}
                         for ip in sorted(ips.values(), key=lambda x: x["id"])],
        "fhrp_groups": [{"id": g["id"], "protocol": _value(g["protocol"]), "group_id": g["group_id"],
                         "name": g.get("name") or ""} for g in sorted(groups, key=lambda g: g["id"])],
        "fhrp_group_assignments": [{"id": a["id"], "group": _id(a["group"]), "interface_type": a["interface_type"],
                                    "interface_id": a["interface_id"], "priority": a.get("priority")}
                                   for a in sorted(assignments, key=lambda a: a["id"])],
        "l2vpns": [{"id": x["id"], "name": x["name"], "type": _value(x["type"]), "identifier": x.get("identifier")}
                   for x in sorted(l2vpns, key=lambda x: x["id"])],
        "l2vpn_terminations": [{"id": t["id"], "l2vpn": _id(t["l2vpn"]),
                                "assigned_object_type": t["assigned_object_type"],
                                "assigned_object_id": t["assigned_object_id"]}
                               for t in sorted(l2vpn_terms.values(), key=lambda t: t["id"])],
        "tunnels": [{"id": t["id"], "name": t["name"], "encapsulation": _value(t["encapsulation"]),
                     "description": t.get("description") or ""} for t in sorted(tunnels, key=lambda t: t["id"])],
        "tunnel_terminations": [{"id": t["id"], "tunnel": _id(t["tunnel"]), "role": _value(t.get("role")) or "peer",
                                 "termination_type": t["termination_type"], "termination_id": t["termination_id"],
                                 "outside_ip": _id(t.get("outside_ip"))}
                                for t in sorted(tunnel_terms, key=lambda t: t["id"])],
        "clusters": [{"id": c["id"], "name": c["name"]} for c in sorted(clusters, key=lambda c: c["id"])],
        "virtual_machines": [_vm(vms[k]) for k in vm_ids],
        "vm_interfaces": [_vm_interface(i) for i in sorted(vm_interfaces, key=lambda i: i["id"])],
    }


def _virtual_machines(fetch: Fetch, scope: Scope, device_ids: list[int], site_ids: list[int]) -> dict[int, dict]:
    """範囲の VM: 範囲の機器に載る VM、範囲の機器のサイトの VM、範囲の選び方 (タグ・テナント・名前) に当たる VM"""
    found: dict[int, dict] = {}
    if scope.empty:
        return {v["id"]: v for v in list_all(fetch, "virtualization/virtual-machines/")}
    for key, values in (("device_id", device_ids), ("site_id", site_ids)):
        for chunk in _chunks(values, 100):
            for v in list_all(fetch, "virtualization/virtual-machines/", {key: chunk}):
                found[v["id"]] = v
    for key, values in (("tag", scope.tags), ("tenant", scope.tenants), ("name", scope.devices)):
        if values:
            for v in list_all(fetch, "virtualization/virtual-machines/", {key: values}):
                found[v["id"]] = v
    return found


def _devices(fetch: Fetch, scope: Scope) -> dict[int, dict]:
    if scope.empty:
        return {d["id"]: d for d in list_all(fetch, "dcim/devices/")}
    found: dict[int, dict] = {}
    for key, values in (("site", scope.sites), ("tag", scope.tags), ("tenant", scope.tenants), ("name", scope.devices)):
        if values:
            for d in list_all(fetch, "dcim/devices/", {key: values}):
                found[d["id"]] = d
    return found


def _trace(fetch: Fetch, iface: dict) -> dict[str, Any]:
    """trace の応答を IR の CablePath に畳む

    応答は区間の並びで、1 つの区間は [近い端の一覧, ケーブル, 遠い端の一覧] (NetBox 4.7.7 で確かめた)。
    最初の区間の近い端が始まりの IF、最後の区間の遠い端が終端。あいだの端は盤のポート (FrontPort /
    RearPort) か回線の終端 (CircuitTermination)。盤は 1 つにつき 1 つの表記にし、前面のポートの名前を使う
    """
    segments = fetch(f"dcim/interfaces/{iface['id']}/trace/")
    cables: list[int] = []
    terms: list[int] = []
    panels: list[tuple[str, str | None, str | None]] = []   # (盤の名前, 前面のポート, 背面のポート)
    last_far: list[dict] = []
    for n, (near, cable, far) in enumerate(segments):
        middle = ([] if n == 0 else list(near or []))
        if cable:
            cables.append(cable["id"])
        last_far = far or []
        if n < len(segments) - 1:
            middle += list(far or [])
        for obj in middle:
            _visit(obj, panels, terms)
    destinations = []
    for obj in last_far:
        model = model_of(obj)
        if model in ("dcim.interface", "circuits.providernetwork", "circuits.circuittermination"):
            if model == "circuits.circuittermination":
                terms.append(obj["id"])
            destinations.append({"model": model, "pk": obj["id"]})
        else:
            _visit(obj, panels, terms)
    via = [f"{name}:{front or rear}" for name, front, rear in panels]
    return {
        "origin": iface["id"],
        "destinations": destinations,
        "complete": len(destinations) == 1,
        "split": len(last_far) > 1,
        "via": via,
        "cables": cables,
        "circuit_terminations": _dedupe(terms),
    }


def _visit(obj: dict, panels: list[tuple[str, str | None, str | None]], terms: list[int]) -> None:
    model = model_of(obj)
    if model in ("dcim.frontport", "dcim.rearport"):
        device = (obj.get("device") or {}).get("name") or "?"
        port = str(obj.get("name", obj["id"]))
        if panels and panels[-1][0] == device:
            name, front, rear = panels[-1]
            panels[-1] = (name, front or (port if model == "dcim.frontport" else None),
                          rear or (port if model == "dcim.rearport" else None))
        else:
            panels.append((device, port if model == "dcim.frontport" else None,
                           port if model == "dcim.rearport" else None))
    elif model == "circuits.circuittermination":
        terms.append(obj["id"])


def model_of(obj: dict) -> str:
    url = obj.get("url", "")
    m = re.search(r"/api/([a-z-]+/[a-z-]+)/\d+/?$", url)
    if m and m.group(1) in _MODEL_OF_PATH:
        return _MODEL_OF_PATH[m.group(1)]
    return m.group(1) if m else ""


def _named(obj: dict) -> dict:
    return {"id": obj["id"], "name": obj["name"], "slug": obj["slug"]}


def _id(obj: Any) -> int | None:
    return obj["id"] if isinstance(obj, dict) else obj


def _value(obj: Any) -> Any:
    return obj.get("value") if isinstance(obj, dict) else obj


def _device(d: dict) -> dict:
    return {
        "id": d["id"],
        "name": d.get("name"),
        "role": _id(d.get("role") or d.get("device_role")),
        "site": _id(d.get("site")),
        "tenant": _id(d.get("tenant")),
        "platform": _id(d.get("platform")),
        "device_type": _id(d.get("device_type")),
        "virtual_chassis": _id(d.get("virtual_chassis")),
        "vc_position": d.get("vc_position"),
        "front_port_count": d.get("front_port_count") or 0,
        "rear_port_count": d.get("rear_port_count") or 0,
        "tags": [t["slug"] for t in d.get("tags") or []],
        "custom_fields": d.get("custom_fields") or {},
    }


def _interface(i: dict) -> dict:
    return {
        "id": i["id"],
        "device": _id(i["device"]),
        "name": i["name"],
        "type": _value(i.get("type")),
        "enabled": bool(i.get("enabled", True)),
        "lag": _id(i.get("lag")),
        "parent": _id(i.get("parent")),
        "bridge": _id(i.get("bridge")),
        "speed": i.get("speed"),
        "mgmt_only": bool(i.get("mgmt_only")),
        "mark_connected": bool(i.get("mark_connected")),
        "cable": _id(i.get("cable")),
        "description": i.get("description") or "",
        "tags": [t["slug"] for t in i.get("tags") or []],
        "custom_fields": i.get("custom_fields") or {},
        "mode": _value(i.get("mode")) or None,
        "untagged_vlan": _id(i.get("untagged_vlan")),
        "tagged_vlans": [_id(v) for v in i.get("tagged_vlans") or []],
        "vrf": _id(i.get("vrf")),
        "mtu": i.get("mtu"),
    }


def _vlan_group(g: dict) -> dict:
    scope = g.get("scope") or {}
    slug = scope.get("slug") if isinstance(scope, dict) else None
    if not slug and isinstance(scope, dict) and scope.get("name"):
        slug = scope["name"]          # Rack と Cluster は slug を持たない。変換で正規化する
    return {"id": g["id"], "name": g["name"], "slug": g["slug"], "scope_type": g.get("scope_type"),
            "scope_id": g.get("scope_id"), "scope_slug": slug}


def _vm(v: dict) -> dict:
    return {
        "id": v["id"], "name": v["name"], "cluster": _id(v.get("cluster")), "device": _id(v.get("device")),
        "role": _id(v.get("role")), "site": _id(v.get("site")), "tenant": _id(v.get("tenant")),
        "platform": _id(v.get("platform")),
        "tags": [t["slug"] for t in v.get("tags") or []],
        "custom_fields": v.get("custom_fields") or {},
    }


def _vm_interface(i: dict) -> dict:
    return {
        "id": i["id"], "virtual_machine": _id(i["virtual_machine"]), "name": i["name"],
        "enabled": bool(i.get("enabled", True)), "vrf": _id(i.get("vrf")), "mode": _value(i.get("mode")) or None,
        "untagged_vlan": _id(i.get("untagged_vlan")),
        "tagged_vlans": [_id(v) for v in i.get("tagged_vlans") or []],
        "description": i.get("description") or "",
        "tags": [t["slug"] for t in i.get("tags") or []],
        "custom_fields": i.get("custom_fields") or {},
    }


def _termination(t: dict) -> dict:
    ttype = t.get("termination_type")
    return {
        "id": t["id"],
        "circuit": _id(t["circuit"]),
        "term_side": t["term_side"],
        "termination_type": ttype,
        "termination_id": t.get("termination_id"),
        "port_speed": t.get("port_speed"),
    }


def _chunks(items: list[int], size: int) -> list[list[int]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def _dedupe(items: list[int]) -> list[int]:
    seen: set[int] = set()
    return [x for x in items if not (x in seen or seen.add(x))]
