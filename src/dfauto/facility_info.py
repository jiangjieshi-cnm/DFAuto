"""阶段 6H：设施详情页只读信息识别。

只做 OCR 文本到字段的保守解析：
* 标题/等级可以从真实技术中心截图可靠读取；
* 槽位/生产状态/材料/剩余时间只有出现**明确标签**时才返回数值；
* 产品图标识别尚未实现，产品名一律 UNKNOWN；
* 不使用默认值、历史经验或推测填充。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from .ocr import TextLine, norm_text

FACILITY_NAMES = ("技术中心", "工作台", "制药台", "防具台", "仓库", "指挥中心",
                  "训练中心", "靶场", "潜水中心", "收藏室", "洗消舱")
LEVEL_RE = re.compile(r"Lv\.?\s*\d+(?:\s*[（(]满级[)）])?", re.IGNORECASE)
SLOT_RE = re.compile(r"(?:槽位|生产位)\s*[:：]?\s*(\d+)\s*/\s*(\d+)")
MATERIAL_RE = re.compile(r"材料\s*[:：]\s*([0-9]+(?:\s*[/／]\s*[0-9]+)?)")
REMAIN_RE = re.compile(r"(?:剩余|生产时间)\s*[:：]?\s*(\d{1,2}:\d{2}(?::\d{2})?)")


@dataclass
class FacilityInfo:
    facility_name: str = "UNKNOWN"
    facility_level: str = "UNKNOWN"
    production_slots: str = "UNKNOWN"
    production_status: str = "UNKNOWN"
    material_quantities: str = "UNKNOWN"
    remaining_time: str = "UNKNOWN"
    product_names: str = "UNKNOWN"
    unknown_fields: list[str] = field(default_factory=list)
    product_grid_visible: bool | None = None
    evidence: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "facility_name": self.facility_name,
            "facility_level": self.facility_level,
            "production_slots": self.production_slots,
            "production_status": self.production_status,
            "material_quantities": self.material_quantities,
            "remaining_time": self.remaining_time,
            "product_names": self.product_names,
            "unknown_fields": list(self.unknown_fields),
            "product_grid_visible": self.product_grid_visible,
            "evidence": list(self.evidence),
        }


def read_facility_info(
    lines: Iterable[TextLine] | None,
    *,
    title_lines: Iterable[TextLine] | None = None,
    product_grid_visible: bool | None = None,
) -> FacilityInfo:
    lines = list(lines or ())
    title_lines = list(title_lines or ())
    texts = [str(ln.text) for ln in lines]
    title_text = "".join(str(ln.text) for ln in title_lines)
    blob = "".join(norm_text(t) for t in texts)
    info = FacilityInfo()
    info.product_grid_visible = product_grid_visible
    info.evidence = [f"title_roi:{title_text}"] if title_text else []
    info.evidence += [f"ocr:{t}" for t in texts[:20]]

    # 名称：优先标题 ROI；其次只接受明确的设施名。
    if title_text:
        for name in FACILITY_NAMES:
            if norm_text(name) in norm_text(title_text):
                info.facility_name = name
                break
    if info.facility_name == "UNKNOWN":
        for name in FACILITY_NAMES:
            if norm_text(name) in blob:
                info.facility_name = name
                break

    level = LEVEL_RE.search(title_text) or LEVEL_RE.search("".join(texts))
    if level:
        info.facility_level = level.group(0).replace(" ", "")

    slot = SLOT_RE.search(blob)
    if slot:
        info.production_slots = f"{slot.group(1)}/{slot.group(2)}"

    for status in ("空闲中", "生产中", "已完成", "已领取"):
        if norm_text(status) in blob:
            info.production_status = status
            break

    material = MATERIAL_RE.search("".join(texts))
    if material:
        info.material_quantities = material.group(1).replace(" ", "")

    remain = REMAIN_RE.search("".join(texts))
    if remain:
        info.remaining_time = remain.group(1)

    # 产品图标识别未实现：即使看到网格，也不编造名称。
    info.product_names = "UNKNOWN"
    for field_name in ("facility_name", "facility_level", "production_slots",
                       "production_status", "material_quantities", "remaining_time",
                       "product_names"):
        if getattr(info, field_name) == "UNKNOWN" and field_name not in info.unknown_fields:
            info.unknown_fields.append(field_name)
    return info
