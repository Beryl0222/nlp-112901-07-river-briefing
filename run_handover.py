#!/usr/bin/env python3
"""隔离模式（python -I）下的安全启动器。

`python -I -m handover` 不会把当前目录加入 sys.path，因此提供这个薄启动器：
它只把本文件所在目录显式加入搜索路径，再调用标准库实现的 CLI，
保证在 -I 模式下来件目录里的同名模块（如 json.py）无法被导入。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from handover.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
