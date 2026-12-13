"""examples/ の見本: IR → YAML と報告が、置いてある期待値とバイト単位で同じ (ADR-0031 D9)"""

from __future__ import annotations

from pathlib import Path

from mlndl import parse, validate_all

from mlndl_netbox.cli import main

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def test_site_tokyo_matches_expected(tmp_path):
    out, rep = tmp_path / "out.yaml", tmp_path / "report.yaml"
    code = main(["build", str(EXAMPLES / "site-tokyo.ir.json"), "--config", str(EXAMPLES / "site-tokyo.config.yaml"),
                 "-o", str(out), "--report", str(rep)])
    assert code == 0
    assert out.read_text(encoding="utf-8") == (EXAMPLES / "site-tokyo.yaml").read_text(encoding="utf-8")
    assert rep.read_text(encoding="utf-8") == (EXAMPLES / "site-tokyo.report.yaml").read_text(encoding="utf-8")


def test_site_tokyo_is_strictly_valid():
    topo = parse((EXAMPLES / "site-tokyo.yaml").read_text(encoding="utf-8"))
    result = validate_all(topo, strict=True)
    assert result.errors == [] and result.warnings == []


def test_dc_osaka_matches_expected(tmp_path):
    """L2 / L3 と VM の見本 (補足つき)"""
    out, rep = tmp_path / "out.yaml", tmp_path / "report.yaml"
    code = main(["build", str(EXAMPLES / "dc-osaka.ir.json"), "--config", str(EXAMPLES / "dc-osaka.config.yaml"),
                 "--supplement", str(EXAMPLES / "dc-osaka.supplement.yaml"), "-o", str(out), "--report", str(rep)])
    assert code == 0
    assert out.read_text(encoding="utf-8") == (EXAMPLES / "dc-osaka.yaml").read_text(encoding="utf-8")
    assert rep.read_text(encoding="utf-8") == (EXAMPLES / "dc-osaka.report.yaml").read_text(encoding="utf-8")


def test_dc_osaka_is_strictly_valid():
    topo = parse((EXAMPLES / "dc-osaka.yaml").read_text(encoding="utf-8"))
    result = validate_all(topo, strict=True)
    assert result.errors == [] and result.warnings == []


def test_fail_on(tmp_path):
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text("scope: {sites: [tokyo-dc]}\nfail_on: [dropped]\n", encoding="utf-8")
    code = main(["build", str(EXAMPLES / "site-tokyo.ir.json"), "--config", str(cfg),
                 "-o", str(tmp_path / "o.yaml"), "--report", str(tmp_path / "r.yaml")])
    assert code == 1


def test_fatal_writes_no_yaml(tmp_path):
    ir = (EXAMPLES / "site-tokyo.ir.json").read_text(encoding="utf-8").replace('"4.7.6"', '"4.4.0"')
    src = tmp_path / "old.ir.json"
    src.write_text(ir, encoding="utf-8")
    out = tmp_path / "o.yaml"
    code = main(["build", str(src), "-o", str(out), "--report", str(tmp_path / "r.yaml")])
    assert code == 1 and not out.exists()
