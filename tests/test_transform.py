"""変換の本体の試験 (ADR-0031・ADR-0032 の L1)"""

from __future__ import annotations

from mlndl import validate_all

from conftest import codes, run
from mlndl_netbox.output import _prune
from mlndl_netbox.report import Report
from mlndl_netbox.supplement import merge_documents


def _l1(topology):
    """空の一覧を除いた layer1 (YAML に書く形)"""
    return _prune(topology.model_dump(mode="json", exclude_none=True))["layer1"]


def test_basic_link_is_valid_and_strict(ir):
    topo, report = run(ir)
    assert not report.has_fatal
    l1 = _l1(topo)
    assert [n["id"] for n in l1["nodes"]] == ["leaf1", "leaf2"]
    assert l1["links"] == [{"id": "link-leaf1-leaf2", "endpoints": ["leaf1-ethernet1", "leaf2-ethernet1"], "link_speed": "10G"}]
    result = validate_all(topo, strict=True)
    assert result.errors == [] and result.warnings == []


def test_meta_netbox(ir):
    topo, _ = run(ir, config={"meta": {"name": "dc1"}})
    meta = topo.model_dump(mode="json")["meta"]
    assert meta["name"] == "dc1"
    assert meta["netbox"]["sites"] == {"tokyo-dc": "Tokyo DC"}
    refs = meta["netbox"]["source_refs"]
    assert refs["leaf1"] == [{"model": "dcim.device", "pk": 1}]
    assert refs["link-leaf1-leaf2"] == [{"model": "dcim.cable", "pk": 1}]
    assert list(refs) == sorted(refs)


def test_idempotent(ir):
    from mlndl_netbox import dump_topology
    a, _ = run(ir)
    b, _ = run(ir)
    assert dump_topology(a) == dump_topology(b)


# ── バージョン (ADR-0031 D10) ──────────────────────────────

def test_old_netbox_is_fatal(ir):
    ir["netbox_version"] = "4.4.9"
    topo, report = run(ir)
    assert topo is None and codes(report, "fatal") == ["netbox.version"]


def test_netbox_45_is_accepted(ir):
    ir["netbox_version"] = "v4.5.0-Docker-3.4"
    topo, report = run(ir)
    assert topo is not None and not report.has_fatal


# ── 機器と id (ADR-0002 D6・ADR-0032 D2-1) ────────────────────

def test_device_without_name_is_fatal(ir):
    ir["devices"][1]["name"] = None
    topo, report = run(ir)
    assert topo is None and "device.no-name" in codes(report, "fatal")


def test_name_starting_with_digit_is_fatal(ir):
    ir["devices"][1]["name"] = "1leaf"
    topo, report = run(ir)
    assert topo is None and "id.invalid" in codes(report, "fatal")


def test_node_id_collision_gets_suffix(ir):
    ir["devices"][1]["name"] = "Leaf1"
    topo, report = run(ir)
    assert [n["id"] for n in _l1(topo)["nodes"]] == ["leaf1", "leaf1-2"]
    suffixed = [i for i in report.items if i.code == "id.suffixed"]
    assert suffixed[0].severity == "transformed" and suffixed[0].target.id == "leaf1-2"


def test_device_type_prefers_platform_then_custom_field(ir):
    ir["devices"][1]["platform"] = None
    ir["devices"][0]["custom_fields"] = {"nb_kind": "cumulus_linux"}
    topo, _ = run(ir, config={"custom_fields": {"device_type": "nb_kind"}})
    types = {n["id"]: n["device_type"] for n in _l1(topo)["nodes"]}
    assert types == {"leaf1": "cumulus_linux", "leaf2": "dcs-7050sx3"}


# ── 範囲 (ADR-0031 D3) ────────────────────────────────────

def test_scope_drops_links_to_outside(ir):
    ir["devices"][1]["tags"] = ["lab"]
    topo, report = run(ir, config={"scope": {"tags": ["prod"], "devices": ["leaf1"]}})
    assert [n["id"] for n in _l1(topo)["nodes"]] == ["leaf1"]
    assert "links" not in _l1(topo) or _l1(topo)["links"] == []
    assert "link.peer-out-of-scope" in codes(report, "dropped")
    assert "scope.excluded" in codes(report, "out_of_scope")


def test_skip_tag(ir):
    ir["devices"][1]["tags"] = ["mlndl-skip"]
    topo, report = run(ir, config={"skip_tag": "mlndl-skip"})
    assert [n["id"] for n in _l1(topo)["nodes"]] == ["leaf1"]
    assert "scope.skipped" in codes(report, "out_of_scope")


# ── IF と LAG (ADR-0032 D3) ───────────────────────────────

