"""Layer 3: Result extraction via UIA Text Tree & Anchor-Relative RapidOCR."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

_OCR_ENGINE = None


def _get_ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE

_OVERALL_PATTERNS = [
    re.compile(r"overall\s*score[:\s]*([0-9][0-9,.\s]{1,12})", re.IGNORECASE),
    re.compile(r"benchmark\s*score[:\s]*([0-9][0-9,.\s]{1,12})", re.IGNORECASE),
    re.compile(r"standard\s*overall[:\s]*([0-9][0-9,.\s]{1,12})", re.IGNORECASE),
]

_SUBSCORE_PATTERNS = {
    "gpu_score": re.compile(r"gpu\s*score[:\s]*([0-9][0-9,.]{1,10})", re.IGNORECASE),
    "cpu_score": re.compile(r"cpu\s*score[:\s]*([0-9][0-9,.]{1,10})", re.IGNORECASE),
}


def _parse_number(raw: str) -> Optional[float]:
    cleaned = raw.strip().replace(",", "").replace(" ", "")
    if not cleaned:
        return None
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if 50.0 <= val <= 100000.0:
        return val
    return None


def ocr_image_texts(image_path: Path) -> List[str]:
    """Run RapidOCR on an image file and return ordered text lines."""
    if not image_path.exists():
        return []
    try:
        engine = _get_ocr_engine()
        result, _ = engine(str(image_path))
        if not result:
            return []
        return [str(item[1]).strip() for item in result if len(item) >= 2 and str(item[1]).strip()]
    except Exception:
        return []


def ocr_detect_boxes(image_bgr) -> List[Tuple[int, int, str, float]]:
    """Run RapidOCR on a BGR numpy array and return [(cx, cy, text, conf), ...]."""
    if image_bgr is None:
        return []
    try:
        engine = _get_ocr_engine()
        result, _ = engine(image_bgr)
        if not result:
            return []
        boxes: List[Tuple[int, int, str, float]] = []
        for item in result:
            if len(item) < 3:
                continue
            box, text, conf = item[0], str(item[1]).strip(), float(item[2])
            if not text:
                continue
            xs = [pt[0] for pt in box]
            ys = [pt[1] for pt in box]
            boxes.append((int(sum(xs) / len(xs)), int(sum(ys) / len(ys)), text, conf))
        return boxes
    except Exception:
        return []


def ocr_find_text_center(
    image_bgr,
    target_texts: Iterable[str],
) -> Optional[Tuple[int, int, str, float]]:
    """Run RapidOCR on a BGR numpy array and return (cx, cy, matched_text, conf) for best match."""
    if image_bgr is None:
        return None
    targets = [t.strip().lower() for t in target_texts if t and t.strip()]
    if not targets:
        return None
    try:
        engine = _get_ocr_engine()
        result, _ = engine(image_bgr)
        if not result:
            return None

        best_exact: Optional[Tuple[int, int, str, float]] = None
        best_sub: Optional[Tuple[int, int, str, float]] = None
        for item in result:
            if len(item) < 3:
                continue
            box, text, conf = item[0], str(item[1]).strip(), float(item[2])
            low = text.lower()
            xs = [pt[0] for pt in box]
            ys = [pt[1] for pt in box]
            cx = int(sum(xs) / len(xs))
            cy = int(sum(ys) / len(ys))

            for t in targets:
                if low == t:
                    if best_exact is None or conf > best_exact[3]:
                        best_exact = (cx, cy, text, conf)
                elif t in low:
                    if best_sub is None or conf > best_sub[3]:
                        best_sub = (cx, cy, text, conf)

        return best_exact or best_sub
    except Exception:
        return None


def extract_pugetbench_scores(texts: List[str]) -> Dict[str, Any]:
    """Extract Overall Score (and optional subscores) from UIA or OCR text lines."""
    joined = "\n".join(texts)
    overall: Optional[float] = None

    # 1. Direct line / joined regex match
    for pat in _OVERALL_PATTERNS:
        m = pat.search(joined)
        if m:
            val = _parse_number(m.group(1))
            if val is not None:
                overall = val
                break

    # 2. Anchor-adjacent line fallback (e.g. "Overall Score" followed on next line by "14820")
    if overall is None:
        for idx, line in enumerate(texts):
            low = line.lower()
            if ("overall" in low or "benchmark" in low) and "score" in low:
                for offset in (1, 2):
                    if idx + offset < len(texts):
                        cand = texts[idx + offset].strip()
                        if "%" in cand:
                            continue
                        val = _parse_number(cand)
                        if val is not None:
                            overall = val
                            break
                if overall is not None:
                    break

    subscores: Dict[str, float] = {}
    for key, pat in _SUBSCORE_PATTERNS.items():
        m = pat.search(joined)
        if m:
            val = _parse_number(m.group(1))
            if val is not None:
                subscores[key] = val

    return {
        "overall_score": overall,
        "subscores": subscores,
    }
