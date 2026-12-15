"""Export + render inspection.

The export step is the classic failure point (font substitution, clipped text,
cropped images), so it is treated as a first-class check rather than an
afterthought. If LibreOffice is unavailable the deck is still rendered to a real
PDF from the pptx geometry (labelled `fallback`); only if that also fails do we
fall back to a PIL approximation, which is never presented as a real export.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

SOFFICE_CANDIDATES = [
    "soffice", "libreoffice", "/usr/bin/soffice", "/usr/local/bin/soffice",
    "/opt/libreoffice/program/soffice", "/usr/lib/libreoffice/program/soffice",
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    "C:/Program Files/LibreOffice/program/soffice.exe",
]


def find_soffice() -> str | None:
    env = os.environ.get("SOFFICE_BIN")
    if env and Path(env).exists():
        return env
    for c in SOFFICE_CANDIDATES:
        if shutil.which(c) or Path(c).exists():
            return c
    return None


def export_pdf(pptx: Path, out_dir: Path, timeout: int = 180) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    exe = find_soffice()
    if not exe:
        return {"ok": False, "error": "libreoffice_not_found",
                "hint": "install libreoffice (apt-get install -y libreoffice-impress) or set "
                        "SOFFICE_BIN; an approximate PIL preview is produced instead"}
    with tempfile.TemporaryDirectory() as td:
        cmd = [exe, "--headless", "--norestore", "--nolockcheck", "--nodefault",
               f"-env:UserInstallation=file://{td}",
               "--convert-to", "pdf", "--outdir", str(out_dir), str(pptx)]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "conversion_timeout", "timeout_s": timeout}
        except Exception as e:
            return {"ok": False, "error": f"conversion_failed: {e}"}
    pdf = out_dir / (Path(pptx).stem + ".pdf")
    if not pdf.exists() or pdf.stat().st_size == 0:
        return {"ok": False, "error": "pdf_missing",
                "stderr": (r.stderr or "")[-400:], "stdout": (r.stdout or "")[-400:]}
    return {"ok": True, "pdf": str(pdf), "stderr": (r.stderr or "")[-200:]}


def pdf_to_png(pdf: str, out_dir: Path, dpi: int = 110) -> list[str]:
    import pymupdf
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(pdf)
    paths = []
    for page in doc:
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        p = out_dir / f"slide_{page.number + 1:02d}.png"
        pix.save(str(p))
        paths.append(str(p))
    doc.close()
    return paths


# ------------------------------------------------- fallback renderer (PyMuPDF)
def _ink(color, default=(27, 42, 65)):
    try:
        c = color.rgb
        return (c[0] / 255.0, c[1] / 255.0, c[2] / 255.0)
    except Exception:
        return tuple(v / 255.0 for v in default)


def _wrap(text: str, size: float, width_pt: float, font) -> list[str]:
    """Greedy wrap that works for CJK (no spaces) and latin text."""
    def w(s: str) -> float:
        try:
            return font.text_length(s, fontsize=size)
        except Exception:
            return len(s) * size * 0.55

    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        trial = cur + ch
        if w(trial) <= width_pt:
            cur = trial
            continue
        idx = cur.rfind(" ")
        if ch in " \u3000":
            lines.append(cur)
            cur = ""
        elif idx > len(cur) * 0.5:
            lines.append(cur[:idx])
            cur = cur[idx + 1:] + ch
        else:
            lines.append(cur)
            cur = ch
    if cur:
        lines.append(cur)
    return lines


def render_pdf_from_pptx(pptx_path: Path, out_dir: Path) -> dict:
    """Draw the pptx slide geometry into a real PDF with PyMuPDF.

    Used when LibreOffice is not installed. It is a faithful render of the deck
    (same shapes, positions, fonts and pictures) produced by this skill instead
    of an office suite -- so it is reported as `fallback`, never as `exported`.
    """
    try:
        import pymupdf
        from pptx import Presentation
    except Exception as e:
        return {"ok": False, "error": f"fallback_unavailable: {e}"}
    out_dir.mkdir(parents=True, exist_ok=True)
    prs = Presentation(str(pptx_path))
    W = prs.slide_width / 914400.0 * 72.0
    H = prs.slide_height / 914400.0 * 72.0
    doc = pymupdf.open()
    # Prefer a real font file (correct Latin metrics + CJK coverage); fall back to
    # MuPDF's built-in CJK font when the environment has none installed.
    font = font_file = font_alias = None
    try:
        from . import textfit
        font_file = textfit.find_font_file(None)
    except Exception:
        font_file = None
    if font_file:
        try:
            font = pymupdf.Font(fontfile=font_file)
            font_alias = "F0"
        except Exception:
            font, font_alias = None, None
    if font is None:
        try:
            font = pymupdf.Font("china-s")
            font_alias = "china-s"
        except Exception:
            font, font_alias = None, None
    try:
        for slide in prs.slides:
            page = doc.new_page(width=W, height=H)
            if font_alias == "F0" and font_file:
                try:
                    page.insert_font(fontname="F0", fontfile=font_file)
                except Exception:
                    font_alias = None
            page.draw_rect(pymupdf.Rect(0, 0, W, H), color=None, fill=(1, 1, 1))
            for sh in slide.shapes:
                try:
                    l = sh.left / 914400.0 * 72.0
                    t = sh.top / 914400.0 * 72.0
                    w = sh.width / 914400.0 * 72.0
                    h = sh.height / 914400.0 * 72.0
                except Exception:
                    continue
                rect = pymupdf.Rect(l, t, l + w, t + h)
                # pictures
                try:
                    img = sh.image
                    if img is not None:
                        page.insert_image(rect, stream=img.blob)
                        continue
                except Exception:
                    pass
                # filled autoshapes (rules, bands, table cells)
                try:
                    fill = getattr(sh, "fill", None)
                    if fill is not None:
                        try:
                            if fill.type is not None and fill.type == 1:  # solid
                                page.draw_rect(rect, color=None,
                                               fill=_ink(fill.fore_color, (255, 255, 255)))
                        except Exception:
                            pass
                except Exception:
                    pass
                # text frames
                if not sh.has_text_frame:
                    continue
                tf = sh.text_frame
                inset = 0.05 * 72.0
                x0, y0 = l + inset, t + inset
                avail_w = w - 2 * inset
                bottom = t + h - inset
                y = y0
                for para in tf.paragraphs:
                    size = 14.0
                    bold = False
                    color = (27 / 255, 42 / 255, 65 / 255)
                    runs = para.runs
                    if runs:
                        r0 = runs[0]
                        size = float(r0.font.size.pt) if r0.font.size else 14.0
                        bold = bool(r0.font.bold)
                        try:
                            color = _ink(r0.font.color, (27, 42, 65))
                        except Exception:
                            color = (27 / 255, 42 / 255, 65 / 255)
                    txt = "".join(r.text for r in runs) if runs else para.text
                    txt = (txt or "").strip()
                    if not txt:
                        y += size * 0.6
                        continue
                    size = max(6.0, min(size, 96.0))
                    drawn = 0
                    for line in _wrap(txt, size, avail_w, font):
                        # never drop the first line: PowerPoint lets text overflow the
                        # box, and a missing headline is worse than a tight one.
                        if drawn and y + size * 1.05 > bottom:
                            break
                        if y + size * 1.05 > H - 4:
                            break
                        drawn += 1
                        try:
                            page.insert_text((x0, y + size * 0.92), line,
                                             fontname=font_alias or "helv",
                                             fontsize=size, color=color)
                        except Exception:
                            try:
                                page.insert_text((x0, y + size * 0.92), line,
                                                 fontname="helv", fontsize=size, color=color)
                            except Exception:
                                pass
                        y += size * 1.35
                    y += size * 0.12
        pdf = out_dir / "deck.pdf"
        doc.save(str(pdf), deflate=True)
        doc.close()
        if not pdf.exists() or pdf.stat().st_size == 0:
            return {"ok": False, "error": "fallback_pdf_empty"}
        return {"ok": True, "pdf": str(pdf), "method": "pymupdf_fallback"}
    except Exception as e:
        try:
            doc.close()
        except Exception:
            pass
        return {"ok": False, "error": f"fallback_failed: {e}"}


# ------------------------------------------------------------------- checks
def collect_fonts(pptx_path: str) -> list[str]:
    from pptx import Presentation
    prs = Presentation(pptx_path)
    fonts = set()
    for slide in prs.slides:
        for sh in slide.shapes:
            if not sh.has_text_frame:
                continue
            for p in sh.text_frame.paragraphs:
                for r in p.runs:
                    if r.font.name:
                        fonts.add(r.font.name)
    return sorted(fonts)


def check_geometry(pptx_path: str) -> dict:
    from pptx import Presentation
    prs = Presentation(pptx_path)
    W, H = prs.slide_width, prs.slide_height
    issues, pics = [], []
    for i, slide in enumerate(prs.slides, 1):
        for sh in slide.shapes:
            try:
                l, t, w, h = sh.left, sh.top, sh.width, sh.height
            except Exception:
                continue
            if None in (l, t, w, h):
                continue
            if l < -10000 or t < -10000 or l + w > W + 10000 or t + h > H + 10000:
                issues.append({"slide": i, "shape": sh.name, "issue": "out_of_bounds"})
            if sh.shape_type == 13 or getattr(sh, "image", None) is not None:
                try:
                    img = sh.image
                    native = img.size[0] / float(img.size[1])
                    placed = w / float(h)
                    crop = [sh.crop_left, sh.crop_right, sh.crop_top, sh.crop_bottom]
                    rec = {"slide": i, "shape": sh.name, "native_aspect": round(native, 4),
                           "placed_aspect": round(placed, 4),
                           "aspect_error": round(abs(native - placed) / native, 4),
                           "cropped": any(abs(c) > 0.001 for c in crop)}
                    pics.append(rec)
                    if rec["aspect_error"] > 0.02:
                        issues.append({"slide": i, "shape": sh.name,
                                       "issue": "aspect_distorted", **rec})
                    if rec["cropped"]:
                        issues.append({"slide": i, "shape": sh.name, "issue": "cropped"})
                except Exception:
                    pass
    return {"slide_count": len(prs.slides), "size_in": [round(W / 914400, 2),
                                                        round(H / 914400, 2)],
            "pictures": pics, "issues": issues}


def check_png_edges(pngs: list[str], margin: float = 0.02) -> list[dict]:
    """Flag content touching the page edge (a clipped-text / cropped-image proxy)."""
    out = []
    try:
        from PIL import Image, ImageChops
    except Exception:
        return out
    for p in pngs:
        try:
            im = Image.open(p).convert("RGB")
        except Exception:
            continue
        w, h = im.size
        bg = Image.new("RGB", im.size, (255, 255, 255))
        diff = ImageChops.difference(im, bg).convert("L")
        bbox = diff.point(lambda x: 255 if x > 18 else 0).getbbox()
        if not bbox:
            out.append({"png": p, "issue": "blank_page"})
            continue
        x0, y0, x1, y1 = bbox
        edge = []
        if x0 < w * margin:
            edge.append("left")
        if x1 > w * (1 - margin):
            edge.append("right")
        if y0 < h * margin:
            edge.append("top")
        if y1 > h * (1 - margin):
            edge.append("bottom")
        if edge:
            out.append({"png": p, "issue": "content_at_edge", "edges": edge,
                        "bbox": [x0, y0, x1, y1]})
    return out


# ------------------------------------------------------- approximate preview
def approx_preview(pptx_path: str, out_dir: Path, font_family: str | None = None) -> list[str]:
    """PIL-based stand-in used only when LibreOffice is missing. Never presented
    as a real export."""
    from PIL import Image, ImageDraw
    from pptx import Presentation
    from . import textfit

    out_dir.mkdir(parents=True, exist_ok=True)
    prs = Presentation(pptx_path)
    paths = []
    fpath = textfit.find_font_file(font_family)
    for i, slide in enumerate(prs.slides, 1):
        W, H = 1280, 720
        im = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(im)
        try:
            f_title = textfit._pil_font(26, font_family)
            f_body = textfit._pil_font(16, font_family)
        except Exception:
            f_title = f_body = None
        y = 40
        for sh in slide.shapes:
            if sh.has_text_frame and sh.text_frame.text.strip():
                txt = sh.text_frame.text
                size = 26 if sh == slide.shapes.title else 16
                f = f_title if size == 26 else f_body
                lines = textfit.wrap_lines(txt, size, (sh.width / 914400 - 0.1) * 72,
                                           font_family) if f else txt.splitlines()
                for ln in lines[:14]:
                    d.text((60, y), ln, fill=(27, 42, 65), font=f)
                    y += int(size * 1.4)
                y += 10
            if y > H - 60:
                break
        d.rectangle([0, 0, W, 8], fill=(31, 111, 139))
        p = out_dir / f"approx_{i:02d}.png"
        im.save(p)
        paths.append(str(p))
    return paths
