"""离线评测：本地栈 + 数据集 + 指标 + runner。

导入本包时先兜住 LLM_API_KEY：配置里有 \ 插值，
离线评测不需要真实 key，但 import app.conf 时会被解析。
"""

import os

os.environ.setdefault("LLM_API_KEY", "local-eval")
