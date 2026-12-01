"""冻情巡视、预报与会商交班工具。

数据流：来件包 → 名册消歧 → 语句抽取（对象/时间/河段/引用/否定/条件）
→ 证据综合（更正、去重、盯守分组、合并会商、矛盾辨析）→ 人工会商输出。
"""

from .extract import extract_all
from .reach import ReachRegistry
from .report import build_payload, render_markdown
from .synthesis import synthesize

__all__ = [
    "ReachRegistry",
    "extract_all",
    "synthesize",
    "build_payload",
    "render_markdown",
    "run_pipeline",
]


def run_pipeline(records: list[dict]) -> dict:
    """对一份来件记录执行完整流水线，返回 payload 与 Markdown。"""
    registry = ReachRegistry(records)
    extracted = extract_all(records, registry)
    synthesized = synthesize(records, registry, extracted)
    payload = build_payload(records, registry, synthesized)
    markdown = render_markdown(records, registry, synthesized)
    return {"payload": payload, "markdown": markdown, "registry": registry,
            "synthesized": synthesized}
