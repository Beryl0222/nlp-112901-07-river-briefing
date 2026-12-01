"""命令行入口：日常接收新简报后生成交接卡。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import run_pipeline


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="把站点简报综合成冻情值守交接卡（JSON + Markdown）",
    )
    parser.add_argument("package", type=Path, help="来件包路径，如 materials/inbox.json")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown",
                        help="输出格式，默认 Markdown 交接卡")
    parser.add_argument("--output", type=Path, help="输出文件；缺省打印到标准输出")
    args = parser.parse_args(argv)

    package = json.loads(args.package.read_text(encoding="utf-8"))
    records = package["records"]
    result = run_pipeline(records)
    if args.format == "json":
        rendered = json.dumps(result["payload"], ensure_ascii=False, indent=2)
    else:
        rendered = result["markdown"]
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
        print(f"已写出 {args.output}", file=sys.stderr)
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
