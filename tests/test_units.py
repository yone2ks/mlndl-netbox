import pytest

from mlndl_netbox import ids
from mlndl_netbox.speed import kbps_to_link_speed


@pytest.mark.parametrize("text, expected", [
    ("GigabitEthernet1/0/1", "gigabitethernet1-0-1"),
    ("Port_Channel__10", "port-channel-10"),
    ("-Leaf.1-", "leaf-1"),
    ("ge-0/0/0.100", "ge-0-0-0-100"),
])
def test_normalize(text, expected):
    assert ids.normalize(text) == expected


def test_allocate_suffix_and_truncate():
    alloc = ids.IdAllocator()
    assert alloc.allocate("leaf1") == ("leaf1", False)
    assert alloc.allocate("leaf1") == ("leaf1-2", True)
    assert alloc.allocate("leaf1") == ("leaf1-3", True)
    long = "a" * 70
    first, _ = alloc.allocate(long)
    second, suffixed = alloc.allocate(long)
    assert len(first) == 63 and len(second) == 63 and second.endswith("-2") and suffixed


@pytest.mark.parametrize("kbps, expected", [
    (10_000_000, "10G"),
    (2_500_000, "2.5G"),
    (100_000, "100M"),
    (1_000, "1M"),
    (64, "64K"),
    (1_600_000_000, "1.6T"),
    (400_000_000, "400G"),
    (0, None),
])
def test_kbps_to_link_speed(kbps, expected):
    assert kbps_to_link_speed(kbps) == expected