def test_lag_members_and_nested_lag(ir):
    ir["interfaces"] += [
        {"id": 12, "device": 1, "name": "Port-Channel1", "type": "lag"},
        {"id": 13, "device": 1, "name": "Ethernet2", "type": "10gbase-x-sfpp", "lag": 12},
    ]
    topo, report = run(ir)
    assert _l1(topo)["lags"] == [{"id": "lag-leaf1-port-channel1", "node": "leaf1", "name": "Port-Channel1",
                                  "members": ["leaf1-ethernet2"]}]
    ir["interfaces"].append({"id": 14, "device": 1, "name": "Port-Channel2", "type": "lag", "lag": 12})
    topo, report = run(ir)
    assert topo is None and "lag.nested" in codes(report, "fatal")


def test_lag_without_members_is_dropped(ir):
    ir["interfaces"].append({"id": 12, "device": 1, "name": "Port-Channel1", "type": "lag"})
    topo, report = run(ir)
    assert "lags" not in _l1(topo)
    assert "lag.no-members" in codes(report, "dropped")
    assert "lag-leaf1-port-channel1" not in topo.model_dump(mode="json")["meta"]["netbox"]["source_refs"]


def test_interface_kinds(ir):
    ir["interfaces"] += [
        {"id": 15, "device": 1, "name": "Loopback0", "type": "virtual"},
        {"id": 16, "device": 1, "name": "br0", "type": "bridge"},
        {"id": 17, "device": 1, "name": "wlan0", "type": "ieee802.11ax"},
        {"id": 18, "device": 1, "name": "Ethernet3/1", "type": "10gbase-x-sfpp", "parent": 11},
    ]
    topo, report = run(ir)
    names = [i["name"] for i in _l1(topo)["interfaces"]]
    assert names == ["Ethernet1", "Ethernet1"]
    assert sorted(codes(report, "dropped")) == ["interface.breakout", "interface.bridge"]
    assert sorted(codes(report, "out_of_scope")) == ["interface.layer3-pending", "interface.type"]


# ── ケーブル (ADR-0032 D10) ───────────────────────────────

def test_split_and_incomplete_paths_are_dropped(ir):
    ir["cable_paths"][0] = {"origin": 11, "destinations": [{"model": "dcim.interface", "pk": 21},
                                                           {"model": "dcim.interface", "pk": 22}], "split": True}
    ir["cable_paths"][1] = {"origin": 21, "destinations": [], "complete": False}
    topo, report = run(ir)
    assert "links" not in _l1(topo)
    assert sorted(codes(report, "dropped")) == ["link.incomplete", "link.split"]


def test_speed_mismatch_takes_smaller(ir):
    ir["interfaces"][1]["speed"] = 1000000
    topo, report = run(ir)
    assert _l1(topo)["links"][0]["link_speed"] == "1G"
    assert "link.speed-mismatch" in codes(report, "transformed")


# ── Virtual Chassis (ADR-0032 D5) ─────────────────────────

def _vc_ir(ir):
    ir["virtual_chassis"] = [{"id": 5, "name": "stack-01", "master": 1}]
    for dev, pos in ((ir["devices"][0], 1), (ir["devices"][1], 2)):
        dev["virtual_chassis"] = 5
        dev["vc_position"] = pos
    ir["interfaces"] += [
        {"id": 19, "device": 1, "name": "mgmt0", "type": "1000base-t"},
        {"id": 29, "device": 2, "name": "mgmt0", "type": "1000base-t"},
    ]
    return ir


def test_vc_is_folded_and_same_names_renamed(ir):
    topo, report = run(_vc_ir(ir))
    l1 = _l1(topo)
    assert [n["id"] for n in l1["nodes"]] == ["stack-01"]
    names = sorted(i["name"] for i in l1["interfaces"])
    # メンバーどうしで同じ名前の IF (Ethernet1 と mgmt0) は、どれも <name>-member<vc_position> になる
    assert names == ["Ethernet1-member1", "Ethernet1-member2", "mgmt0-member1", "mgmt0-member2"]
    assert "links" not in l1                              # メンバーどうしのケーブルはスタックの線
    assert "vc.stack-cable" in codes(report, "out_of_scope")
    refs = topo.model_dump(mode="json")["meta"]["netbox"]["source_refs"]["stack-01"]
    assert refs == [{"model": "dcim.device", "pk": 1}, {"model": "dcim.device", "pk": 2}]


def test_vc_rename_covers_all_same_names(ir):
    topo, report = run(_vc_ir(ir))
    renamed = [i for i in report.items if i.code == "vc.member-rename"]
    assert len(renamed) == 4 and all(i.severity == "transformed" for i in renamed)


