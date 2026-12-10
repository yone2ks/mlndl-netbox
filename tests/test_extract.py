"""取り出しの層。NetBox の代わりに、URL → JSON の辞書を返す関数を渡す"""

from __future__ import annotations

from mlndl_netbox import NetBoxIR
from mlndl_netbox.config import Scope
from mlndl_netbox.extract import extract, list_all, model_of

API = "https://nb.example/api"


def _page(results, next_url=None):
    return {"count": len(results), "next": next_url, "previous": None, "results": results}


def _if(pk, name, device=1):
    return {"id": pk, "url": f"{API}/dcim/interfaces/{pk}/", "name": name, "device": {"id": device, "name": "leaf1"}}


def test_list_all_follows_next():
    pages = {
        "dcim/sites/?limit=1000": _page([{"id": 1}], f"{API}/dcim/sites/?limit=1000&offset=1000"),
        f"{API}/dcim/sites/?limit=1000&offset=1000": _page([{"id": 2}]),
    }
    assert [s["id"] for s in list_all(pages.__getitem__, "dcim/sites/")] == [1, 2]


def test_model_of():
    assert model_of({"url": f"{API}/dcim/front-ports/3/"}) == "dcim.frontport"
    assert model_of({"url": f"{API}/circuits/provider-networks/1/"}) == "circuits.providernetwork"


def test_extract_folds_trace_through_patch_panel():
    front_a = {"id": 7, "url": f"{API}/dcim/front-ports/7/", "name": "1", "device": {"id": 9, "name": "pp-a1"}}
    rear_a = {"id": 8, "url": f"{API}/dcim/rear-ports/8/", "name": "1", "device": {"id": 9, "name": "pp-a1"}}
    trace = [
        [[_if(11, "Ethernet1")], {"id": 1}, [front_a]],
        [[rear_a], {"id": 2}, [_if(21, "Ethernet1", device=2)]],
    ]
    device = {"id": 1, "name": "leaf1", "role": {"id": 1}, "site": {"id": 1}, "tenant": None, "platform": None,
              "device_type": {"id": 1}, "virtual_chassis": None, "vc_position": None, "tags": [], "custom_fields": {}}
    iface = {"id": 11, "device": {"id": 1}, "name": "Ethernet1", "type": {"value": "10gbase-x-sfpp"},
             "enabled": True, "lag": None, "parent": None, "bridge": None, "speed": 10000000,
             "mgmt_only": False, "mark_connected": False, "cable": {"id": 1}, "description": "", "tags": [],
             "custom_fields": {}}
    responses = {
        "status/": {"netbox-version": "4.7.6"},
        "dcim/devices/?site=tokyo-dc&limit=1000": _page([device]),
        "dcim/interfaces/?device_id=1&limit=1000": _page([iface]),
        "dcim/interfaces/11/trace/": trace,
    }

    def fetch(url: str):
        if url in responses:
            return responses[url]
        return _page([])                       # ほかの一覧は空

    ir = extract(fetch, Scope(sites=["tokyo-dc"]))
    assert ir["cable_paths"] == [{
        "origin": 11, "destinations": [{"model": "dcim.interface", "pk": 21}], "complete": True, "split": False,
        "via": ["pp-a1:1"], "cables": [1, 2], "circuit_terminations": [],
    }]
    assert ir["interfaces"][0]["type"] == "10gbase-x-sfpp"
    NetBoxIR.model_validate(ir)               # IR のスキーマに合う
