"""IR — NetBox から取り出したデータの中間表現 (ADR-0031 D2)

- 版は `mlndl-netbox-ir/1`。フィールドを足すだけなら /1 のまま、破壊的に変えたら /2
- NetBox の REST の応答を、変換に要るフィールドだけに絞った形。参照は NetBox の PK (int)
- ケーブルの経路は取り出しのときに畳み、cable_paths に書く。変換の本体は経路を計算しない
- 実装 1 は L1 (Device・Site・Interface・Cable・LAG・VC・Circuit) のフィールドだけを持つ。
  L2 / L3 のフィールドは実装 2 で足す (加算なので /1 のまま)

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

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
