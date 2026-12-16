# -*- coding: utf-8 -*-
"""资金追踪分析系统（DuckDB 存储 + FastAPI 后端 + G6 图谱前端）"""

import os as _os
import sys as _sys

# openpyxl switches its XML reader and writer to lxml whenever lxml is installed. The knowledge base needs lxml
# (python-docx), but the product's spreadsheet reading and writing must stay on the standard-library path it has
# always used: with lxml, openpyxl writes cells (for example a formula's empty cached result) differently. Its own
# switch is read once, when openpyxl.xml is first imported, so it is set here, before any application module can
# import openpyxl, and checked in case something imported openpyxl first.
_os.environ["OPENPYXL_LXML"] = "False"
if getattr(_sys.modules.get("openpyxl.xml"), "LXML", False):
    raise RuntimeError("openpyxl was imported with lxml before the application set OPENPYXL_LXML")
