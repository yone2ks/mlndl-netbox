"""NetBox の REST API から IR を取り出す (ADR-0031 D2・D4・D10)

- 変換の本体と分けた層。ここだけが NetBox に触る
- REST を標準ライブラリ (urllib) で読む。ページングは `next` をたどる
- ケーブルの経路は Interface の trace (`/api/dcim/interfaces/<id>/trace/`) を読んで畳み、IR の cable_paths に書く
- トークンは引数で受け取る (CLI は環境変数から渡す。シェルの履歴に残さない)

まだ NetBox 4.7 の実物では試していない。trace の応答の形 (とくに回線の向こう側が
Region / SiteGroup / Location で終わるとき) は ADR-0032 の「未確認のまま残るもの」に当たる。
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
    }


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
