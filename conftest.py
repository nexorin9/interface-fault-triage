"""pytest 引导：把 ``src`` 挂到 sys.path。

产品是 src 布局（``src/fault_triage``），没有安装时也能直接跑测试与 CLI：
``PYTHONPATH=src python -m fault_triage …``。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
