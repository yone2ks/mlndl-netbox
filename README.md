# mlndl-netbox

NetBox のデータから [MLNDL](https://github.com/yone2ks/mlndl) のトポロジー (YAML) を作るアダプター。
NetBox → MLNDL の片方向で、NetBox には書き戻さない。

契約は mlndl の [ADR-0031](https://github.com/yone2ks/mlndl/blob/main/docs/decisions/0031-netbox-adapter-contract.md)、
NetBox のモデルを MLNDL の何に写すかは [ADR-0032](https://github.com/yone2ks/mlndl/blob/main/docs/decisions/0032-netbox-mapping.md) (informative)。

## 状態

**実装 2 (L2 / L3)**。

- 実装 1 (L1): Device・Site・Interface・Cable (パッチパネルを越えた経路)・LAG・Virtual Chassis・Circuit
- 実装 2 (L2 / L3): VLAN と IF の mode (ポート)・サブ IF・SVI (補足で結ぶ)・IP・VRF・FHRP・anycast gateway・トンネル・L2VPN (VXLAN)・VM
- まだ写さない: 制御プレーン (実装 3。プラグインは読まない)
- L2 / L3 の取り出しは、実物の NetBox ではまだ確かめていない。変換は手で書いた IR の見本 [examples/dc-osaka.ir.json](examples/dc-osaka.ir.json) で確かめ、出力は mlndl の `validate --strict` を通り、ndl-viz で表示できる
- 公開のデモ (demo.netbox.dev、NetBox 4.7.7) のキャンパスの 4 サイト (ncsu-065・117・118・128) で、取り出しから変換までを通した。盤と回線を越える 12 本のリンクが出て、mlndl の `validate --strict` を通る。そのデモには名前のない機器が 1 台あり、補足の `device_names` で名前を与えて通した

## 使い方

```bash
pip install -e ".[dev]"
```

NetBox から IR (中間表現の JSON) を取り出す。トークンは環境変数から読む。

```bash
export NETBOX_TOKEN=...
mlndl-netbox extract --url https://netbox.example.com --config adapter.yaml -o ir.json
```

IR と補足と設定から MLNDL の YAML と報告を作る。

```bash
mlndl-netbox build ir.json --config adapter.yaml --supplement extra.yaml -o topology.yaml --report report.yaml
```

- 終了コード: `fatal` があれば 1 (YAML は書かない)。設定の `fail_on` に書いた語が 1 件でもあれば 1。それ以外は 0
- 報告は 5 語 (`fatal` / `dropped` / `out_of_scope` / `transformed` / `inferred`)。`out_of_scope` と `inferred` は件数だけを `summary` に出す。コードの一覧は [docs/report-codes.md](docs/report-codes.md)
- IR の形は [docs/ir.md](docs/ir.md)

見本:

- L1: [examples/site-tokyo.ir.json](examples/site-tokyo.ir.json) → [site-tokyo.yaml](examples/site-tokyo.yaml)・[site-tokyo.report.yaml](examples/site-tokyo.report.yaml)
- L2 / L3 と VM: [examples/dc-osaka.ir.json](examples/dc-osaka.ir.json) と補足 [dc-osaka.supplement.yaml](examples/dc-osaka.supplement.yaml) → [dc-osaka.yaml](examples/dc-osaka.yaml)・[dc-osaka.report.yaml](examples/dc-osaka.report.yaml)

```bash
mlndl-netbox build examples/dc-osaka.ir.json --config examples/dc-osaka.config.yaml --supplement examples/dc-osaka.supplement.yaml
```

Python から:

```python
from mlndl_netbox import AdapterConfig, NetBoxIR, dump_topology, transform

topology, report = transform(NetBoxIR.model_validate_json(text), None, AdapterConfig())
if topology is not None:
    print(dump_topology(topology))
```

## 設定 (`adapter.yaml`)

```yaml
scope:                      # どれかに当たる機器を範囲に入れる (OR)。どれも書かなければ全部
  sites: [tokyo-dc]         # Site の slug
  tags: [mlndl]             # タグの slug
  tenants: [acme]           # Tenant の slug
  devices: [core1]          # Device の name
custom_fields:              # カスタムフィールドの名前は利用者が決める (ADR-0031 D8)
  skip: mlndl_skip          # 真なら写さない
  device_type: mlndl_device_type   # device_type の上書き
skip_tag: mlndl-skip        # このタグの付いた機器と IF は写さない
fail_on: [fatal]            # 終了コードを 1 にする語
report_show: [fatal, dropped, transformed]   # 報告に 1 件ずつ並べる語
meta:
  name: dc1
```

## 補足 YAML

NetBox のコアにない情報 (Ethernet Segment・VTEP・vSwitch など) を与える (ADR-0031 D7)。

```yaml
supplement_version: "mlndl-netbox-supplement/1"
layer1:                     # mlndl と同じ区画名。エントリの id ごとに丸ごと置き換えるか、足す
  ethernet_segments:
    - {id: es-server1, members: [{lag: lag-leaf1-bond1}, {lag: lag-leaf2-bond1}]}
netbox:
  vc_unfold: ["dc1-mlag-pair"]   # 畳まない VC (MLAG のペアを VC に入れている現場)
  device_names:                  # NetBox で名前のない Device に名前を与える
    - {target: {model: dcim.device, pk: 106}, name: app-server-1}
```

`device_names` の `name` は NetBox の Device の名前と同じ扱いで、id は正規化して作る。NetBox に名前のある Device には使えず、名前から作る id がほかの機器と重なれば止まる (`-N` は付けない)。区画名の口は id で指すので、名前のない機器はまず `device_names` で id を作る。

NetBox のコアに置き場所のないものは補足で与える:

```yaml
netbox:
  svi_bindings:             # SVI と VLAN (NetBox のコアに結び付きがない。名前の Vlan100 からは推し量らない)
    - {target: {model: dcim.interface, pk: 2099}, vlan: vlan-100}
  subinterface_vlan_ids:    # サブ IF のタグ (untagged_vlan がないとき。名前の .300 からは読まない)
    - {target: {model: dcim.interface, pk: 3003}, vlan_id: 300}
layer2:
  vteps:                    # VTEP は NetBox にない
    - {id: vtep-leaf1-leaf2, sources: [leaf1-loopback0, leaf2-loopback0], address: 10.0.100.1/32}
  vxlans:                   # L2VPN から作った L2VNI を、vteps 付きで丸ごと置き換える
    - {id: vni-10100, type: l2vni, vni: 10100, vlans: [vlan-100], vteps: [vtep-leaf1-leaf2]}
```

L2VNI は `vteps` が 1 つ以上要る (ADR-0028)。補足で置き換えなかった L2VNI は書かずに `dropped` の `l2vpn.no-vteps` で報告する。

## 実装で決めたこと (ADR-0032 に書いていない細部)

- **id**: 機器は Device (VC なら VirtualChassis) の名前、L1 IF は `<機器の id>-<IF の名前>`、LAG は `lag-<機器の id>-<LAG の名前>`、L1 リンクは `link-<両端の機器の id を辞書順に>`。正規化は ADR-0002 D6 の 4 に加えて、英小文字と数字以外の並びを `-` にする (`GigabitEthernet1/0/1` → `gigabitethernet1-0-1`)。重なれば、機器は (モデル, PK) の順、ほかは PK の順に `-2`・`-3` …
- **事業者網の箱のポート**: `name` は相手の拠点の `labels.site` (ADR-0017 の書き方)。同じ箱に同じ拠点から 2 本目があれば `<site>-2`。id は `<箱の id>-<name>`
- **リンクの description**: `via <盤>:<ポート> -> ...` と `circuit <cid> (<事業者>, commit <帯域>)` を `; ` でつなぐ。書式はアダプターが決め、下流は読み取らない (ADR-0017 D4)
- **盤**: IF を 1 つも持たず、前面 / 背面のポートを持つ機器は盤とみなし、機器として書かない (`out_of_scope` の `device.patch-panel`。ADR-0005 D3-2)。名前や role では決めない
- **source_refs**: 畳んだ VC は ADR-0031 D6 の例どおりメンバーの Device だけを並べる。L1 リンクは通ったケーブルと回線、箱は Provider Network (か Region など)、箱のポートは向こう側の CircuitTermination
- **L3 IF の id**: 物理の IF は `<L1 IF の id>-l3`、LAG・サブ IF・`type: virtual` は `<機器の id>-<IF の名前>`、VM の IF は `<VM の L1 IF の id>-l3`。サブ IF は `subif-<機器の id>-<名前>`、VRF は `vrf-<名前>`、L2VNI は `vni-<identifier>`、トンネル IF は `tunnel-<機器の id>-<名前>`
- **VLAN を選ぶ範囲**: 範囲の機器のポートが指す VLAN、範囲のサイトの VLAN、範囲のサイトを scope に持つ VLAN Group の VLAN
- **`type: virtual` の IF**: IP・FHRP・SVI の結び付き・トンネルの終端のどれもなければ書かない (`out_of_scope`)。親を持てばサブ IF、トンネルの終端ならトンネル IF、ほかは L3 IF (ループバックなど)
- **IP の選び方**: IF ごとに IPv4 と IPv6 を 1 つずつ。`role: secondary` でないものの PK の小さいほう。VIP の role の IP は IF には書かない (FHRP のグループから書く)
- **VRF の照合**: IF の VRF と IP の VRF が食い違えば止める。IP の VRF がなければ global (default VRF) とみなす。NetBox の VRF が空なら mlndl の `vrf` を書かない (default VRF)
- **トンネル**: 終端は `type: virtual` の IF だけ。source は外側の IP を持つ同じ機器の IF の L3 IF、相手はもう一方の終端の source (範囲の外なら外側の IP を `destination_ip` に)
- **VM**: 載るホストが範囲の外なら `attaches_to` を書かずに VM は書く。VM の IF の VLAN は書かない (vSwitch のポートで書く。ADR-0030)
- **REST**: ADR-0031 D2 は pynetbox を例に挙げているが、依存を増やさないため標準ライブラリで REST を読む。ページングは `next` をたどる。v2 トークン (`nbt_` で始まる) は `Bearer`、それ以外は `Token`

## 開発

```bash
python -m pytest
```

mlndl はまだ PyPI にないので GitHub から入る。手元の mlndl を使うなら `pip install -e ../mlndl` を先に入れる。
