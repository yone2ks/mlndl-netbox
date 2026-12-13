"""L2 / L3 と VM の写像の試験 (ADR-0032 D2-3・D2-4・D3・D4・D6・D7・D8・D11)"""

from __future__ import annotations

import copy

import pytest
from mlndl import validate_all

from conftest import codes, run
from mlndl_netbox.output import _prune

SUP = "mlndl-netbox-supplement/1"


def _data(topology):
    return _prune(topology.model_dump(mode="json", exclude_none=True, exclude_unset=True, by_alias=True))


def _iface(ir, pk, dev, name, typ="10gbase-x-sfpp", **kw):
    ir["interfaces"].append({"id": pk, "device": dev, "name": name, "type": typ, **kw})


def _ip(ir, pk, addr, if_pk, typ="dcim.interface", **kw):
    ir.setdefault("ip_addresses", []).append(
        {"id": pk, "address": addr, "assigned_object_type": typ, "assigned_object_id": if_pk, **kw})


def _l3(topology, l3_id):
    return next(e for e in _data(topology)["layer3"]["interfaces"] if e["id"] == l3_id)


def _strict_ok(topology):
    result = validate_all(topology, strict=True)
    assert result.errors == [] and result.warnings == [], (result.errors, result.warnings)


# ── VLAN とポート ──────────────────────────────────────────────

@pytest.fixture
def vlan_ir(ir):
    ir["vlans"] = [{"id": 100, "vid": 100, "name": "app", "site": 1}, {"id": 200, "vid": 200, "site": 1}]
    _iface(ir, 12, 1, "Ethernet2", mode="access", untagged_vlan=100)
    _iface(ir, 13, 1, "Port-Channel1", "lag", mode="tagged", tagged_vlans=[100], untagged_vlan=200)
    _iface(ir, 14, 1, "Ethernet3", lag=13)
    _iface(ir, 15, 1, "Ethernet4", lag=13, mode="access", untagged_vlan=100)
    _iface(ir, 16, 1, "Ethernet5", mode="tagged-all")
    return ir


def test_vlan_ports(vlan_ir):
    topo, report = run(vlan_ir)
    vlans = {v["id"]: v for v in _data(topo)["layer2"]["vlans"]}
    assert vlans["vlan-100"]["access_ports"] == [{"interface": "leaf1-ethernet2"}]
    assert vlans["vlan-100"]["trunk_ports"] == [{"lag": "lag-leaf1-port-channel1"}]
    assert vlans["vlan-200"]["trunk_ports"] == [{"lag": "lag-leaf1-port-channel1", "native": True}]
    assert sorted(codes(report, "dropped")) == ["vlan.lag-member", "vlan.tagged-all"]
    assert topo.meta.network_types == ["l1-physical", "l2-network"]
    _strict_ok(topo)


def test_vlan_id_suffix_and_asymmetry(ir):
    ir["sites"].append({"id": 2, "name": "Osaka", "slug": "osaka"})
    ir["vlan_groups"] = [{"id": 1, "name": "core", "slug": "core", "scope_type": "dcim.site", "scope_id": 1,
                          "scope_slug": "tokyo-dc"}]
    ir["vlans"] = [{"id": 1, "vid": 500, "group": 1, "site": 1}, {"id": 2, "vid": 500, "site": 1},
                   {"id": 3, "vid": 500}, {"id": 4, "vid": 600, "site": 1}]
    for n, vlan in enumerate((1, 2, 3)):
        _iface(ir, 30 + n, 1, f"Ethernet{10 + n}", mode="access", untagged_vlan=vlan)
    topo, report = run(ir)
    ids = [v["id"] for v in _data(topo)["layer2"]["vlans"]]
    # Group → <scope>-<group>、Site だけ → <site>、どちらもない → vlan-<vid> のまま (D4 の非対称)
    assert ids == ["vlan-500", "vlan-500-tokyo-dc", "vlan-500-tokyo-dc-core", "vlan-600"]
    assert codes(report, "transformed").count("vlan.id-suffixed") == 2


# ── サブ IF ───────────────────────────────────────────────────

