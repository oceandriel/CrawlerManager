"""全局路径与运行参数，所有目录在启动时自动创建。"""

import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
CRAWLER_DIR = os.path.join(BASE_DIR, "crawlers")
LOG_DIR = os.path.join(BASE_DIR, "logs")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
STATIC_DIR = os.path.join(BASE_DIR, "static")
DB_PATH = os.path.join(DATA_DIR, "manager.db")

HOST = os.environ.get("CM_HOST", "0.0.0.0")
PORT = int(os.environ.get("CM_PORT") or 8000)

MAX_UPLOAD_BYTES = 2 * 1024 * 1024
LOG_TAIL_BYTES = 128 * 1024


def ensure_dirs():
    for path in (DATA_DIR, CRAWLER_DIR, LOG_DIR, OUTPUT_DIR):
        os.makedirs(path, exist_ok=True)
