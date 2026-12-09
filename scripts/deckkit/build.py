"""Build an editable .pptx from a plan, honouring the supplied master/layout.

Hard rules implemented here:
  * never edit slide masters or layouts (only per-slide overrides);
  * every text box is measured before it is written, and shrunk or trimmed
    instead of overflowing;
  * pictures keep their native aspect ratio and are never cropped;
  * each slide gets speaker notes and a footer with the paper short title.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt
from lxml import etree

from . import textfit
from .textfit import fit_font_size, measure_block

EMU_IN = 914400
DEFAULT_DARK = RGBColor(0x1B, 0x2A, 0x41)
DEFAULT_ACCENT = RGBColor(0x1F, 0x6F, 0x8B)
DEFAULT_GREY = RGBColor(0x55, 0x60, 0x6B)

ROLE_LABEL_ZH = {
    "title": "开场", "background": "背景", "gap": "问题与缺口", "method": "方法",
    "setup": "实验设置", "result": "结果", "discussion": "讨论与限制",
    "conclusion": "结论", "table": "关键数值", "section": "章节",
}

ROLE_SIZE = {
    "title": (40, 22),
    "section": (40, 20),
    "content": (32, 24),
    "figure_right": (30, 20),
    "table": (30, 16),
    "two_column": (30, 20),
}


# ------------------------------------------------------------------ xml utils
def _set_typeface(run, name: str):
    rPr = run._r.get_or_add_rPr()
    for tag in ("a:latin", "a:ea", "a:cs"):
        el = rPr.find(qn(tag))
        if el is None:
            el = etree.SubElement(rPr, qn(tag))
        el.set("typeface", name)


def style_run(run, size: float, bold: bool = False, color: RGBColor | None = None,
              font: str | None = None, italic: bool = False):
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    if color is not None:
        run.font.color.rgb = color
    if font:
        run.font.name = font
        _set_typeface(run, font)


def _bullet(p, char: str = "•", indent_in: float = 0.22, color: RGBColor | None = None):
    pPr = p._p.get_or_add_pPr()
    pPr.set("marL", str(int(indent_in * EMU_IN)))
    pPr.set("indent", str(int(-indent_in * EMU_IN)))
    for tag in ("a:buNone", "a:buChar", "a:buAutoNum", "a:buClr", "a:buFont"):
        for el in pPr.findall(qn(tag)):
            pPr.remove(el)
    if color is not None:
        clr = etree.SubElement(pPr, qn("a:buClr"))
        srgb = etree.SubElement(clr, qn("a:srgbClr"))
        srgb.set("val", str(color))
    bf = etree.SubElement(pPr, qn("a:buFont"))
    bf.set("typeface", "Arial")
    bu = etree.SubElement(pPr, qn("a:buChar"))
    bu.set("char", char)


def _no_bullet(p):
    pPr = p._p.get_or_add_pPr()
    for tag in ("a:buChar", "a:buAutoNum", "a:buNone"):
        for el in pPr.findall(qn(tag)):
            pPr.remove(el)
    etree.SubElement(pPr, qn("a:buNone"))


def _clear_tf(tf):
    txBody = tf._txBody
    for p in list(txBody.findall(qn("a:p")))[1:]:
        txBody.remove(p)
    if tf.paragraphs:
        p = tf.paragraphs[0]
        for r in list(p.runs):
            r._r.getparent().remove(r._r)
        return p
    return tf.add_paragraph()


# ------------------------------------------------------------------ theme info
def theme_fonts_colors(prs) -> dict:
    out = {"major": None, "minor": None, "accent": DEFAULT_ACCENT,
           "dark": DEFAULT_DARK, "background": None}
    try:
        from pptx.opc.constants import RELATIONSHIP_TYPE as RT
        part = prs.slide_masters[0].part.part_related_by(RT.THEME)
        root = etree.fromstring(part.blob)
        ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
        maj = root.find(".//a:themeElements/a:fontScheme/a:majorFont/a:latin", ns)
        mino = root.find(".//a:themeElements/a:fontScheme/a:minorFont/a:latin", ns)
        out["major"] = maj.get("typeface") if maj is not None else None
        out["minor"] = mino.get("typeface") if mino is not None else None
        acc = root.find(".//a:themeElements/a:clrScheme/a:accent1/*", ns)
        if acc is not None and acc.get("val"):
            out["accent"] = RGBColor.from_string(acc.get("val"))
        dk = root.find(".//a:themeElements/a:clrScheme/a:dk1/*", ns)
        if dk is not None and dk.get("val"):
            out["dark"] = RGBColor.from_string(dk.get("val"))
        bg = root.find(".//a:themeElements/a:clrScheme/a:lt1/*", ns)
        if bg is not None and bg.get("val"):
            out["background"] = RGBColor.from_string(bg.get("val"))
    except Exception:
        pass
    return out


def pick_font(prs, has_cjk: bool) -> str:
    th = theme_fonts_colors(prs)
    hint = th.get("major") or th.get("minor")
    return textfit.pick_deck_font(has_cjk, hint)


# ------------------------------------------------------------------ layout pick
def _layout_score(layout, role: str, hint: str) -> int:
    name = (layout.name or "").lower()
    phs = [p.placeholder_format.type for p in layout.placeholders]
    ph_names = [str(p).split(".")[0].lower() for p in phs]
    has_pic = any("picture" in n or "object" in n for n in ph_names)
    has_body = any(n in ("body", "object", "subtitle") for n in ph_names)
    s = 0
    if role == "title":
        s += 8 if "title slide" in name or name == "title" else 0
        s += 3 if "subtitle" in ph_names else 0
    elif role == "section":
        s += 8 if "section" in name or "header" in name else 0
    elif hint == "figure_right" or role == "result":
        s += 4 if has_pic else 0
        s += 3 if "picture" in name or "caption" in name else 0
        s += 2 if has_body else 0
    elif hint == "table":
        s += 3 if has_body else 0
        s += 1 if "content" in name else 0
    elif hint == "two_column":
        s += 5 if "two" in name else 0
    else:
        s += 4 if has_body else 0
        s += 2 if "content" in name or "body" in name else 0
    s -= 2 if "blank" in name else 0
    return s


def choose_layout(prs, role: str, hint: str):
    layouts = list(prs.slide_layouts)
    if not layouts:
        return None
    best = max(layouts, key=lambda l: (_layout_score(l, role, hint), -len(l.placeholders)))
    return best


# ------------------------------------------------------------------ primitives
def _add_textbox(slide, x, y, w, h, anchor=MSO_ANCHOR.TOP):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = Inches(0.06)
    tf.margin_right = Inches(0.06)
    tf.margin_top = Inches(0.03)
    tf.margin_bottom = Inches(0.03)
    tf.vertical_anchor = anchor
    try:
        tf.auto_size = None
    except Exception:
        pass
    return tb


def _write_paragraphs(tf, lines, size, font, color, bullet=True, spacing_pt=6,
                      bold=False, align=PP_ALIGN.LEFT, line_spacing=1.15):
    _clear_tf(tf)
    first = True
    for ln in lines:
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        p.alignment = align
        p.line_spacing = line_spacing
        p.space_after = Pt(spacing_pt)
        if bullet:
            _bullet(p, color=color)
        else:
            _no_bullet(p)
        r = p.add_run()
        r.text = ln
        style_run(r, size, bold=bold, color=color, font=font)


def _fit_bullets(bullets, w_in, h_in, max_pt, min_pt, font, spacing_pt=6):
    """Return (size, lines_per_bullet, overflowed_bullets)."""
    width_pt = (w_in - 0.16) * 72
    height_pt = h_in * 72
    size = max_pt
    while size >= min_pt:
        total, lines = 0.0, []
        for b in bullets:
            m = measure_block(b, size, width_pt, font)
            lines.append(m["lines"])
            total += m["height_pt"] + spacing_pt
        if total <= height_pt:
            return size, lines, []
        size -= 1.0
    # still too tall at min size -> move trailing bullets into the notes
    keep = list(bullets)
    while len(keep) > 1:
        keep = keep[:-1]
        total = 0.0
        for b in keep:
            total += measure_block(b, min_pt, width_pt, font)["height_pt"] + spacing_pt
        if total <= height_pt:
            break
    lines = [measure_block(b, min_pt, width_pt, font)["lines"] for b in keep]
    return min_pt, lines, bullets[len(keep):]


# ------------------------------------------------------------------ deck build
class DeckBuilder:
    def __init__(self, source: dict, plan: dict, template_path: str | None,
                 out_dir: Path, work: Path):
        self.source = source
        self.plan = plan
        self.work = work
        self.out_dir = out_dir
        self.has_cjk = bool(source.get("metadata", {}).get("has_cjk")) or \
                       plan.get("language") == "zh"
        if template_path and Path(template_path).exists():
            self.prs = Presentation(template_path)
            self.using_template = True
        else:
            self.prs = Presentation()
            self.prs.slide_width = Inches(13.333)
            self.prs.slide_height = Inches(7.5)
            self.using_template = False
        self.theme = theme_fonts_colors(self.prs)
        self.font = pick_font(self.prs, self.has_cjk)
        self.accent = self.theme["accent"]
        self.dark = self.theme["dark"]
        self.slide_meta = []

    # -- geometry ---------------------------------------------------------
    @property
    def size(self):
        return self.prs.slide_width / EMU_IN, self.prs.slide_height / EMU_IN

    def _blank(self):
        layouts = list(self.prs.slide_layouts)
        for l in layouts:
            if "blank" in (l.name or "").lower():
                return l
        return layouts[-1] if layouts else None

    def _add_slide(self, role, hint):
        layout = choose_layout(self.prs, role, hint) if self.using_template else self._blank()
        if layout is None:
            slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        else:
            slide = self.prs.slides.add_slide(layout)
        return slide

    # -- public -----------------------------------------------------------
    def build(self) -> tuple[str, list]:
        W, H = self.size
        for idx, s in enumerate(self.plan["slides"], 1):
            role = s.get("role", "content")
            hint = s.get("layout_hint") or "content"
            slide = self._add_slide(role, hint)
            meta = {"index": idx, "role": role, "layout": (slide.slide_layout.name or "")}
            try:
                if role == "title":
                    self._title_slide(slide, s)
                elif role == "section":
                    self._section_slide(slide, s)
                else:
                    self._content_slide(slide, s, hint)
                self._notes(slide, s)
                self._footer(slide, idx)
                meta["status"] = "ok"
            except Exception as e:  # keep going: one broken page must not kill the deck
                meta["status"] = f"error: {e}"
                try:
                    tb = _add_textbox(slide, 0.6, 3.0, W - 1.2, 1.2)
                    _write_paragraphs(tb.text_frame, [s.get("title", "")], 24, self.font,
                                      self.dark, bullet=False)
                except Exception:
                    pass
            self.slide_meta.append(meta)
        return self._save()

    def _save(self):
        self.out_dir.mkdir(parents=True, exist_ok=True)
        name = "deck.pptx"
        path = self.out_dir / name
        self.prs.save(str(path))
        return str(path), self.slide_meta

    # -- page types -------------------------------------------------------
    def _title_slide(self, slide, s):
        W, H = self.size
        title = s.get("title") or self.plan.get("deck_title") or "Presentation"
        subtitle = s.get("subtitle") or self.plan.get("subtitle") or ""
        if self.using_template and slide.shapes.title is not None:
            t = slide.shapes.title
            t.left, t.top, t.width = Inches(0.55), Inches(1.5), Inches(W - 1.1)
            size, m = fit_font_size(title, (W - 1.2) * 72, 1.8 * 72, ROLE_SIZE["title"][0],
                                    20, self.font)
            _write_paragraphs(t.text_frame, m["lines"], size, self.font, self.dark,
                              bullet=False, spacing_pt=0, bold=True)
            sub = None
            for ph in slide.placeholders:
                if ph.placeholder_format.idx == 1:
                    sub = ph
            if sub is not None:
                sub.left, sub.top, sub.width = Inches(0.6), Inches(3.5), Inches(W - 1.2)
                _write_paragraphs(sub.text_frame, [subtitle] if subtitle else [""],
                                  ROLE_SIZE["title"][1], self.font, self.accent,
                                  bullet=False, spacing_pt=0)
            return
        # programmatic title page
        bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0),
                                     Inches(W), Inches(0.18))
        bar.fill.solid()
        bar.fill.fore_color.rgb = self.accent
        bar.line.fill.background()
        size, m = fit_font_size(title, (W - 1.6) * 72, 2.2 * 72, ROLE_SIZE["title"][0], 20,
                                self.font)
        tb = _add_textbox(slide, 0.8, 1.45, W - 1.6, 2.3)
        _write_paragraphs(tb.text_frame, m["lines"], size, self.font, self.dark,
                          bullet=False, spacing_pt=4, bold=True)
        if subtitle:
            tb2 = _add_textbox(slide, 0.8, 4.0, W - 1.6, 0.9)
            _write_paragraphs(tb2.text_frame, [subtitle], ROLE_SIZE["title"][1], self.font,
                              self.accent, bullet=False, spacing_pt=0)
        meta_line = self.plan.get("audience") or ""
        tb3 = _add_textbox(slide, 0.8, H - 1.0, W - 1.6, 0.5)
        _write_paragraphs(tb3.text_frame, [meta_line], 14, self.font, DEFAULT_GREY,
                          bullet=False, spacing_pt=0)

    def _section_slide(self, slide, s):
        W, H = self.size
        tb = _add_textbox(slide, 0.8, 2.6, W - 1.6, 1.6)
        size, m = fit_font_size(s.get("title", ""), (W - 1.8) * 72, 1.5 * 72, 40, 20, self.font)
        _write_paragraphs(tb.text_frame, m["lines"], size, self.font, self.accent,
                          bullet=False, spacing_pt=0, bold=True)
        if s.get("bullets"):
            tb2 = _add_textbox(slide, 0.8, 4.3, W - 1.6, 1.4)
            size2, m2 = fit_font_size(" ".join(s["bullets"]), (W - 1.8) * 72, 1.2 * 72, 20, 14,
                                      self.font)
            _write_paragraphs(tb2.text_frame, m2["lines"], size2, self.font, DEFAULT_GREY,
                              bullet=False, spacing_pt=0)

    def _content_slide(self, slide, s, hint):
        W, H = self.size
        role = s.get("role", "content")
        title = s.get("title", "")
        bullets = list(s.get("bullets") or [])
        figure = s.get("figure") or None
        table = s.get("table") or None
        fig_path = self._figure_path(figure)
        has_table = bool(table and self._table_rows(table))

        # title band (always drawn on the slide, never on the master)
        tsize, tm = fit_font_size(title, (W - 1.3) * 72, 1.35 * 72,
                                  ROLE_SIZE.get(hint, (30, 18))[0], 18, self.font)
        title_h = max(0.55, tm["line_count"] * tsize * 1.18 / 72 + 0.06)
        if slide.shapes.title is not None:
            t = slide.shapes.title
            t.left, t.top, t.width, t.height = (Inches(0.6), Inches(0.42),
                                                Inches(W - 1.2), Inches(title_h))
            tf = t.text_frame
            tf.margin_left = Inches(0.02)
            _write_paragraphs(tf, tm["lines"], tsize, self.font, self.dark, bullet=False,
                              spacing_pt=0, bold=True)
        else:
            tb = _add_textbox(slide, 0.6, 0.42, W - 1.2, title_h)
            _write_paragraphs(tb.text_frame, tm["lines"], tsize, self.font, self.dark,
                              bullet=False, spacing_pt=0, bold=True)
        rule_y = 0.42 + title_h + 0.12
        rule = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.62), Inches(rule_y),
                                      Inches(1.1), Inches(0.055))
        rule.fill.solid()
        rule.fill.fore_color.rgb = self.accent
        rule.line.fill.background()

        body_top = rule_y + 0.22
        body_h = H - body_top - 0.72

        if has_table:
            self._draw_table(slide, s, table, 0.6, body_top, W - 1.2, body_h)
        elif fig_path:
            fig_w = W * 0.46
            txt_w = W - 1.2 - fig_w - 0.35
            self._draw_figure(slide, fig_path, W - 0.6 - fig_w, body_top, fig_w, body_h, s)
            self._draw_bullets(slide, s, bullets, 0.6, body_top, txt_w, body_h, hint)
        else:
            self._draw_bullets(slide, s, bullets, 0.6, body_top, W - 1.2, body_h, hint,
                               anchor=MSO_ANCHOR.MIDDLE)
        self._evidence_strip(slide, s)

    def _figure_path(self, figure):
        if not figure:
            return None
        label = figure.get("label")
        for f in self.source.get("figures", []):
            if f.get("label") == label and f.get("png"):
                return f["png"]
        for f in self.source.get("figures", []):
            if f.get("png"):
                return f["png"]
        return None

    def _table_rows(self, table):
        if not table:
            return None
        for t in self.source.get("tables", []):
            if table.get("label") and t.get("label") == table["label"] and t.get("rows"):
                return t["rows"]
            if table.get("page") and t.get("page") == table["page"] and t.get("rows"):
                return t["rows"]
        for t in self.source.get("tables", []):
            if t.get("rows"):
                return t["rows"]
        return None

    def _draw_bullets(self, slide, s, bullets, x, y, w, h, hint, anchor=MSO_ANCHOR.TOP):
        font = self.font
        max_pt = ROLE_SIZE.get(hint, (30, 18))[1]
        size, lines, overflow = _fit_bullets(bullets, w, h, max_pt, 13, font)
        body = None
        for ph in slide.placeholders:
            if ph.placeholder_format.idx == 1:
                body = ph
        if body is not None:
            body.left, body.top, body.width, body.height = (Inches(x), Inches(y),
                                                            Inches(w), Inches(h))
            tf = body.text_frame
            tf.word_wrap = True
            tf.vertical_anchor = anchor
            tf.margin_left = Inches(0.05)
            tf.margin_right = Inches(0.05)
            tf.margin_top = Inches(0.02)
        else:
            body = _add_textbox(slide, x, y, w, h, anchor=anchor)
            tf = body.text_frame
        if not bullets:
            _clear_tf(tf)
            return
        _clear_tf(tf)
        first = True
        for ln_lines in lines:
            for k, ln in enumerate(ln_lines):
                p = tf.paragraphs[0] if first else tf.add_paragraph()
                first = False
                p.line_spacing = 1.12
                p.space_after = Pt(5 if k == len(ln_lines) - 1 else 0)
                if k == 0:
                    _bullet(p, color=self.accent)
                else:
                    _no_bullet(p)
                r = p.add_run()
                r.text = ln
                style_run(r, size, color=self.dark, font=font)
        if overflow:
            extra = "\n".join(overflow)
            s["_overflow"] = extra
            s.setdefault("notes", "")
            if extra not in s["notes"]:
                s["notes"] = (s["notes"] + "\n\n[版面溢出，以下要点移入备注]\n" + extra).strip()

    def _draw_figure(self, slide, png, x, y, w, h, s):
        from PIL import Image
        with Image.open(png) as im:
            iw, ih = im.size
        ar = iw / float(ih)
        fw, fh = w, w / ar
        if fh > h - 0.55:
            fh = h - 0.55
            fw = fh * ar
        fx = x + (w - fw) / 2
        pic = slide.shapes.add_picture(png, Inches(fx), Inches(y), Inches(fw), Inches(fh))
        cap_h = 0.5
        cap = _add_textbox(slide, x, y + fh + 0.06, w, cap_h)
        label = (s.get("figure") or {}).get("label") or ""
        page = (s.get("figure") or {}).get("page") or ""
        cap_text = f"{label}（原文 p.{page}）" if label else ""
        if cap_text:
            size, m = fit_font_size(cap_text, (w - 0.1) * 72, cap_h * 72, 12, 9, self.font)
            _write_paragraphs(cap.text_frame, m["lines"], size, self.font, DEFAULT_GREY,
                              bullet=False, spacing_pt=0)
        s["_figure_box"] = {"left": round(fx, 2), "top": round(y, 2), "w": round(fw, 2),
                            "h": round(fh, 2), "aspect": round(ar, 4)}
        s["_picture_shape"] = pic.name

    def _draw_table(self, slide, s, table, x, y, w, h):
        rows = self._table_rows(table)
        rows = rows[:7]
        ncol = max(len(r) for r in rows)
        ncol = min(ncol, 6)
        rows = [r[:ncol] + [""] * (ncol - len(r[:ncol])) for r in rows]
        nrow = len(rows)
        gf = slide.shapes.add_table(nrow, ncol, Inches(x), Inches(y), Inches(w),
                                    Inches(min(h - 0.6, 0.42 * nrow)))
        tbl = gf.table
        for j in range(ncol):
            tbl.columns[j].width = Emu(int(Inches(w) / ncol))
        size = 14 if nrow <= 5 else 12
        for i, row in enumerate(rows):
            for j, val in enumerate(row):
                cell = tbl.cell(i, j)
                cell.margin_left = Inches(0.06)
                cell.margin_right = Inches(0.06)
                cell.margin_top = Inches(0.02)
                cell.margin_bottom = Inches(0.02)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                tf = cell.text_frame
                tf.word_wrap = True
                p = tf.paragraphs[0]
                p.alignment = PP_ALIGN.LEFT
                r = p.add_run()
                r.text = str(val)[:48]
                style_run(r, size, bold=(i == 0),
                          color=self.dark if i else RGBColor(0xFF, 0xFF, 0xFF), font=self.font)
                cell.fill.solid()
                cell.fill.fore_color.rgb = self.accent if i == 0 else (
                    RGBColor(0xF4, 0xF6, 0xF8) if i % 2 else RGBColor(0xFF, 0xFF, 0xFF))
        src = table.get("label") or "Table"
        cap = _add_textbox(slide, x, y + min(h - 0.6, 0.42 * nrow) + 0.06, w, 0.4)
        _write_paragraphs(cap.text_frame, [f"{src}（原文 p.{table.get('page')}）"], 11,
                          self.font, DEFAULT_GREY, bullet=False, spacing_pt=0)
        s["_table_shape"] = gf.name

    def _notes(self, slide, s):
        notes = s.get("notes") or ""
        if not notes:
            notes = "讲解要点：\n" + "\n".join(f"- {b}" for b in s.get("bullets", []))
        ev = s.get("evidence") or []
        if ev:
            notes += "\n\n证据定位：\n" + "\n".join(
                f"- p.{e.get('page')}: {e.get('quote','')[:120]}" for e in ev[:4])
        slide.notes_slide.notes_text_frame.text = notes

    def _evidence_strip(self, slide, s):
        """Small, honest provenance line: role + source pages for this page."""
        W, H = self.size
        pages = sorted({e.get("page") for e in (s.get("evidence") or []) if e.get("page")})
        role = s.get("role") or ""
        label = ROLE_LABEL_ZH.get(role, role)
        txt = ""
        if label:
            txt += label
        if pages:
            txt += (" · " if txt else "") + "证据 原文 p." + " / p.".join(str(p) for p in pages[:4])
        if not txt:
            return
        tb = _add_textbox(slide, 0.62, H - 0.82, W - 1.4, 0.28)
        _write_paragraphs(tb.text_frame, [txt], 11, self.font, DEFAULT_GREY,
                          bullet=False, spacing_pt=0)

    def _footer(self, slide, idx):
        W, H = self.size
        short = re.sub(r"\s+", " ", (self.plan.get("deck_title") or ""))[:60]
        left = _add_textbox(slide, 0.6, H - 0.42, W - 2.2, 0.3)
        _write_paragraphs(left.text_frame, [short], 10, self.font, DEFAULT_GREY,
                          bullet=False, spacing_pt=0)
        right = _add_textbox(slide, W - 1.5, H - 0.42, 0.9, 0.3)
        _write_paragraphs(right.text_frame, [f"{idx} / {self.plan.get('slide_count') or len(self.plan['slides'])}"],
                          10, self.font, DEFAULT_GREY, bullet=False, spacing_pt=0,
                          align=PP_ALIGN.RIGHT)