def test_subinterfaces(ir):
    ir["vlans"] = [{"id": 300, "vid": 300, "site": 1}]
    _iface(ir, 40, 1, "Ethernet1.300", "virtual", parent=11, mode="access", untagged_vlan=300)
    _iface(ir, 41, 1, "Ethernet1.400", "virtual", parent=11)
    _iface(ir, 42, 1, "Ethernet1.500", "virtual", parent=11)
    _iface(ir, 43, 1, "Ethernet1.600", "virtual", parent=11, mode="q-in-q", untagged_vlan=300)
    _ip(ir, 1, "10.9.0.1/30", 40)
    sup = {"supplement_version": SUP,
           "netbox": {"subinterface_vlan_ids": [{"target": {"model": "dcim.interface", "pk": 42}, "vlan_id": 500}]}}
    topo, report = run(ir, supplement=sup)
    subifs = {s["name"]: s for s in _data(topo)["layer2"]["subinterfaces"]}
    assert subifs["Ethernet1.300"] == {"id": "subif-leaf1-ethernet1-300", "attaches_to": {"interface": "leaf1-ethernet1"},
                                       "vlan_id": 300, "name": "Ethernet1.300"}
    assert subifs["Ethernet1.500"]["vlan_id"] == 500
    assert "Ethernet1.400" not in subifs and "Ethernet1.600" not in subifs
    assert sorted(codes(report, "dropped")) == ["subinterface.no-vlan-id", "subinterface.q-in-q"]
    l3 = _l3(topo, "leaf1-ethernet1-300")
    assert l3["attaches_to"] == {"subinterface": "subif-leaf1-ethernet1-300"}
    _strict_ok(topo)


# ── L3 IF と VRF ──────────────────────────────────────────────

def test_l3_interfaces(ir):
    ir["vrfs"] = [{"id": 1, "name": "Tenant A", "rd": "65001:1", "import_targets": ["65001:1", "bad"], "export_targets": []}]
    _iface(ir, 13, 1, "Port-Channel1", "lag")
    _iface(ir, 14, 1, "Ethernet3", lag=13)
    _iface(ir, 19, 1, "Loopback0", "virtual")
    _iface(ir, 18, 1, "Vlan999", "virtual")
    _ip(ir, 1, "10.1.0.0/31", 11, vrf=1)
    _ip(ir, 2, "10.1.0.8/31", 13)
    _ip(ir, 3, "10.1.0.10/31", 14)
    _ip(ir, 4, "10.0.0.1/32", 19, role="loopback")
    _ip(ir, 5, "10.0.0.99/32", 19, role="secondary")
    _ip(ir, 6, "10.0.0.254/32", 19, role="vrrp")
    _ip(ir, 7, "2001:db8::1/128", 19)
    ir["interfaces"][0]["vrf"] = 1
    topo, report = run(ir)
    assert _l3(topo, "leaf1-ethernet1-l3") == {"id": "leaf1-ethernet1-l3", "node": "leaf1", "name": "Ethernet1",
                                               "ip": "10.1.0.0/31", "vrf": "vrf-tenant-a",
                                               "attaches_to": {"interface": "leaf1-ethernet1"}}
    assert _l3(topo, "leaf1-port-channel1")["attaches_to"] == {"lag": "lag-leaf1-port-channel1"}
    lo = _l3(topo, "leaf1-loopback0")
    assert lo["ip"] == "10.0.0.1/32" and lo["ipv6"] == "2001:db8::1/128" and "attaches_to" not in lo
    vrf = _data(topo)["layer3"]["vrfs"][0]
    assert vrf == {"id": "vrf-tenant-a", "rd": "65001:1", "route_targets": {"import": ["65001:1"]}}
    assert sorted(codes(report, "dropped")) == ["ip.lag-member", "ip.secondary", "ip.vip-on-interface", "vrf.rt-format"]
    assert "interface.virtual-no-ip" in codes(report, "out_of_scope")
    refs = topo.model_dump(mode="json")["meta"]["netbox"]["source_refs"]["leaf1-loopback0"]
    assert {"model": "ipam.ipaddress", "pk": 4} in refs and {"model": "dcim.interface", "pk": 19} in refs
    assert topo.meta.network_types == ["l1-physical", "l3-unicast"]


