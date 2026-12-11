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
| `scope.excluded` | out_of_scope | 範囲の選び方に当たらない機器 | ADR-0031 D3 |
| `device.patch-panel` | out_of_scope | IF がなく前面 / 背面のポートだけを持つ機器 (盤)。名前や role では決めない | ADR-0005 D3-2 |
| `scope.skipped` | out_of_scope | 写さない印 (タグかカスタムフィールド) の付いた機器・IF | ADR-0031 D8 |
| `interface.type` | out_of_scope | 無線・セルラー・スタックの IF | ADR-0032 D2 #18 |
| `interface.mgmt-only` | out_of_scope | `mgmt_only` は写さない (IF は写す) | ADR-0032 D2 #14 |
| `interface.layer3-pending` | out_of_scope | `type: virtual` の IF。L3 の写像は実装 2 で足す (それまでの仮のコード) | ADR-0032 D3 |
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
