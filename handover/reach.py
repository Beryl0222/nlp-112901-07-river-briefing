"""河段名册解析与同名简称消歧。

规则来自资料包中的 `site` 名册（如 r01）：
* 相邻站可共同观察同一段河面（桦桥与北岸站 → 丁字口区段）；
* 同名简称可能指两条支流（东支新桥、西支新桥之间无共同河段），
  称呼相同不能并段；
* 提供方 namespace 决定无修饰简称的默认指向。
"""

from __future__ import annotations

import re
from typing import Optional

from .model import Location, Reach

_BANK_RE = re.compile(r"(东|西|南|北)岸")
_POSITION_RE = re.compile(r"(上游|下游|桥下|桥上|河面|河口)")
_QUALIFIER_RE = re.compile(r"(东支|西支|东支流|西支流)")


class ReachRegistry:
    """名册驱动的河段解析器；名册缺失时退化为保守的未知河段。"""

    def __init__(self, records: Optional[list[dict]] = None):
        self.reaches: dict[str, Reach] = {}
        self._alias: dict[str, list[str]] = {}
        self._ns_default: dict[str, str] = {}
        if records:
            for record in records:
                if record.get("kind") == "site":
                    self._load_roster(record)
        self._ensure_fallback()

    def _load_roster(self, record: dict) -> None:
        text = record["text"]
        # 名册句子：“桦桥与北岸站相邻，共同观察丁字口区段。”
        joint = re.search(r"([一-龥、]+)相邻，共同观察([一-龥]+区段)", text)
        if joint:
            sites = [site for site in re.split(r"与|、", joint.group(1)) if site]
            label = joint.group(2)
            reach_id = f"reach:{label}"
            core = label.replace("区段", "")
            names = frozenset({label, core, *sites})
            reach = Reach(
                reach_id=reach_id,
                label=label,
                names=names,
                namespaces=frozenset({"north", "basin"}),
                note=record["text"],
            )
            self.reaches[reach_id] = reach
            for name in names:
                self._alias.setdefault(name, []).append(reach_id)
            for site in sites:
                self._alias.setdefault(site, [])
                if reach_id not in self._alias[site]:
                    self._alias[site].append(reach_id)
            for ns in ("north",):
                self._ns_default[ns] = reach_id
        # 名册句子：“东支流的新桥和西支流的新桥不同，之间无共同河段。”
        if re.search(r"东支流的新桥和西支流的新桥不同", text):
            for branch, ns in (("东支流", "east"), ("西支流", "west")):
                short = branch[0] + "支"
                label = f"{short}新桥"
                reach_id = f"reach:{short}-新桥"
                names = frozenset({branch, short, f"{short}新桥", f"{branch}新桥", "新桥"})
                reach = Reach(
                    reach_id=reach_id,
                    label=label,
                    names=names,
                    namespaces=frozenset({ns}),
                    note="东西支流同名新桥，无共同河段",
                )
                self.reaches[reach_id] = reach
                for name in names:
                    self._alias.setdefault(name, [])
                    if reach_id not in self._alias[name]:
                        self._alias[name].append(reach_id)
                self._ns_default[ns] = reach_id

    def _ensure_fallback(self) -> None:
        if "reach:unknown" not in self.reaches:
            self.reaches["reach:unknown"] = Reach(
                reach_id="reach:unknown",
                label="未登记河段",
                names=frozenset(),
                namespaces=frozenset(),
                note="名册中没有该称呼，禁止按同名并段",
            )

    def resolve(self, text: str, namespace: str) -> Optional[Location]:
        """从分句中解析河段；没有任何河段称呼时返回 None。"""
        bank_match = _BANK_RE.search(text)
        pos_match = _POSITION_RE.search(text)
        bank = bank_match.group(0) if bank_match else None
        position = pos_match.group(1) if pos_match else None

        qualifier = _QUALIFIER_RE.search(text)
        candidates: list[str] = []
        raw = ""
        if qualifier:
            q = qualifier.group(1)
            raw = q
            q_short = q[0] + "支"
            for reach_id, reach in self.reaches.items():
                if q in reach.names or q_short in reach.names:
                    candidates.append(reach_id)
        elif "丁字口" in text:
            raw = "丁字口"
            candidates = [rid for rid in self.reaches if "丁字口" in self.reaches[rid].names]
        elif "新桥" in text:
            raw = "新桥"
            candidates = list(self._alias.get("新桥", []))
            if namespace in self._ns_default:
                default_id = self._ns_default[namespace]
                candidates = [default_id] + [rid for rid in candidates if rid != default_id]
        else:
            # 站点名（桦桥/北岸站等）落到名册对应河段
            for name, ids in self._alias.items():
                if name and name in text:
                    raw = name
                    candidates.extend(ids)
        if not candidates and namespace in self._ns_default:
            # 更正句可能只写岸别不写河名（如“东岸灯光反射”），
            # 用提供方的默认河段兜底，保证同岸比对能命中。
            candidates = [self._ns_default[namespace]]
            raw = raw or f"{namespace} 默认河段"
        if not candidates:
            if not (bank or position):
                return None
            candidates = ["reach:unknown"]
            raw = raw or "未登记称呼"
        reach_id = candidates[0]
        reach = self.reaches.get(reach_id, self.reaches["reach:unknown"])
        return Location(
            reach_id=reach.reach_id,
            reach_label=reach.label,
            bank=bank,
            position=position,
            raw=raw,
        )

    def contains(self, outer_id: Optional[str], inner_id: Optional[str]) -> bool:
        """河段范围包含判断：同一河段才视为覆盖；不同支流永不互含。"""
        if not outer_id or not inner_id:
            return False
        if outer_id == inner_id:
            return True
        if "unknown" in (outer_id, inner_id):
            return False
        return False

    def bank_scope(self, location: Optional[Location]) -> str:
        """岸别范围键，用于“更正只否定一岸”时的精细比对。

        部位（下游/桥下）不进键：更正句往往不重复部位，按河段+岸别
        才能正确命中“原东岸见浮冰”这类被更正的观测。
        """
        if location is None:
            return "no-location"
        return f"{location.reach_id}|{location.bank or '全河段'}"