def test_vrf_mismatch_is_fatal(ir):
    ir["vrfs"] = [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]
    ir["interfaces"][0]["vrf"] = 1
    _ip(ir, 1, "10.1.0.0/31", 11, vrf=2)
    topo, report = run(ir)
    assert topo is None and codes(report, "fatal") == ["ip.vrf-mismatch"]


# ── SVI の結び付き (補足) ─────────────────────────────────────

def _svi_ir(ir):
    ir = copy.deepcopy(ir)
    ir["vlans"] = [{"id": 100, "vid": 100, "site": 1}]
    _iface(ir, 18, 1, "Vlan100", "virtual")
    _ip(ir, 1, "192.0.2.1/24", 18)
    return ir


def test_svi_binding(ir):
    sup = {"supplement_version": SUP,
           "netbox": {"svi_bindings": [{"target": {"model": "dcim.interface", "pk": 18}, "vlan": "vlan-100"}]}}
    topo, report = run(_svi_ir(ir), supplement=sup)
    assert _l3(topo, "leaf1-vlan100")["attaches_to"] == {"vlan": "vlan-100"}
    assert "svi.bound-by-supplement" in codes(report, "transformed")


def test_svi_binding_errors(ir):
    def bind(pk, vlan="vlan-100"):
        return {"supplement_version": SUP,
                "netbox": {"svi_bindings": [{"target": {"model": "dcim.interface", "pk": pk}, "vlan": vlan}]}}
    topo, report = run(_svi_ir(ir), supplement=bind(18, "vlan-101"))
    assert codes(report, "fatal") == ["supplement.unknown-id"]
    topo, report = run(_svi_ir(ir), supplement=bind(11))
    assert codes(report, "fatal") == ["supplement.target-kind"]
    topo, report = run(_svi_ir(ir), supplement=bind(999))
    assert codes(report, "fatal") == ["supplement.unknown-target"]


# ── FHRP と anycast gateway ───────────────────────────────────

def _fhrp_ir(ir, protocol="vrrp3", priority=110, vips=("192.0.2.254/24", "fe80::1/64")):
    ir = _svi_ir(ir)
    ir["fhrp_groups"] = [{"id": 1, "protocol": protocol, "group_id": 10}]
    ir["fhrp_group_assignments"] = [{"id": 1, "group": 1, "interface_type": "dcim.interface", "interface_id": 18,
                                     "priority": priority}]
    for n, vip in enumerate(vips):
        _ip(ir, 90 + n, vip, 1, typ="ipam.fhrpgroup")
    return ir


def test_fhrp_vrrp(ir):
    topo, report = run(_fhrp_ir(ir))
    assert _l3(topo, "leaf1-vlan100")["gateway_redundancy"] == [
        {"mode": "vrrp", "group_id": 10, "vip": "192.0.2.254", "priority": 110},
        {"mode": "vrrp", "group_id": 10, "vip": "fe80::1", "priority": 110},
    ]
    assert sorted(codes(report, "transformed")) == ["fhrp.vip-split", "fhrp.vrrp-version"]


def test_fhrp_limits(ir):
    topo, report = run(_fhrp_ir(ir, priority=255, vips=("192.0.2.254/24", "2001:db8::1/64")))
    assert _l3(topo, "leaf1-vlan100")["gateway_redundancy"] == [{"mode": "vrrp", "group_id": 10, "vip": "192.0.2.254"}]
    assert sorted(codes(report, "dropped")) == ["fhrp.priority", "fhrp.vip-not-link-local"]
    topo, report = run(_fhrp_ir(ir, protocol="glbp"))
    assert "fhrp.protocol" in codes(report, "dropped")
    topo, report = run(_fhrp_ir(ir, protocol="hsrp", priority=255))
    assert _l3(topo, "leaf1-vlan100")["gateway_redundancy"][0] == {
        "mode": "hsrp", "group_id": 10, "vip": "192.0.2.254", "priority": 255}


