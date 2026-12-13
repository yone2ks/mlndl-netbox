# 報告のコードの一覧

報告 (`mlndl-netbox-report/1`) の 1 件は `{severity, code, source, target, message}`。
`severity` は 5 語 (mlndl の ADR-0031 D5)、`code` は `<領域>.<事象>`。`message` の文面は変わりうるので、ツールは `code` で見分ける。

| code | 語 | いつ出るか | 根拠 |
|---|---|---|---|
| `netbox.version` | fatal | NetBox の版が 4.5 より前、または読めない | ADR-0031 D10 |
| `device.no-name` | fatal | Device (か VirtualChassis) に名前がなく id を作れない。補足の `netbox.device_names` で名前を与えられる | ADR-0002 D6 の 5 |
| `device.named-in-netbox` | fatal | `device_names` が、NetBox に名前のある Device を指す (上書きしない) | ADR-0031 D7 |
| `device.name-collision` | fatal | `device_names` の名前から作る id が、ほかの機器の id と重なる (`-N` を付けない) | ADR-0031 D7 |
| `id.invalid` | fatal | 名前を正規化しても id の文法を満たさない (数字で始まるなど) | ADR-0002 D6 の 5 |
| `vc.no-master` | fatal | 畳む VC に master がない | ADR-0032 D5 |
| `vc.member-mismatch` | fatal | 畳む VC のメンバーで Site か DeviceType が食い違う | ADR-0032 D5 |
| `vc.no-position` | fatal | 同じ名前の IF を改名したいメンバーに `vc_position` がない | ADR-0032 D5 |
| `lag.nested` | fatal | LAG が別の LAG のメンバー | ADR-0032 D2 #9 |
| `supplement.version` | fatal | 補足の `supplement_version` が違う | ADR-0031 D7 |
| `supplement.invalid` | fatal | 補足の形が違う (知らないキー、id のないエントリなど) | ADR-0031 D7 |
| `supplement.duplicate-id` | fatal | 補足の区画名の口で同じ id を 2 回書いた | ADR-0031 D7 |
| `supplement.duplicate-target` | fatal | `netbox:` 区画で同じ対象に 2 つの値を書いた | ADR-0031 D7 |
| `supplement.unknown-id` | fatal | 補足が、生成したトポロジーにない id を指す。候補を案内に並べる | ADR-0031 D9 |
| `supplement.unknown-target` | fatal | `device_names` の target が IR にない Device を指す。名前のない Device の PK を案内に並べる | ADR-0031 D7 |
| `supplement.target-kind` | fatal | `svi_bindings` が親のない `type: virtual` 以外の IF を、`subinterface_vlan_ids` が親のある `type: virtual` 以外の IF を指す | ADR-0031 D7 |
| `ip.vrf-mismatch` | fatal | IF の VRF と、その IF に書く IP の VRF が食い違う (IP の VRF がなければ global とみなす) | ADR-0031 D11 L8 |
| `anycast.prefix-mismatch` | fatal | anycast gateway の組で、同じアドレスのプレフィックス長が食い違う | ADR-0032 D7 |
| `l2vpn.duplicate-identifier` | fatal | 2 つの L2VPN が同じ identifier (VNI) を持つ | ADR-0032 D8 |
| `topology.invalid` | fatal | 組み立てたトポロジーが mlndl のスキーマに合わない (補足の誤りか、アダプターの不具合) | — |
| `interface.bridge` | dropped | `type: bridge` か `bridge` フィールドのある IF | ADR-0032 D1 |
| `interface.breakout` | dropped | `type: channel`、または親の IF を持つ物理の IF (ブレークアウト) | ADR-0032 D2 #17 |
| `lag.no-members` | dropped | 写せるメンバーがない LAG (LAG を書かない) | ADR-0028 |
| `lag.member-other-node` | dropped | LAG のメンバーが別の機器にある (畳まない VC など) | ADR-0023 |
| `link.mark-connected` | dropped | ケーブルなしで接続済みの印の IF | ADR-0032 D2 #15 |
| `link.split` | dropped | 経路が分かれる | ADR-0032 D10 |
| `link.incomplete` | dropped | 経路が途切れる、回線の向こう側が何にもつながらない | ADR-0032 D10 |
| `link.peer-out-of-scope` | dropped | 相手の機器が範囲の外 | ADR-0031 D3 |
| `link.peer-not-l1` | dropped | 相手の IF を L1 IF として写していない | ADR-0032 D10 |
| `supplement.target-out-of-scope` | dropped | `device_names` の Device が範囲の外か、写さない印が付いている | ADR-0031 D7 |
| `supplement.target-folded` | dropped | `device_names` の Device が、1 台に畳む VC のメンバー (`vc_unfold` に書けば使う) | ADR-0031 D7 |
| `vlan.lag-member` | dropped | LAG のメンバーの IF に mode がある (VLAN のポートは LAG で書く) | ADR-0013 |
| `vlan.tagged-all` | dropped | mode `tagged-all` (展開する VLAN が決まらない) | ADR-0032 D2 #24 |
| `vlan.q-in-q` | dropped | mode `q-in-q` | ADR-0032 D2 #24 |
| `vlan.unknown` | dropped | ポートが IR にない VLAN を指す | ADR-0031 D3 |
| `subinterface.parent-not-written` | dropped | サブ IF の親を L1 IF / LAG として書いていない | ADR-0012 |
| `subinterface.q-in-q` | dropped | サブ IF の mode が `q-in-q` | ADR-0032 D6 |
| `subinterface.no-vlan-id` | dropped | サブ IF のタグが補足にも `untagged_vlan` にもない (名前からは読まない) | ADR-0032 D6 |
| `ip.lag-member` | dropped | LAG のメンバーの IF に IP がある | ADR-0011 |
| `ip.secondary` | dropped | 1 つの IF の 2 つ目以降の IPv4 / IPv6 (`role: anycast` なら VTEP の共有アドレスを補足に書くよう案内する) | ADR-0011 D5・ADR-0032 D2 #29 |
| `ip.vip-on-interface` | dropped | IF に付いた `role` が vip / vrrp / hsrp / glbp / carp の IP (VIP は FHRP グループから書く) | ADR-0032 D7 |
| `vrf.rd-format` / `vrf.rt-format` | dropped | RD / RT が `ASN:NN` でも `IP:NN` でもない | ADR-0011 |
| `fhrp.protocol` | dropped | FHRP の protocol が vrrp2 / vrrp3 / hsrp 以外 | ADR-0032 D7 |
| `fhrp.group-id` / `fhrp.priority` | dropped | group_id / priority が mlndl の値域の外 (priority だけ外して書く) | ADR-0032 D7 |
| `fhrp.no-vip` | dropped | FHRP グループに VIP がない | ADR-0032 D7 |
| `fhrp.vip-not-link-local` | dropped | IPv6 の VIP がリンクローカルでない | ADR-0032 D7 |
| `anycast.single` / `anycast.mixed-roles` / `anycast.same-node` | dropped | anycast gateway の 5 条件を満たさない (同じアドレスが 1 つだけ、`role: anycast` でない IP が混じる、同じ機器に 2 つ) | ADR-0032 D7 |
| `anycast.vtep-candidate` | dropped | `role: anycast` の IP が SVI でない IF (ループバックなど) にある。VTEP なら補足に書く | ADR-0032 D7 |
| `l2vpn.type` | dropped | L2VPN の type が vxlan / vxlan-evpn 以外 | ADR-0032 D8 |
| `l2vpn.no-identifier` | dropped | L2VPN に identifier がない | ADR-0032 D8 |
| `l2vpn.interface-termination` | dropped | L2VPN の終端が VLAN でなく IF | ADR-0032 D8 |
| `l2vpn.no-vteps` | dropped | 補足を重ねたあとも L2VNI に `vteps` がない (VTEP は補足で与える) | ADR-0028 |
| `tunnel.encapsulation` | dropped | トンネルの encapsulation を写せない | ADR-0032 D8 |
| `tunnel.hub-spoke` | dropped | 終端の role が hub / spoke | ADR-0032 D8 |
| `tunnel.not-point-to-point` | dropped | `type: virtual` の IF の終端がちょうど 2 つでない | ADR-0032 D8 |
| `tunnel.ipsec-policy` | dropped | `ipsec-tunnel` のトンネル IF に IP がない (ポリシーベースの IPsec) | ADR-0032 D8 |
| `tunnel.no-source` / `tunnel.no-destination` | dropped | 外側の IP から source の L3 IF / 相手を決められない | ADR-0032 D8 |
| `vm.no-host` | dropped | VM に Cluster も Device もない | ADR-0032 D11 |
| `vm.host-out-of-scope` | dropped | VM の載るホストが範囲の外 (VM は `attaches_to` なしで書く) | ADR-0032 D11 |
| `scope.excluded` | out_of_scope | 範囲の選び方に当たらない機器 | ADR-0031 D3 |
| `device.patch-panel` | out_of_scope | IF がなく前面 / 背面のポートだけを持つ機器 (盤)。名前や role では決めない | ADR-0005 D3-2 |
| `scope.skipped` | out_of_scope | 写さない印 (タグかカスタムフィールド) の付いた機器・IF | ADR-0031 D8 |
| `interface.type` | out_of_scope | 無線・セルラー・スタックの IF | ADR-0032 D2 #18 |
| `interface.mgmt-only` | out_of_scope | `mgmt_only` は写さない (IF は写す) | ADR-0032 D2 #14 |
| `interface.virtual-no-ip` | out_of_scope | `type: virtual` の IF で、IP も FHRP も SVI の結び付きもトンネルの終端もない | ADR-0032 D3 |
| `vm.interface-vlan` | out_of_scope | VM の IF の mode / VLAN (VLAN のポートは vSwitch のポートで書く。ADR-0030) | ADR-0032 D11 |
| `vc.stack-cable` | out_of_scope | 畳んだ VC のメンバーどうしを結ぶケーブル | ADR-0032 D5 |
| `vc.collapsed` | transformed | VC を 1 台に畳んだ | ADR-0032 D5 |
| `vc.unfolded` | transformed | `netbox.vc_unfold` の VC を畳まなかった | ADR-0032 D5 |
| `vc.member-rename` | transformed | 畳んだ VC で同じ名前の IF を `<name>-member<vc_position>` にした | ADR-0032 D5 |
| `id.suffixed` | transformed | id が重なったので `-N` を付けた (並行するリンクもこれ) | ADR-0002 D6 の 3 |
| `link.speed-mismatch` | transformed | 両端の速度が食い違うので小さいほうを書いた | ADR-0032 D10 |
| `link.speed-from-port-speed` | transformed | IF の速度がないので回線の終端の `port_speed` を使った | ADR-0032 D10 |
| `circuit.non-provider-box` | transformed | 回線の終端が Region / SiteGroup / Location なので、その名前で箱を作った | ADR-0032 D2 #37 |
| `device.name-from-supplement` | transformed | 名前のない Device に `device_names` の名前を与えた | ADR-0031 D7 |
| `supplement.replaced` | transformed | 生成したエントリを、補足の同じ id のエントリで丸ごと置き換えた | ADR-0031 D7 |
| `vlan.id-suffixed` | transformed | 範囲の中で vid が重なる VLAN の id に Group / Site の slug を付けた | ADR-0032 D4 |
| `subinterface.vlan-id-from-untagged` / `subinterface.vlan-id-from-supplement` | transformed | サブ IF のタグを `untagged_vlan` / 補足から取った | ADR-0032 D6 |
| `svi.bound-by-supplement` | transformed | 補足の `svi_bindings` で IF を VLAN の SVI にした | ADR-0031 D7 |
| `fhrp.vrrp-version` | transformed | vrrp2 / vrrp3 を vrrp にした (版は書かない) | ADR-0032 D7 |
| `fhrp.vip-split` | transformed | IPv4 と IPv6 の VIP を別の `gateway_redundancy` のエントリに分けた | ADR-0032 D7 |
| `anycast.gateway` | transformed | `role: anycast` の IP を anycast gateway にした | ADR-0032 D7 |
| `tunnel.ipip` | transformed | encapsulation `ip-ip` を `ipip` にした | ADR-0032 D8 |
| `vm.no-device` | transformed | VM に Device がないので `attaches_to` を書かず、Cluster を `labels.cluster` に書いた | ADR-0032 D11 |
