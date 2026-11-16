"""阶段 6G：真实页面验证的三层判定工具。

设计目标：把“页面分类 / OCR 关键词验证 / 连续帧稳定性”拆开，避免把
非必要 OCR 关键词缺失误判成页面识别失败；同时保留真实 OCR 失败与页面
未知时的安全停止。

本模块只做离线判定，不发送任何键鼠/总线动作。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from .ocr import TextLine, norm_text


@dataclass(frozen=True)
class PageClassification:
    state: str | None
    score: float
    evidence: tuple[str, ...]
    status: str  # PASS / UNKNOWN
    reason: str


@dataclass(frozen=True)
class KeywordVerification:
    required: tuple[str, ...]
    optional: tuple[str, ...]
    matched_required: tuple[str, ...]
    missing_required: tuple[str, ...]
    matched_optional: tuple[str, ...]
    missing_optional: tuple[str, ...]
    status: str  # PASS / WARN / NO_TEXT
    text_count: int


@dataclass(frozen=True)
class FrameValidation:
    page: PageClassification
    keywords: KeywordVerification
    overall: str  # PASS / PASS_WITH_WARNINGS / FAIL / BLOCKED
    reason: str


@dataclass(frozen=True)
class RecognitionResult:
    """统一页面识别结果（6H）。

    复用 StateGraph / OCR 行 / ROI OCR，不另建感知层。
    ``confidence`` 来自 StateGraph 的命中比例，不填固定值。
    """

    state: str | None
    confidence: float
    evidence: tuple[str, ...]
    warnings: tuple[str, ...]
    recognition_source: tuple[str, ...]
    status: str  # PASS / PASS_WITH_WARNINGS / UNKNOWN / FAIL
    stable_frames: int | None = None
    unknown_reasons: tuple[str, ...] = ()
    frame_id: str | None = None

    def as_dict(self) -> dict:
        return {
            "state": self.state,
            "confidence": round(float(self.confidence), 4),
            "evidence": list(self.evidence),
            "warnings": list(self.warnings),
            "recognition_source": list(self.recognition_source),
            "status": self.status,
            "stable_frames": self.stable_frames,
            "unknown_reasons": list(self.unknown_reasons),
            "frame_id": self.frame_id,
        }


# 设施详情页标题 -> 页面状态；仅用于“标题 ROI 与 StateGraph 交叉验证”。
FACILITY_TITLE_STATE = {
    "技术中心": "facility_tech",
    "工作台": "facility_bullets",
    "制药台": "facility_pharma",
    "防具台": "facility_armor",
}


def recognize_page(
    perception: object,
    lines: Iterable[TextLine] | None,
    *,
    expected_state: str | None = None,
    required_keywords: Sequence[str] = (),
    optional_keywords: Sequence[str] = (),
    title_lines: Iterable[TextLine] | None = None,
    title_roi: str | None = None,
    min_confidence: float = 0.0,
    stable_states: Sequence[str | None] | None = None,
    frame_id: str | None = None,
) -> RecognitionResult:
    """统一识别入口：StateGraph + OCR 关键词 + 可选标题 ROI。

    安全规则：
    * 无 OCR 文本 / StateGraph 未命中 -> UNKNOWN；
    * StateGraph 与标题 ROI 指向不同设施 -> UNKNOWN（证据冲突）；
    * 低置信度（低于 min_confidence）-> UNKNOWN；
    * 关键词缺失只 WARN，不改变页面；
    * 非必要 ROI 缺失只 WARN，不改变 StateGraph 页面。
    """
    lines = list(lines or ())
    state_obj = perception.state_from_lines(lines)
    page = classify_page(state_obj, lines)
    confidence = float(getattr(state_obj, "confidence", 0.0))
    keywords = verify_keywords(lines, required=required_keywords, optional=optional_keywords)
    title_text = "".join(norm_text(ln.text) for ln in (title_lines or ()))
    title_state = next((v for k, v in FACILITY_TITLE_STATE.items()
                        if norm_text(k) in title_text), None)
    sources = ["StateGraph", "OCR"]
    if title_roi or title_text:
        sources.append(f"ROI:{title_roi or 'facility_detail.title'}")
    warnings: list[str] = []
    unknown: list[str] = []
    if keywords.missing_required:
        warnings.append("缺少必要关键词: " + ",".join(keywords.missing_required))
    if keywords.missing_optional:
        warnings.append("缺少可选关键词: " + ",".join(keywords.missing_optional))
    if title_state and not title_text:
        warnings.append("标题 ROI 无文本")
    elif title_roi and not title_text:
        warnings.append(f"标题 ROI 无文本: {title_roi}")
    if page.state and title_state and page.state != title_state:
        unknown.append(f"StateGraph={page.state} 与标题 ROI={title_state} 冲突")
    if page.state is None:
        unknown.append(page.reason or "状态图未命中")
    if page.state and confidence < min_confidence:
        unknown.append(f"置信度低于阈值 {min_confidence}")
    stable_count = None
    if stable_states is not None:
        st = frame_stability(stable_states)
        stable_count = st["frames"] if st["stable"] else 0
        if not st["stable"]:
            warnings.append("连续帧不稳定: " + st["reason"])
    evidence = tuple(page.evidence)
    if title_text:
        evidence += (f"ROI:{title_roi or 'facility_detail.title'}:{title_text}",)
    if unknown:
        return RecognitionResult(
            state=None, confidence=confidence,
            evidence=evidence,
            warnings=tuple(warnings), recognition_source=tuple(sources), status="UNKNOWN",
            stable_frames=stable_count, unknown_reasons=tuple(unknown), frame_id=frame_id,
        )
    if expected_state and page.state != expected_state:
        return RecognitionResult(
            state=page.state, confidence=confidence,
            evidence=evidence, warnings=tuple(warnings),
            recognition_source=tuple(sources), status="FAIL",
            stable_frames=stable_count, unknown_reasons=(f"页面 {page.state} != 期望 {expected_state}",),
            frame_id=frame_id,
        )
    return RecognitionResult(
        state=page.state,
        confidence=confidence,
        evidence=evidence,
        warnings=tuple(warnings),
        recognition_source=tuple(sources),
        status=("PASS_WITH_WARNINGS" if warnings else "PASS"),
        stable_frames=stable_count,
        frame_id=frame_id,
    )



def classify_page(
    state: object,
    lines: Iterable[TextLine] | None = None,
) -> PageClassification:
    """只负责页面分类；不因关键词缺失改变页面状态。

    ``state`` 为 ``Perception.state()`` / ``StateGraph.classify()`` 的返回值，
    需要具备 ``key``、``score``、``evidence`` 属性。
    """
    texts = _texts(lines)
    if not texts:
        return PageClassification(None, 0.0, (), "UNKNOWN", "OCR 无文本")
    key = getattr(state, "key", None)
    if not key:
        return PageClassification(None, float(getattr(state, "score", 0.0)),
                                  tuple(getattr(state, "evidence", ()) or ()),
                                  "UNKNOWN", "状态图未命中任何页面")
    return PageClassification(str(key), float(getattr(state, "score", 0.0)),
                              tuple(str(x) for x in (getattr(state, "evidence", ()) or ())),
                              "PASS", "")


def verify_keywords(
    lines: Iterable[TextLine] | None,
    *,
    required: Sequence[str] = (),
    optional: Sequence[str] = (),
) -> KeywordVerification:
    """独立验证关键词，不参与页面分类。

    缺失关键词返回 ``WARN``（信息读取不足），不返回页面 FAIL；只有完全
    没有 OCR 文本才返回 ``NO_TEXT``，由上层安全停止。
    """
    blob = "".join(norm_text(ln.text) for ln in (lines or ()))
    texts = [norm_text(ln.text) for ln in (lines or ()) if norm_text(ln.text)]
    req = tuple(str(x) for x in required)
    opt = tuple(str(x) for x in optional)
    matched_req = tuple(x for x in req if norm_text(x) in blob)
    missing_req = tuple(x for x in req if norm_text(x) not in blob)
    matched_opt = tuple(x for x in opt if norm_text(x) in blob)
    missing_opt = tuple(x for x in opt if norm_text(x) not in blob)
    if not texts:
        status = "NO_TEXT"
    elif missing_req or missing_opt:
        status = "WARN"
    else:
        status = "PASS"
    return KeywordVerification(
        required=req, optional=opt,
        matched_required=matched_req, missing_required=missing_req,
        matched_optional=matched_opt, missing_optional=missing_opt,
        status=status, text_count=len(texts),
    )


def validate_frame(
    state: object,
    lines: Iterable[TextLine] | None,
    *,
    expected_state: str | None = None,
    required_keywords: Sequence[str] = (),
    optional_keywords: Sequence[str] = (),
) -> FrameValidation:
    """组合三层判定。

    * 页面分类失败/UNKNOWN -> overall=UNKNOWN，调用方应停止；
    * 页面分类与 expected_state 不一致 -> overall=FAIL，调用方应停止；
    * 关键词缺失只提升为 WARN，不改变页面 PASS；
    * 完全无 OCR 文本 -> overall=BLOCKED。
    """
    lines = list(lines or ())
    page = classify_page(state, lines)
    keywords = verify_keywords(lines, required=required_keywords, optional=optional_keywords)
    if keywords.status == "NO_TEXT":
        return FrameValidation(page, keywords, "BLOCKED", "OCR 无文本")
    if page.status != "PASS":
        return FrameValidation(page, keywords, "UNKNOWN", page.reason)
    if expected_state and page.state != expected_state:
        return FrameValidation(page, keywords, "FAIL",
                               f"页面 {page.state!r} != 期望 {expected_state!r}")
    if keywords.status == "WARN":
        return FrameValidation(page, keywords, "PASS_WITH_WARNINGS",
                               "页面分类通过；部分关键词缺失，信息读取标记 UNKNOWN")
    return FrameValidation(page, keywords, "PASS", "")


def frame_stability(states: Sequence[str | None]) -> dict:
    """连续帧稳定性；未知帧会显式标记，不伪装成稳定。"""
    vals = [str(s) if s else None for s in states]
    known = [s for s in vals if s]
    unknown = sum(1 for s in vals if not s)
    stable = bool(vals) and unknown == 0 and len(set(known)) == 1
    return {
        "stable": stable,
        "frames": len(vals),
        "states": vals,
        "unique": sorted(set(known)),
        "unknown_frames": unknown,
        "reason": ("稳定" if stable else
                   ("存在 UNKNOWN 帧" if unknown else "状态发生变化")),
    }


def _texts(lines: Iterable[TextLine] | None) -> list[str]:
    return [norm_text(ln.text) for ln in (lines or ()) if norm_text(ln.text)]
