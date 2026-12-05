"""整套夹具共用单一 CORKFLOAT_DB，避免各测试模块互相改环境导致随机序失败。"""
from __future__ import annotations

import os
import tempfile

_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp.close()
os.environ["CORKFLOAT_DB"] = _tmp.name
