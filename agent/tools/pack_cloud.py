#!/usr/bin/env python3
"""一键打包上云脚本：生成精简的 zip 归档包供上传到 AMD 云端 Jupyter Notebook。

排除项：
  - .git / .github / .idea / .vscode
  - __pycache__ / *.pyc / .pytest_cache
  - runs / outputs / .Xil / *.log / *.jou / *.pb
  - standard_data（题集无需上传，评测时通过 HTTP POST /v1/solve 单题分发）
  - .env（避免泄漏本地密钥）

用法：
  python tools/pack_cloud.py
生成产物：
  ../agent_cloud_deploy.zip（位于项目根目录）
"""

import os
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
AGENT_DIR = HERE.parent
ROOT_DIR = AGENT_DIR.parent
ZIP_OUT = ROOT_DIR / "agent_cloud_deploy.zip"

EXCLUDE_DIRS = {
    ".git", ".github", ".idea", ".vscode",
    "__pycache__", ".pytest_cache",
    "runs", "outputs", ".Xil",
}

EXCLUDE_EXTS = {
    ".pyc", ".pyo", ".log", ".jou", ".pb", ".zip", ".tar.gz",
}

EXCLUDE_FILES = {
    ".env", ".DS_Store",
}


def should_include(rel_path: Path) -> bool:
    for part in rel_path.parts:
        if part in EXCLUDE_DIRS:
            return False
    if rel_path.name in EXCLUDE_FILES:
        return False
    if rel_path.suffix.lower() in EXCLUDE_EXTS:
        return False
    return True


def main():
    print(f"=== 开始打包上云方案: {AGENT_DIR} -> {ZIP_OUT} ===")
    total_files = 0
    total_bytes = 0

    with zipfile.ZipFile(ZIP_OUT, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(AGENT_DIR):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for file in files:
                full_path = Path(root) / file
                rel_path = full_path.relative_to(AGENT_DIR)
                if should_include(rel_path):
                    # 归档内以 agent/ 开头
                    arc_name = Path("agent") / rel_path
                    zf.write(full_path, arc_name)
                    total_files += 1
                    total_bytes += full_path.stat().st_size

    mb = round(total_bytes / (1024 * 1024), 2)
    zip_mb = round(ZIP_OUT.stat().st_size / (1024 * 1024), 2)
    print(f"打包完成！共收录 {total_files} 个文件，原始大小 {mb} MB，压缩包大小 {zip_mb} MB")
    print(f"产物路径: {ZIP_OUT}")
    print("\n你可以直接把该 zip 文件拖拽上传至 AMD Radeon Cloud Jupyter 界面并执行解压。")


if __name__ == "__main__":
    main()
