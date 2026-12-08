"""仓库内路径常量（与 cwd 无关）。"""

from __future__ import annotations

from pathlib import Path

# .../dev_hub/src/hub/paths.py → parents[0]=hub, [1]=src, [2]=dev_hub
PKG_DIR = Path(__file__).resolve().parent
SRC_DIR = PKG_DIR.parent
PROJECT_DIR = SRC_DIR.parent
REPO_ROOT = PROJECT_DIR.parent

CONFIG_DIR = PROJECT_DIR / "config"
LOG_DIR = REPO_ROOT / "logs" / "dev_hub"

DEFAULT_CONFIG_CANDIDATES = (
    CONFIG_DIR / "local.json",
    PROJECT_DIR / "config.json",  # 兼容旧路径
    CONFIG_DIR / "example.json",
)
