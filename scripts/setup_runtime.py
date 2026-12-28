#!/usr/bin/env python3
"""Create an isolated media runtime with optional face scanning; do not alter system Python."""
import argparse
import subprocess
import sys
from pathlib import Path
from media_common import SKILL, tool
from platform_support import runtime_python


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--path', type=Path, default=Path.home() / '.cache/two-alex-video/runtime')
    p.add_argument('--visual', action='store_true', help='Also install local face-scan dependencies')
    args = p.parse_args()
    uv = tool('uv')
    runtime = args.path.expanduser().resolve()
    python = runtime_python(runtime)
    if runtime.exists() and (not runtime.is_dir() or (any(runtime.iterdir()) and
            (not (runtime/'pyvenv.cfg').is_file() or not python.is_file()))):
        p.error('目标不是可用的独立虚拟环境，请用 --path 指定新的空目录')
    if sys.version_info < (3,11):
        p.error('请使用 Python 3.11 或以上运行，推荐 3.12')
    if not python.is_file():
        subprocess.run([uv, 'venv', '--python', sys.executable, str(runtime)], check=True)
    subprocess.run([str(python),'-c','import sys; sys.exit(0 if sys.prefix != sys.base_prefix and sys.version_info >= (3,11) else "Use a Python 3.11+ venv")'],check=True)
    subprocess.run([uv, 'pip', 'install', '--python', str(python), '-r',
                    str(SKILL / ('requirements-visual.txt' if args.visual else 'requirements.txt'))], check=True)
    subprocess.run([str(python), '-c', 'import numpy; from PIL import Image, ImageFont; print("Pillow and numpy ready")'], check=True)
    if args.visual:
        subprocess.run([str(python), '-c', 'import cv2,numpy; assert hasattr(cv2,"FaceDetectorYN"); print("Face scanner ready",cv2.__version__)'], check=True)
    print(str(python))


if __name__ == '__main__':
    from platform_support import cli_errors
    cli_errors()
    main()
