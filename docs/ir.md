# IR (`mlndl-netbox-ir/1`)

NetBox から取り出したデータを、変換に要るフィールドだけに絞って JSON にしたもの (mlndl の ADR-0031 D2)。
取り出し (`mlndl-netbox extract`) が書き、変換 (`mlndl-netbox build`) が読む。型の正本は [`src/mlndl_netbox/ir.py`](../src/mlndl_netbox/ir.py)。

- 版: `schema: "mlndl-netbox-ir/1"`。フィールドを足すだけなら `/1` のまま、破壊的に変えたら `/2`。パッケージの版とは別に動かす
- 参照は NetBox の PK (整数)。`tags` はタグの slug の一覧
- 知らないキーは受け付けない (取り出しの書き間違いを見つけるため)
- 速度 (`speed`・`port_speed`・`commit_rate`) は NetBox と同じ Kbps

## 一覧

| キー | 中身 |
|---|---|
| `netbox_version` | `/api/status/` の `netbox-version`。4.5 より前なら変換で止める |
| `sites` / `regions` / `site_groups` / `locations` / `tenants` / `device_roles` / `platforms` / `device_types` | `{id, name, slug}` (DeviceType の `name` は `model`) |
| `virtual_chassis` | `{id, name, master}` |
| `devices` | `{id, name, role, site, tenant, platform, device_type, virtual_chassis, vc_position, front_port_count, rear_port_count, tags, custom_fields}`。`front_port_count` / `rear_port_count` は盤を見分けるのに使う |
| `interfaces` | `{id, device, name, type, enabled, lag, parent, bridge, speed, mgmt_only, mark_connected, cable, description, tags, custom_fields, mode, untagged_vlan, tagged_vlans, vrf, mtu}`。`mode` は `access` / `tagged` / `tagged-all` / `q-in-q` |
| `cable_paths` | Interface から始まる経路を畳んだもの (下) |
| `circuits` | `{id, cid, provider, commit_rate}` (`provider` は Provider の名前) |
| `circuit_terminations` | `{id, circuit, term_side, termination_type, termination_id, port_speed}` |
| `provider_networks` | `{id, name}` |
| `vlan_groups` | `{id, name, slug, scope_type, scope_id, scope_slug}`。`scope_slug` は VLAN の id の接尾辞に使う (Rack など slug を持たないものは名前) |
| `vlans` | `{id, vid, name, group, site, description}` |
| `vrfs` | `{id, name, rd, import_targets, export_targets, description}`。RT は値の文字列 |
| `ip_addresses` | `{id, address, vrf, role, assigned_object_type, assigned_object_id}`。`assigned_object_type` は `dcim.interface` / `virtualization.vminterface` / `ipam.fhrpgroup` |
| `fhrp_groups` | `{id, protocol, group_id, name}` |
| `fhrp_group_assignments` | `{id, group, interface_type, interface_id, priority}` |
| `l2vpns` | `{id, name, type, identifier}` |
| `l2vpn_terminations` | `{id, l2vpn, assigned_object_type, assigned_object_id}` |
| `tunnels` | `{id, name, encapsulation, description}` |
| `tunnel_terminations` | `{id, tunnel, role, termination_type, termination_id, outside_ip}` |
| `clusters` | `{id, name}` |
| `virtual_machines` | `{id, name, cluster, device, role, site, tenant, platform, tags, custom_fields}` |
| `vm_interfaces` | `{id, virtual_machine, name, enabled, vrf, mode, untagged_vlan, tagged_vlans, description, tags, custom_fields}` |

## `cable_paths`

ケーブルの経路は取り出しのときに畳む。変換は経路を計算しない (ADR-0031 D2、ADR-0005 D3-2)。

```json
{
  "origin": 102,
  "destinations": [{"model": "dcim.interface", "pk": 211}],
  "complete": true,
  "split": false,
  "via": ["pp-a1:1", "pp-b1:1"],
  "cables": [2, 3],
  "circuit_terminations": []
}
```

- `destinations` の `model` は `dcim.interface`・`circuits.providernetwork`・`circuits.circuittermination` のどれか
- 回線の向こう側が Region / SiteGroup / Location で終わるときは、その CircuitTermination を `destinations` に書く
- `via` は通ったパッチパネル (`<盤の名前>:<前面のポートの名前>`)。盤 1 つにつき 1 つ。リンクの `description` に書くだけで、解釈しない
- trace の応答は区間の並びで、1 つの区間は `[近い端の一覧, ケーブル, 遠い端の一覧]` (NetBox 4.7.7 の demo.netbox.dev で確かめた)。
  最初の区間の近い端が始まりの IF、最後の区間の遠い端が終端、あいだが盤のポートと回線の終端
- 経路は両端から 1 本ずつ書いてよい。変換は 1 本のリンクにまとめる

## L2 / L3 と VM の取り出し

実装 2 で足した (`/1` のまま)。範囲の機器の IF から IP・FHRP の割り当て・トンネルの終端・L2VPN の終端を引き、そこから参照される VLAN・VRF・VLAN Group・FHRP グループ・Cluster を id で引く。
VLAN は範囲のサイトのものも引く。VM は範囲の機器に載るもの・範囲のサイトのものと、`scope` のタグ・Tenant・名前に当たるものを引く。

**実物の NetBox ではまだ確かめていない** (手で書いた IR と偽の応答だけで試験した)。フィルタの名前 (`fhrpgroup_id` など) と応答の形は、デモで確かめてから直す。