def test_vc_unfold(ir):
    topo, report = run(_vc_ir(ir), supplement={"supplement_version": "mlndl-netbox-supplement/1",
                                                "netbox": {"vc_unfold": ["stack-01"]}})
    l1 = _l1(topo)
    assert [n["id"] for n in l1["nodes"]] == ["leaf1", "leaf2"]
    assert [lk["id"] for lk in l1["links"]] == ["link-leaf1-leaf2"]
    assert codes(report, "transformed").count("vc.unfolded") == 2


def test_vc_without_master_is_fatal(ir):
    ir = _vc_ir(ir)
    ir["virtual_chassis"][0]["master"] = None
    topo, report = run(ir)
    assert topo is None and "vc.no-master" in codes(report, "fatal")


def test_vc_member_mismatch_is_fatal(ir):
    ir = _vc_ir(ir)
    ir["sites"].append({"id": 2, "name": "Osaka", "slug": "osaka"})
    ir["devices"][1]["site"] = 2
    topo, report = run(ir)
    assert topo is None and "vc.member-mismatch" in codes(report, "fatal")


# ── 補足 (ADR-0031 D7・D9) ────────────────────────────────

SUP = "mlndl-netbox-supplement/1"


def test_supplement_adds_and_replaces_by_id(ir):
    sup = {
        "supplement_version": SUP,
        "layer1": {
            "links": [{"id": "link-leaf1-leaf2", "endpoints": ["leaf1-ethernet1", "leaf2-ethernet1"],
                       "link_role": "peer-link"}],
            "lags": [{"id": "lag-leaf1-bond1", "node": "leaf1", "name": "bond1", "members": ["leaf1-ethernet1"]}],
        },
    }
    topo, report = run(ir, supplement=sup)
    l1 = _l1(topo)
    assert l1["links"] == [{"id": "link-leaf1-leaf2", "endpoints": ["leaf1-ethernet1", "leaf2-ethernet1"],
                            "link_role": "peer-link"}]
    assert [lag["id"] for lag in l1["lags"]] == ["lag-leaf1-bond1"]
    refs = topo.model_dump(mode="json")["meta"]["netbox"]["source_refs"]
    assert "lag-leaf1-bond1" not in refs and "link-leaf1-leaf2" in refs
    assert "supplement.replaced" in codes(report, "transformed")


def test_supplement_unknown_id_is_fatal_with_candidates(ir):
    sup = {"supplement_version": SUP,
           "layer1": {"lags": [{"id": "lag-leaf1-bond1", "node": "leaf1", "name": "bond1",
                                "members": ["leaf1-ethernet"]}]}}
    topo, report = run(ir, supplement=sup)
    assert topo is None
    item = next(i for i in report.items if i.code == "supplement.unknown-id")
    assert "leaf1-ethernet1" in item.message


def test_supplement_errors():
    from mlndl_netbox.report import Report
    from mlndl_netbox.supplement import merge_documents

    report = Report()
    assert merge_documents([("a", {"supplement_version": "x"})], report) is None
    assert codes(report) == ["supplement.version"]

    report = Report()
    doc = {"supplement_version": SUP, "layer2": {"vteps": [{"id": "vtep-a"}]}}
    assert merge_documents([("a", doc), ("b", doc)], report) is None
    assert codes(report) == ["supplement.duplicate-id"]

    report = Report()
    target = {"target": {"model": "dcim.interface", "pk": 1}, "vlan_id": 10}
    doc = {"supplement_version": SUP, "netbox": {"subinterface_vlan_ids": [target, {**target, "vlan_id": 20}]}}
    assert merge_documents([("a", doc)], report) is None
    assert codes(report) == ["supplement.duplicate-target"]


def test_patch_panel_device_is_not_written(ir):
    ir["devices"].append({"id": 3, "name": "PP:B117", "role": 1, "site": 1, "front_port_count": 48, "rear_port_count": 1})
    topo, report = run(ir)
    assert [n["id"] for n in _l1(topo)["nodes"]] == ["leaf1", "leaf2"]
    assert "device.patch-panel" in codes(report, "out_of_scope")


# ── 補足で名前を与える (ADR-0031 D7 の device_names) ──────────────

def _unnamed_ir(ir):
    """名前のない Device 3 を足し、leaf1 とケーブルで結ぶ"""
    ir["devices"].append({"id": 3, "name": None, "role": 1, "site": 1, "device_type": 1})
    ir["interfaces"] += [
        {"id": 12, "device": 1, "name": "Ethernet2", "type": "10gbase-x-sfpp", "speed": 10000000, "cable": 2},
        {"id": 31, "device": 3, "name": "eth0", "type": "10gbase-x-sfpp", "speed": 10000000, "cable": 2},
    ]
    ir["cable_paths"] += [
        {"origin": 12, "destinations": [{"model": "dcim.interface", "pk": 31}], "cables": [2]},
        {"origin": 31, "destinations": [{"model": "dcim.interface", "pk": 12}], "cables": [2]},
    ]
    return ir


