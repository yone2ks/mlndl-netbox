"""CLI (ADR-0031 D4)。取り出し (extract) と変換 (build) を別のサブコマンドにする

    mlndl-netbox extract --url https://netbox.example.com --config adapter.yaml -o ir.json
        トークンは環境変数 NETBOX_TOKEN から読む (コマンドラインに書かない)
    mlndl-netbox build ir.json --supplement extra.yaml --config adapter.yaml -o topology.yaml --report report.yaml

終了コード: fatal があれば 1。設定の fail_on に書いた語が 1 件でもあれば 1。それ以外は 0。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .config import load_config
from .ir import NetBoxIR
from .output import dump_topology
from .report import Report
from .supplement import load_supplements
from .transform import transform


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mlndl-netbox", description="NetBox から MLNDL のトポロジーを作る")
    sub = parser.add_subparsers(dest="command", required=True)

    ex = sub.add_parser("extract", help="NetBox から取り出して IR の JSON を書く")
    ex.add_argument("--url", required=True, help="NetBox の URL")
    ex.add_argument("--token-env", default="NETBOX_TOKEN", help="トークンを読む環境変数 (既定 NETBOX_TOKEN)")
    ex.add_argument("--config", help="アダプターの設定 (YAML)。scope で取り出す範囲を絞る")
    ex.add_argument("-o", "--output", required=True, help="IR の JSON を書くファイル")

    bd = sub.add_parser("build", help="IR と補足と設定から MLNDL の YAML を作る")
    bd.add_argument("ir", help="IR の JSON")
    bd.add_argument("--supplement", action="append", default=[], help="補足 YAML (何度でも書ける)")
    bd.add_argument("--config", help="アダプターの設定 (YAML)")
    bd.add_argument("-o", "--output", help="トポロジーの YAML を書くファイル (省略すると標準出力)")
    bd.add_argument("--report", help="報告の YAML を書くファイル (省略すると標準エラーに要約)")

    args = parser.parse_args(argv)
    if args.command == "extract":
        return _extract(args)
    return _build(args)


def _extract(args: argparse.Namespace) -> int:
    from .extract import NetBoxClient, extract

    token = os.environ.get(args.token_env)
    if not token:
        print(f"環境変数 {args.token_env} にトークンがありません", file=sys.stderr)
        return 2
    config = load_config(args.config)
    ir = extract(NetBoxClient(args.url, token).fetch, config.scope)
    Path(args.output).write_text(json.dumps(ir, ensure_ascii=False, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return 0


def _build(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    ir = NetBoxIR.model_validate_json(Path(args.ir).read_text(encoding="utf-8"))
    pre = Report()
    supplement = load_supplements(args.supplement, pre)
    if pre.has_fatal:
        topology, report = None, pre
    else:
        topology, report = transform(ir, supplement, config)
        report.items[:0] = pre.items

    shown = set(config.report_show) | {"fatal"}
    if args.report:
        Path(args.report).write_text(report.to_yaml(shown), encoding="utf-8")
    else:
        _summary(report, shown)

    if topology is not None:
        text = dump_topology(topology)
        if args.output:
            Path(args.output).write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)

    fail_on = set(config.fail_on) | {"fatal"}
    counts = report.counts()
    return 1 if any(counts[s] for s in fail_on) else 0


def _summary(report: Report, shown: set[str]) -> None:
    counts = report.counts()
    print("報告: " + ", ".join(f"{k} {v}" for k, v in counts.items()), file=sys.stderr)
    for item in report.sorted_items():
        if item.severity in shown:
            print(f"  [{item.severity}] {item.code}: {item.message}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
