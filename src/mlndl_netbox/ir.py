"""IR — NetBox から取り出したデータの中間表現 (ADR-0031 D2)

- 版は `mlndl-netbox-ir/1`。フィールドを足すだけなら /1 のまま、破壊的に変えたら /2
- NetBox の REST の応答を、変換に要るフィールドだけに絞った形。参照は NetBox の PK (int)
- ケーブルの経路は取り出しのときに畳み、cable_paths に書く。変換の本体は経路を計算しない
- 実装 1 で L1 (Device・Site・Interface・Cable・LAG・VC・Circuit)、実装 2 で L2 / L3 (VLAN・IF の mode・
  IP・VRF・FHRP・L2VPN・トンネル・VM) のフィールドを足した (加算なので /1 のまま)

フィールドの意味は docs/ir.md。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

IR_SCHEMA = "mlndl-netbox-ir/1"


class _Base(BaseModel):
    # 取り出し層が書く形なので、知らないキーは書き間違いとして止める
    model_config = ConfigDict(extra="forbid")


class Named(_Base):
    """Site・Region・SiteGroup・Location・Tenant・DeviceRole・Platform・DeviceType の共通の形"""

    id: int
    name: str
    slug: str


class ProviderNetwork(_Base):
    id: int
    name: str


class VirtualChassis(_Base):
    id: int
    name: str                       # 必須だが一意ではない (ADR-0032 D5)
    master: int | None = None       # dcim.device の PK


class Device(_Base):
    id: int
    name: str | None = None         # NetBox では任意。ないと id を作れない (fatal)
    role: int | None = None
    site: int | None = None
    tenant: int | None = None
    platform: int | None = None
    device_type: int | None = None
    virtual_chassis: int | None = None
    vc_position: int | None = None
    # 盤 (パッチパネル) を見分けるための数 (Device の front_port_count / rear_port_count)
    front_port_count: int = 0
    rear_port_count: int = 0
    tags: list[str] = []                         # タグの slug
    custom_fields: dict[str, object] = {}


class Interface(_Base):
    id: int
    device: int
    name: str
    type: str                                    # NetBox の Interface の type の値 (1000base-t・lag・virtual など)
    enabled: bool = True
    lag: int | None = None                       # 親の LAG の Interface の PK
    parent: int | None = None
    bridge: int | None = None
    speed: int | None = None                     # Kbps
    mgmt_only: bool = False
    mark_connected: bool = False
    cable: int | None = None                     # 直接つながるケーブルの PK
    description: str = ""
    tags: list[str] = []
    custom_fields: dict[str, object] = {}
    # 実装 2 (L2 / L3)
    mode: str | None = None                      # access / tagged / tagged-all / q-in-q
    untagged_vlan: int | None = None             # ipam.vlan の PK
    tagged_vlans: list[int] = []
    vrf: int | None = None                       # ipam.vrf の PK
    mtu: int | None = None                       # トンネル IF の mtu にだけ使う


class VLANGroup(_Base):
    id: int
    name: str
    slug: str
    scope_type: str | None = None                # dcim.site・dcim.sitegroup・dcim.region・dcim.location・dcim.rack・virtualization.cluster など
    scope_id: int | None = None
    scope_slug: str | None = None                # scope の slug (Rack と Cluster は name を正規化して入れる)


class VLAN(_Base):
    id: int
    vid: int
    name: str = ""
    group: int | None = None
    site: int | None = None
    description: str = ""


class VRF(_Base):
    id: int
    name: str
    rd: str | None = None
    import_targets: list[str] = []               # RouteTarget の name
    export_targets: list[str] = []
    description: str = ""


class IPAddress(_Base):
    id: int
    address: str                                 # CIDR (10.0.0.1/24)
    vrf: int | None = None
    role: str | None = None                      # loopback / secondary / anycast / vip / vrrp / hsrp / glbp / carp
    # 付いている先。dcim.interface・virtualization.vminterface・ipam.fhrpgroup のどれか
    assigned_object_type: str | None = None
    assigned_object_id: int | None = None


class FHRPGroup(_Base):
    id: int
    protocol: str                                # vrrp2 / vrrp3 / hsrp / glbp / carp / clusterxl / other
    group_id: int
    name: str = ""


class FHRPGroupAssignment(_Base):
    id: int
    group: int
    interface_type: str                          # dcim.interface か virtualization.vminterface
    interface_id: int
    priority: int | None = None


class L2VPN(_Base):
    id: int
    name: str
    type: str                                    # vxlan / vxlan-evpn / vpls / ...
    identifier: int | None = None


class L2VPNTermination(_Base):
    id: int
    l2vpn: int
    assigned_object_type: str                    # ipam.vlan・dcim.interface・virtualization.vminterface
    assigned_object_id: int


class Tunnel(_Base):
    id: int
    name: str
    encapsulation: str                           # gre / ip-ip / ipsec-tunnel / ipsec-transport / wireguard / ...
    description: str = ""


class TunnelTermination(_Base):
    id: int
    tunnel: int
    role: str = "peer"                           # peer / hub / spoke
    termination_type: str                        # dcim.interface か virtualization.vminterface
    termination_id: int
    outside_ip: int | None = None                # ipam.ipaddress の PK


class Cluster(_Base):
    id: int
    name: str                                    # Cluster は slug を持たない


class VirtualMachine(_Base):
    id: int
    name: str                                    # NetBox で必須
    cluster: int | None = None
    device: int | None = None                    # 載るホストの Device の PK
    role: int | None = None
    site: int | None = None
    tenant: int | None = None
    platform: int | None = None
    tags: list[str] = []
    custom_fields: dict[str, object] = {}


class VMInterface(_Base):
    id: int
    virtual_machine: int
    name: str
    enabled: bool = True
    vrf: int | None = None
    mode: str | None = None
    untagged_vlan: int | None = None
    tagged_vlans: list[int] = []
    description: str = ""
    tags: list[str] = []
    custom_fields: dict[str, object] = {}


class Endpoint(_Base):
    """経路の終端。model は dcim.interface・circuits.providernetwork・circuits.circuittermination のどれか"""

    model: Literal["dcim.interface", "circuits.providernetwork", "circuits.circuittermination"]
    pk: int


class CablePath(_Base):
    """Interface から始まるケーブルの経路を畳んだもの (ADR-0032 D10)

    - destinations: 経路の終端。分かれる経路では 2 つ以上、途切れれば空
    - complete / split: NetBox の CablePath の is_complete / is_split
    - via: 通ったパッチパネルのポートの表記 (`PP-A1:1` など)。description に書くだけで、解釈しない
    - cables: 通ったケーブルの PK (経路の順)
    - circuit_terminations: 通った CircuitTermination の PK (経路の順)
    - 終端が Region / SiteGroup / Location の回線で NetBox が経路を終端まで出さないときは、
      取り出し層が回線の向こう側の CircuitTermination を destinations に書く
    """

    origin: int                                  # dcim.interface の PK
    destinations: list[Endpoint] = []
    complete: bool = True
    split: bool = False
    via: list[str] = []
    cables: list[int] = []
    circuit_terminations: list[int] = []


class Circuit(_Base):
    id: int
    cid: str
    provider: str                                # Provider の name
    commit_rate: int | None = None               # Kbps


class CircuitTermination(_Base):
    id: int
    circuit: int
    term_side: Literal["A", "Z"]
    # 終端の種類 (NetBox 4.2 からの termination_type)。dcim.site・dcim.location・dcim.region・
    # dcim.sitegroup・circuits.providernetwork のどれか、なければ None
    termination_type: str | None = None
    termination_id: int | None = None
    port_speed: int | None = None                # Kbps


class NetBoxIR(_Base):
    schema_: Literal["mlndl-netbox-ir/1"] = Field(alias="schema")
    netbox_version: str                          # /api/status/ の netbox-version
    sites: list[Named] = []
    regions: list[Named] = []
    site_groups: list[Named] = []
    locations: list[Named] = []
    tenants: list[Named] = []
    device_roles: list[Named] = []
    platforms: list[Named] = []
    device_types: list[Named] = []               # name は model
    virtual_chassis: list[VirtualChassis] = []
    devices: list[Device] = []
    interfaces: list[Interface] = []
    cable_paths: list[CablePath] = []
    circuits: list[Circuit] = []
    circuit_terminations: list[CircuitTermination] = []
    provider_networks: list[ProviderNetwork] = []
    # 実装 2 (L2 / L3)
    vlan_groups: list[VLANGroup] = []
    vlans: list[VLAN] = []
    vrfs: list[VRF] = []
    ip_addresses: list[IPAddress] = []
    fhrp_groups: list[FHRPGroup] = []
    fhrp_group_assignments: list[FHRPGroupAssignment] = []
    l2vpns: list[L2VPN] = []
    l2vpn_terminations: list[L2VPNTermination] = []
    tunnels: list[Tunnel] = []
    tunnel_terminations: list[TunnelTermination] = []
    clusters: list[Cluster] = []
    virtual_machines: list[VirtualMachine] = []
    vm_interfaces: list[VMInterface] = []

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
