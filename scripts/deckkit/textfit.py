"""Text measurement, wrapping and font discovery (no external service required).

The runtime image is not guaranteed to ship LibreOffice or a specific font set,
so every measurement here degrades gracefully:
  * exact  -> PIL FreeType measurement with a real font file
  * approx -> per-character width heuristic (CJK = 1.0em, ASCII = 0.55em)
Every function returns a dict; nothing raises on a missing font.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

CJK_RANGES = [
    (0x2E80, 0x9FFF), (0xF900, 0xFAFF), (0xFE30, 0xFE4F),
    (0xFF00, 0xFFEF), (0x20000, 0x2FA1F),
]


def is_cjk(ch: str) -> bool:
    o = ord(ch)
    return any(lo <= o <= hi for lo, hi in CJK_RANGES)


def tokenize(text: str):
    """Split into wrap units: Latin words stay whole, CJK chars are individual."""
    units, buf = [], ""
    for ch in text:
        if is_cjk(ch):
            if buf:
                units.append(buf)
                buf = ""
            units.append(ch)
        elif ch in " \u3000\t":
            if buf:
                units.append(buf)
                buf = ""
            units.append(ch)
        else:
            buf += ch
    if buf:
        units.append(buf)
    return units


# ---------------------------------------------------------------- font lookup
_FONT_DIRS = [
    "/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.fonts"),
    os.path.expanduser("~/.local/share/fonts"), "/usr/share/fonts/truetype",
    "C:/Windows/Fonts", "/Library/Fonts", os.path.expanduser("~/Library/Fonts"),
]

# (candidate file-name fragments, logical family name)
FONT_CANDIDATES = [
    (["NotoSansCJK", "NotoSansCJKsc", "SourceHanSansSC", "SourceHanSans"], "Noto Sans CJK SC"),
    (["msyh", "msyhbd"], "Microsoft YaHei"),
    (["SimHei", "simhei"], "SimHei"),
    (["PingFang", "pingfang"], "PingFang SC"),
    (["wqy-microhei", "wqy-microhei.ttc", "DroidSansFallback"], "WenQuanYi Micro Hei"),
    (["DejaVuSans.ttf"], "DejaVu Sans"),
    (["LiberationSans-Regular"], "Liberation Sans"),
    (["Arial.ttf", "arial.ttf"], "Arial"),
    (["Helvetica", "helvetica"], "Helvetica"),
]

_font_cache: dict[str, str | None] = {}
_pil_font_cache: dict[tuple, object] = {}


def _iter_font_files():
    seen = set()
    for d in _FONT_DIRS:
        root = Path(d)
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if p.suffix.lower() in (".ttf", ".otf", ".ttc") and p not in seen:
                seen.add(p)
                yield p


def find_font_file(family_hint: str | None = None) -> str | None:
    """Return a usable font file path, preferring the requested family."""
    key = (family_hint or "").lower()
    if key in _font_cache:
        return _font_cache[key]
    files = list(_iter_font_files())
    # 1) explicit family match on file name
    if family_hint:
        fam = family_hint.lower().replace(" ", "")
        for f in files:
            if fam and fam in f.name.lower().replace(" ", ""):
                _font_cache[key] = str(f)
                return str(f)
    # 2) ranked candidates
    for frags, _fam in FONT_CANDIDATES:
        for f in files:
            low = f.name.lower()
            if any(fr.lower() in low for fr in frags):
                _font_cache[key] = str(f)
                return str(f)
    # 3) any font that claims CJK support, else any font at all
    for f in files:
        if "cjk" in f.name.lower() or "hei" in f.name.lower() or "song" in f.name.lower():
            _font_cache[key] = str(f)
            return str(f)
    if files:
        _font_cache[key] = str(files[0])
        return str(files[0])
    _font_cache[key] = None
    return None


def pick_deck_font(paper_has_cjk: bool, template_font: str | None = None) -> str:
    """Choose a font family that (a) honours the template, (b) exists locally."""
    preferred = []
    if template_font:
        preferred.append(template_font)
    preferred += ["Noto Sans CJK SC", "Microsoft YaHei", "Source Han Sans SC",
                  "WenQuanYi Micro Hei", "Arial", "DejaVu Sans"]
    for fam in preferred:
        if find_font_file(fam):
            return fam
    return template_font or "Arial"


def system_font_families() -> list[str]:
    fams = set()
    for frag, fam in FONT_CANDIDATES:
        if find_font_file(fam):
            fams.add(fam)
    return sorted(fams)


def _pil_font(size_pt: float, family: str | None):
    try:
        from PIL import ImageFont  # noqa: WPS433
    except Exception:
        return None
    path = find_font_file(family)
    if not path:
        return None
    key = (path, round(size_pt, 1))
    if key in _pil_font_cache:
        return _pil_font_cache[key]
    try:
        f = ImageFont.truetype(path, max(6, int(round(size_pt * 96 / 72))))
    except Exception:
        f = None
    _pil_font_cache[key] = f
    return f


def text_width_pt(text: str, size_pt: float, family: str | None = None) -> float:
    """Width in points (1 pt = 1/72 inch)."""
    f = _pil_font(size_pt, family)
    if f is not None:
        try:
            return f.getlength(text) * 72.0 / 96.0
        except Exception:
            pass
    w = 0.0
    for ch in text:
        if is_cjk(ch):
            w += 1.0
        elif ch in "iljI.,:;'|!":
            w += 0.30
        elif ch in "mwMW@":
            w += 0.85
        elif ch.isupper():
            w += 0.66
        else:
            w += 0.53
    return w * size_pt


def wrap_lines(text: str, size_pt: float, width_pt: float, family: str | None = None) -> list[str]:
    """Greedy wrap that keeps Latin words intact and may break between CJK chars."""
    text = (text or "").strip()
    if not text:
        return [""]
    units = tokenize(text)
    lines, cur = [], ""
    for u in units:
        cand = cur + u
        if cur and text_width_pt(cand, size_pt, family) > width_pt:
            lines.append(cur.rstrip())
            cur = "" if u == " " else u
        else:
            cur = cand
    if cur.strip() or not lines:
        lines.append(cur.rstrip())
    return lines


def measure_block(text: str, size_pt: float, width_pt: float, family: str | None = None,
                  line_spacing: float = 1.18) -> dict:
    lines = wrap_lines(text, size_pt, width_pt, family)
    height = len(lines) * size_pt * line_spacing
    return {"lines": lines, "line_count": len(lines), "height_pt": height,
            "width_pt": width_pt}


def fit_font_size(text: str, width_pt: float, height_pt: float, max_pt: float,
                  min_pt: float, family: str | None = None,
                  line_spacing: float = 1.18) -> tuple[float, dict]:
    """Largest font size in [min_pt, max_pt] whose wrapped text fits the box."""
    size = max_pt
    while size >= min_pt:
        m = measure_block(text, size, width_pt, family, line_spacing)
        if m["height_pt"] <= height_pt:
            return size, m
        size -= 1.0
    m = measure_block(text, min_pt, width_pt, family, line_spacing)
    return min_pt, m


def truncate_sentences(sentences: list[str], max_chars: int = 190) -> list[str]:
    """Shorten bullets at a clause boundary; never rewrites numbers or terms."""
    out = []
    for s in sentences:
        s = re.sub(r"\s+", " ", s).strip()
        if len(s) <= max_chars:
            out.append(s)
            continue
        cut = s[:max_chars]
        # prefer cutting after a punctuation mark that is not a decimal point
        best = -1
        for m in re.finditer(r"[;,，；。:：)\]]", cut):
            if m.end() > max_chars * 0.55:
                best = m.end()
        if best > 0:
            cut = cut[:best].rstrip(";,，；:：")
        else:
            cut = cut.rsplit(" ", 1)[0]
        out.append(cut.rstrip() + " …")
    return out
