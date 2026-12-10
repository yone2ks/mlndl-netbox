"""試験の共通の部品。IR は dict で組み、NetBoxIR にして渡す"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from mlndl_netbox import AdapterConfig, NetBoxIR, transform
from mlndl_netbox.supplement import merge_documents
from mlndl_netbox.report import Report

BASE_IR: dict[str, Any] = {
    "schema": "mlndl-netbox-ir/1",
    "netbox_version": "4.7.6",
    "sites": [{"id": 1, "name": "Tokyo DC", "slug": "tokyo-dc"}],
    "device_roles": [{"id": 1, "name": "Leaf", "slug": "leaf"}],
    "platforms": [{"id": 1, "name": "Arista EOS", "slug": "arista-eos"}],
    "device_types": [{"id": 1, "name": "DCS-7050SX3", "slug": "dcs-7050sx3"}],
    "devices": [
        {"id": 1, "name": "leaf1", "role": 1, "site": 1, "platform": 1, "device_type": 1},
        {"id": 2, "name": "leaf2", "role": 1, "site": 1, "platform": 1, "device_type": 1},
    ],
    "interfaces": [
        {"id": 11, "device": 1, "name": "Ethernet1", "type": "10gbase-x-sfpp", "speed": 10000000, "cable": 1},
        {"id": 21, "device": 2, "name": "Ethernet1", "type": "10gbase-x-sfpp", "speed": 10000000, "cable": 1},
    ],
    "cable_paths": [
        {"origin": 11, "destinations": [{"model": "dcim.interface", "pk": 21}], "cables": [1]},
        {"origin": 21, "destinations": [{"model": "dcim.interface", "pk": 11}], "cables": [1]},
    ],
}


@pytest.fixture
def ir() -> dict[str, Any]:
    return copy.deepcopy(BASE_IR)


def run(ir: dict[str, Any], config: dict[str, Any] | None = None, supplement: dict[str, Any] | None = None):
    report = Report()
    sup = merge_documents([("test", supplement)], report) if supplement is not None else None
    assert not report.has_fatal, report.items
    return transform(NetBoxIR.model_validate(ir), sup, AdapterConfig.model_validate(config or {}))


def codes(report, severity: str | None = None) -> list[str]:
    return [i.code for i in report.items if severity is None or i.severity == severity]