def _anycast_ir(ir, addr2="172.16.0.1/24", role2="anycast", vlan2=True, dev2=2):
    ir = copy.deepcopy(ir)
    ir["vlans"] = [{"id": 100, "vid": 100, "site": 1}]
    _iface(ir, 18, 1, "Vlan100", "virtual")
    _iface(ir, 28, dev2, "Vlan100" if dev2 == 2 else "Vlan100b", "virtual")
    _ip(ir, 1, "172.16.0.1/24", 18, role="anycast")
    _ip(ir, 2, addr2, 28, role=role2)
    binds = [{"target": {"model": "dcim.interface", "pk": 18}, "vlan": "vlan-100"}]
    if vlan2:
        binds.append({"target": {"model": "dcim.interface", "pk": 28}, "vlan": "vlan-100"})
    return ir, {"supplement_version": SUP, "netbox": {"svi_bindings": binds}}


def test_anycast_gateway(ir):
    data, sup = _anycast_ir(ir)
    topo, report = run(data, supplement=sup)
    for l3 in ("leaf1-vlan100", "leaf2-vlan100"):
        assert _l3(topo, l3)["gateway_redundancy"] == [{"mode": "anycast_gateway"}]
    assert codes(report, "transformed").count("anycast.gateway") == 2
    _strict_ok(topo)


@pytest.mark.parametrize("kwargs, severity, code", [
    ({"role2": None}, "dropped", "anycast.mixed-roles"),
    ({"vlan2": False}, "dropped", "anycast.vtep-candidate"),
    ({"dev2": 1}, "dropped", "anycast.same-node"),
    ({"addr2": "172.16.0.1/25"}, "fatal", "anycast.prefix-mismatch"),
])
def test_anycast_conditions(ir, kwargs, severity, code):
    data, sup = _anycast_ir(ir, **kwargs)
    topo, report = run(data, supplement=sup)
    assert code in codes(report, severity)


# ── L2VPN ─────────────────────────────────────────────────────

def _l2vpn_ir(ir, **l2vpn):
    ir = copy.deepcopy(ir)
    ir["vlans"] = [{"id": 100, "vid": 100, "site": 1}]
    _iface(ir, 19, 1, "Loopback0", "virtual")
    _ip(ir, 1, "10.0.0.1/32", 19)
    ir["l2vpns"] = [{"id": 1, "name": "app", "type": "vxlan-evpn", "identifier": 10100, **l2vpn}]
    ir["l2vpn_terminations"] = [{"id": 1, "l2vpn": 1, "assigned_object_type": "ipam.vlan", "assigned_object_id": 100}]
    return ir


def test_l2vni_needs_vteps_from_supplement(ir):
    topo, report = run(_l2vpn_ir(ir))
    assert "vxlans" not in _data(topo).get("layer2", {})
    assert "l2vpn.no-vteps" in codes(report, "dropped")
    sup = {"supplement_version": SUP, "layer2": {
        "vteps": [{"id": "vtep-leaf1", "sources": ["leaf1-loopback0"]}],
        "vxlans": [{"id": "vni-10100", "type": "l2vni", "vni": 10100, "vlans": ["vlan-100"], "vteps": ["vtep-leaf1"]}]}}
    topo, report = run(_l2vpn_ir(ir), supplement=sup)
    assert _data(topo)["layer2"]["vxlans"][0]["vteps"] == ["vtep-leaf1"]


def test_l2vpn_errors(ir):
    topo, report = run(_l2vpn_ir(ir, type="vpls"))
    assert "l2vpn.type" in codes(report, "dropped")
    data = _l2vpn_ir(ir)
    data["l2vpns"].append({"id": 2, "name": "dup", "type": "vxlan", "identifier": 10100})
    data["l2vpn_terminations"].append({"id": 2, "l2vpn": 2, "assigned_object_type": "ipam.vlan", "assigned_object_id": 100})
    topo, report = run(data)
    assert codes(report, "fatal") == ["l2vpn.duplicate-identifier"]


# ── トンネル ──────────────────────────────────────────────────