def _names(*entries):
    return {"supplement_version": SUP,
            "netbox": {"device_names": [{"target": {"model": "dcim.device", "pk": pk}, "name": name}
                                        for pk, name in entries]}}


def test_unnamed_device_is_fatal_and_points_to_device_names(ir):
    topo, report = run(_unnamed_ir(ir))
    assert topo is None
    item = next(i for i in report.items if i.code == "device.no-name")
    assert "netbox.device_names" in item.message and "pk: 3" in item.message


def test_device_names_gives_a_name(ir):
    topo, report = run(_unnamed_ir(ir), supplement=_names((3, "App Server 1")))
    l1 = _l1(topo)
    node = next(n for n in l1["nodes"] if n["id"] == "app-server-1")
    assert node["name"] == "App Server 1"                 # NetBox の name と同じ扱い。id は正規化して作る
    assert "app-server-1-eth0" in [i["id"] for i in l1["interfaces"]]
    assert "link-app-server-1-leaf1" in [lk["id"] for lk in l1["links"]]
    assert "device.name-from-supplement" in codes(report, "transformed")
    refs = topo.model_dump(mode="json")["meta"]["netbox"]["source_refs"]["app-server-1"]
    assert refs == [{"model": "dcim.device", "pk": 3}]   # 名前は補足から、機器は NetBox から


def test_device_names_collision_is_fatal(ir):
    topo, report = run(_unnamed_ir(ir), supplement=_names((3, "LEAF1")))
    assert topo is None
    assert codes(report, "fatal") == ["device.name-collision"]
    assert "id.suffixed" not in codes(report)            # 黙って -N を付けない


def test_device_names_collision_between_supplied_names(ir):
    ir = _unnamed_ir(ir)
    ir["devices"].append({"id": 4, "name": None, "role": 1, "site": 1, "device_type": 1})
    topo, report = run(ir, supplement=_names((3, "app"), (4, "APP")))
    assert codes(report, "fatal") == ["device.name-collision"]


def test_device_names_unknown_target_lists_unnamed(ir):
    topo, report = run(_unnamed_ir(ir), supplement=_names((99, "x")))
    assert topo is None
    item = next(i for i in report.items if i.code == "supplement.unknown-target")
    assert "[3]" in item.message
    assert "device.no-name" not in codes(report)         # 補足の誤りで止め、重ねて出さない


def test_device_names_does_not_override_netbox_name(ir):
    topo, report = run(_unnamed_ir(ir), supplement=_names((3, "app"), (1, "other")))
    assert codes(report, "fatal") == ["device.named-in-netbox"]


def test_device_names_out_of_scope_is_dropped(ir):
    ir = _unnamed_ir(ir)
    ir["devices"][2]["tags"] = ["mlndl-skip"]
    topo, report = run(ir, config={"skip_tag": "mlndl-skip"}, supplement=_names((3, "app")))
    assert topo is not None
    assert "supplement.target-out-of-scope" in codes(report, "dropped")


def test_device_names_on_folded_vc_member_is_dropped(ir):
    ir = _vc_ir(ir)
    ir["devices"][1]["name"] = None
    topo, report = run(ir, supplement=_names((2, "leaf2")))
    assert [n["id"] for n in _l1(topo)["nodes"]] == ["stack-01"]
    assert "supplement.target-folded" in codes(report, "dropped")


def test_device_names_on_unfolded_vc_members(ir):
    ir = _vc_ir(ir)
    for dev in ir["devices"]:
        dev["name"] = None
    sup = _names((1, "mlag-a"), (2, "mlag-b"))
    sup["netbox"]["vc_unfold"] = ["stack-01"]
    topo, report = run(ir, supplement=sup)
    l1 = _l1(topo)
    assert [n["id"] for n in l1["nodes"]] == ["mlag-a", "mlag-b"]
    assert [lk["id"] for lk in l1["links"]] == ["link-mlag-a-mlag-b"]


def test_device_names_supplement_errors():
    report = Report()
    doc = {"supplement_version": SUP,
           "netbox": {"device_names": [{"target": {"model": "dcim.virtualchassis", "pk": 5}, "name": "x"}]}}
    assert merge_documents([("a", doc)], report) is None
    assert codes(report) == ["supplement.invalid"]
    report = Report()
    assert merge_documents([("a", _names((3, "a"), (3, "b")))], report) is None
    assert codes(report) == ["supplement.duplicate-target"]
    report = Report()
    assert merge_documents([("a", _names((3, "")))], report) is None
    assert codes(report) == ["supplement.invalid"]
