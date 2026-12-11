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
| `interfaces` | `{id, device, name, type, enabled, lag, parent, bridge, speed, mgmt_only, mark_connected, cable, description, tags, custom_fields}` |
| `cable_paths` | Interface から始まる経路を畳んだもの (下) |
| `circuits` | `{id, cid, provider, commit_rate}` (`provider` は Provider の名前) |
| `circuit_terminations` | `{id, circuit, term_side, termination_type, termination_id, port_speed}` |
| `provider_networks` | `{id, name}` |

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

## 実装 2 で足すもの

VLAN・IF の mode・IP・VRF・FHRP・トンネル・L2VPN・VM のフィールド。足しても `/1` のまま。