def _tunnel_ir(ir, encapsulation="gre", roles=("peer", "peer"), peer_in_scope=True, tunnel_ip=True):
    ir = copy.deepcopy(ir)
    ir["tunnels"] = [{"id": 1, "name": "t1", "encapsulation": encapsulation}]
    _iface(ir, 17, 1, "Tunnel1", "virtual")
    _iface(ir, 27, 2, "Tunnel1", "virtual")
    _iface(ir, 16, 1, "Ethernet9")
    _iface(ir, 26, 2, "Ethernet9")
    _ip(ir, 1, "203.0.113.1/30", 16)
    _ip(ir, 2, "198.51.100.1/30", 26)
    if tunnel_ip:
        _ip(ir, 3, "172.31.0.1/30", 17)
        _ip(ir, 4, "172.31.0.2/30", 27)
    peer_if = 27 if peer_in_scope else 999
    ir["tunnel_terminations"] = [
        {"id": 1, "tunnel": 1, "role": roles[0], "termination_type": "dcim.interface", "termination_id": 17, "outside_ip": 1},
        {"id": 2, "tunnel": 1, "role": roles[1], "termination_type": "dcim.interface", "termination_id": peer_if, "outside_ip": 2},
    ]
    return ir


def test_tunnel_between_two_nodes(ir):
    topo, report = run(_tunnel_ir(ir))
    tunnels = {t["id"]: t for t in _data(topo)["layer3"]["tunnel_interfaces"]}
    assert tunnels["tunnel-leaf1-tunnel1"] == {
        "id": "tunnel-leaf1-tunnel1", "node": "leaf1", "type": "gre", "source": "leaf1-ethernet9-l3",
        "destination_interface": "leaf2-ethernet9-l3", "ip": "172.31.0.1/30", "description": "t1"}
    assert tunnels["tunnel-leaf2-tunnel1"]["destination_interface"] == "leaf1-ethernet9-l3"
    assert "leaf1-tunnel1" not in {e["id"] for e in _data(topo)["layer3"]["interfaces"]}
    _strict_ok(topo)


def test_tunnel_peer_out_of_topology(ir):
    data = _tunnel_ir(ir, peer_in_scope=False, encapsulation="ip-ip")
    data["ip_addresses"][1]["assigned_object_id"] = 999
    topo, report = run(data)
    (tunnel,) = _data(topo)["layer3"]["tunnel_interfaces"]
    assert tunnel["destination_ip"] == "198.51.100.1" and tunnel["type"] == "ipip"
    assert "tunnel.ipip" in codes(report, "transformed")


@pytest.mark.parametrize("kwargs, code", [
    ({"roles": ("hub", "spoke")}, "tunnel.hub-spoke"),
    ({"encapsulation": "ipsec-transport"}, "tunnel.encapsulation"),
    ({"encapsulation": "ipsec-tunnel", "tunnel_ip": False}, "tunnel.ipsec-policy"),
])
def test_tunnel_dropped(ir, kwargs, code):
    topo, report = run(_tunnel_ir(ir, **kwargs))
    assert code in codes(report, "dropped")


# ── 仮想マシン ────────────────────────────────────────────────

def _vm_ir(ir, **vm):
    ir = copy.deepcopy(ir)
    ir["clusters"] = [{"id": 1, "name": "Tokyo Cluster"}]
    ir["virtual_machines"] = [{"id": 1, "name": "web-01", "cluster": 1, "device": 1, "site": 1, **vm}]
    ir["vm_interfaces"] = [{"id": 1, "virtual_machine": 1, "name": "eth0", "mode": "access", "untagged_vlan": 5}]
    _ip(ir, 1, "192.0.2.10/24", 1, typ="virtualization.vminterface")
    return ir


def test_vm_on_host(ir):
    topo, report = run(_vm_ir(ir))
    data = _data(topo)
    vm = next(n for n in data["layer1"]["nodes"] if n["id"] == "web-01")
    assert vm == {"id": "web-01", "name": "web-01", "implementation": "vm", "attaches_to": "leaf1",
                  "labels": {"site": "tokyo-dc", "cluster": "tokyo-cluster"}}
    assert _l3(topo, "web-01-eth0-l3")["attaches_to"] == {"interface": "web-01-eth0"}
    assert "vm.interface-vlan" in codes(report, "out_of_scope")
    _strict_ok(topo)


def test_vm_without_host(ir):
    topo, report = run(_vm_ir(ir, device=None))
    vm = next(n for n in _data(topo)["layer1"]["nodes"] if n["id"] == "web-01")
    assert "attaches_to" not in vm and "vm.no-device" in codes(report, "transformed")
    topo, report = run(_vm_ir(ir, device=None, cluster=None))
    assert "vm.no-host" in codes(report, "dropped")
