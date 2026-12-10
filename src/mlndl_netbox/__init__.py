"""mlndl-netbox — NetBox から MLNDL のトポロジーを作るアダプター

契約は mlndl の ADR-0031、写像は ADR-0032 (informative)。

    from mlndl_netbox import NetBoxIR, AdapterConfig, transform
    topology, report = transform(NetBoxIR.model_validate_json(text), None, AdapterConfig())
"""

from .config import AdapterConfig, load_config
from .ir import IR_SCHEMA, NetBoxIR
from .output import dump_topology
from .report import REPORT_SCHEMA, Report, ReportItem
from .supplement import SUPPLEMENT_VERSION, Supplement, load_supplements
from .transform import transform

__version__ = "0.1.0"

__all__ = [
    "AdapterConfig",
    "IR_SCHEMA",
    "NetBoxIR",
    "REPORT_SCHEMA",
    "Report",
    "ReportItem",
    "SUPPLEMENT_VERSION",
    "Supplement",
    "dump_topology",
    "load_config",
    "load_supplements",
    "transform",
]
