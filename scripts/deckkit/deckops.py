"""Deck surgery that never touches masters: patch text in place, duplicate,
delete and reorder slides.

Used for two jobs:
  * adapting an organizer-provided *starting deck* (keep its master/layout and
    figure placement, replace the content per plan);
  * multi-round revision (every round is a new version + a machine-readable diff).
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.ns import qn

EMU_IN = 914400


# ------------------------------------------------------------------ inventory
def inventory(pptx_path: str) -> dict:
    prs = Presentation(pptx_path)
    slides = []
    for i, s in enumerate(prs.slides, 1):
        pics = 0
        texts = []
        for sh in s.shapes:
            if sh.shape_type == 13:
                pics += 1
            if sh.has_text_frame and sh.text_frame.text.strip():
                texts.append(sh.text_frame.text.strip()[:160])
        slides.append({
            "index": i, "layout": s.slide_layout.name,
            "title": (s.shapes.title.text_frame.text.strip()[:200]
                      if s.shapes.title is not None else (texts[0] if texts else "")),
            "text_shapes": len(texts), "pictures": pics, "texts": texts,
            "notes": s.notes_slide.notes_text_frame.text[:200] if s.has_notes_slide else "",
        })
    masters = []
    for m in prs.slide_masters:
        masters.append({"name": m.name if hasattr(m, "name") else "",
                        "layouts": [l.name for l in m.slide_layouts]})
    return {"slides": slides, "masters": masters, "size_in": [
        round(prs.slide_width / EMU_IN, 2), round(prs.slide_height / EMU_IN, 2)]}


# ------------------------------------------------------------------- patching
def _proto_paragraph(shape):
    for p in shape.text_frame.paragraphs:
        if p.runs:
            return p
    return shape.text_frame.paragraphs[0] if shape.text_frame.paragraphs else None


def _clone_para(proto_p, text: str):
    el = copy.deepcopy(proto_p._p)
    # keep only the first run, drop breaks / fields
    runs = el.findall(qn("a:r"))
    for r in runs[1:]:
        el.remove(r)
    for tag in ("a:br", "a:fld"):
        for x in el.findall(qn(tag)):
            el.remove(x)
    if runs:
        t = runs[0].find(qn("a:t"))
        if t is None:
            t = etree.SubElement(runs[0], qn("a:t"))
        t.text = text
        runs[0].set("dirty", "0")
    else:
        r = etree.SubElement(el, qn("a:r"))
        etree.SubElement(r, qn("a:t")).text = text
    return el


def set_shape_text(shape, lines: list[str]) -> bool:
    """Replace a shape's paragraphs while cloning the original paragraph format
    (bullet char, indent, font, colour, size)."""
    tf = shape.text_frame
    if not tf.paragraphs:
        return False
    proto = _proto_paragraph(shape)
    if proto is None:
        return False
    txBody = tf._txBody
    old = txBody.findall(qn("a:p"))
    for p in old:
        txBody.remove(p)
    for ln in (lines or [""]):
        txBody.append(_clone_para(proto, ln))
    return True


def _shape_by_role(slide, role: str):
    if role == "title" and slide.shapes.title is not None:
        return slide.shapes.title
    if role == "body":
        for sh in slide.placeholders:
            if sh.placeholder_format.idx == 1:
                return sh
        cands = []
        for sh in slide.shapes:
            if sh.has_text_frame and sh != slide.shapes.title and sh.text_frame.text.strip():
                cands.append(sh)
        return max(cands, key=lambda s: len(s.text_frame.text)) if cands else None
    return None


def patch_slide(slide, title: str | None = None, bullets: list[str] | None = None,
                notes: str | None = None) -> dict:
    done = {}
    if title is not None:
        sh = _shape_by_role(slide, "title")
        if sh is None:
            left, top = slide.slide_layout.slide_master.slide_width // 14, 400000
            sh = slide.shapes.add_textbox(left, top, int(slide.slide_width * 0.9), 700000)
        if set_shape_text(sh, [title]):
            done["title"] = title[:80]
    if bullets is not None:
        sh = _shape_by_role(slide, "body")
        if sh is None:
            sh = slide.shapes.add_textbox(500000, 1500000,
                                          int(slide.slide_width * 0.55),
                                          int(slide.slide_height * 0.6))
        if set_shape_text(sh, bullets):
            done["bullets"] = len(bullets)
    if notes is not None:
        slide.notes_slide.notes_text_frame.text = notes
        done["notes"] = notes[:80]
    return done


# --------------------------------------------------------------- slide copying
def duplicate_slide(prs, index: int, insert_at: int | None = None):
    slides = prs.slides
    if not 0 <= index - 1 < len(slides):
        raise IndexError(f"slide {index} out of range")
    src = slides[index - 1]
    new = slides.add_slide(src.slide_layout)
    for sh in list(new.shapes):
        sh._element.getparent().remove(sh._element)
    for sh in src.shapes:
        new.shapes._spTree.append(copy.deepcopy(sh._element))
    # re-wire picture relationships to the new slide part
    for blip in new.shapes._spTree.iter(qn("a:blip")):
        rid = blip.get(qn("r:embed"))
        if not rid:
            continue
        rel = src.part.rels.get(rid)
        if rel is None:
            continue
        try:
            new_rid = new.part.rels.get_or_add(rel.reltype, rel._target)
        except Exception:
            try:
                new_rid = new.part.rels.get_or_add(rel.reltype, rel.target_part)
            except Exception:
                continue
        blip.set(qn("r:embed"), new_rid)
    if src.has_notes_slide:
        try:
            new.notes_slide.notes_text_frame.text = src.notes_slide.notes_text_frame.text
        except Exception:
            pass
    if insert_at is not None:
        move_slide(prs, len(slides), insert_at)
    return new


def move_slide(prs, old_index: int, new_index: int):
    sldIdLst = prs.slides._sldIdLst
    items = list(sldIdLst)
    el = items[old_index - 1]
    sldIdLst.remove(el)
    sldIdLst.insert(new_index - 1, el)


def delete_slide(prs, index: int) -> bool:
    sldIdLst = prs.slides._sldIdLst
    items = list(sldIdLst)
    if not 0 <= index - 1 < len(items):
        return False
    el = items[index - 1]
    rId = el.get(qn("r:id"))
    sldIdLst.remove(el)
    if rId:
        try:
            prs.part.drop_rel(rId)
        except Exception:
            pass
    return True


def replace_text(prs, slide_index: int, find: str, repl: str) -> int:
    if slide_index < 1 or slide_index > len(prs.slides):
        return 0
    n = 0
    for sh in prs.slides[slide_index - 1].shapes:
        if not sh.has_text_frame:
            continue
        for p in sh.text_frame.paragraphs:
            if find in p.text:
                lines = [p.text.replace(find, repl)]
                set_shape_text(sh, [ln for ln in lines])
                n += 1
                break
    return n


# ------------------------------------------------------------------ high level
def adapt_starting_deck(prs, plan: dict, fig_lookup) -> list[dict]:
    """Rewrite the content of an existing deck according to the plan, keeping its
    master, layouts, pictures and overall visual identity."""
    changes = []
    plan_slides = plan.get("slides") or []
    n_start = len(prs.slides)
    for i, ps in enumerate(plan_slides, 1):
        if i <= n_start:
            slide = prs.slides[i - 1]
            action = "patched"
        else:
            src_idx = max(1, min(n_start, len(prs.slides)))
            slide = duplicate_slide(prs, src_idx, insert_at=None)
            move_slide(prs, len(prs.slides), i)
            action = "inserted"
        done = patch_slide(slide, title=ps.get("title"),
                           bullets=ps.get("bullets") if ps.get("role") != "title" else None,
                           notes=ps.get("notes") or None)
        changes.append({"slide": i, "action": action, "role": ps.get("role"), **done})
    # drop leftovers beyond the planned length
    while len(prs.slides) > len(plan_slides):
        delete_slide(prs, len(prs.slides))
        changes.append({"slide": len(prs.slides) + 1, "action": "deleted"})
    return changes


def apply_edits(prs, edits: list[dict]) -> list[dict]:
    log = []
    for e in edits:
        op = e.get("op")
        try:
            if op == "set_title":
                s = int(e["slide"])
                log.append({"op": op, "slide": s,
                            **patch_slide(prs.slides[s - 1], title=e.get("text", ""))})
            elif op == "set_bullets":
                s = int(e["slide"])
                log.append({"op": op, "slide": s,
                            **patch_slide(prs.slides[s - 1], bullets=e.get("bullets", []))})
            elif op == "set_notes":
                s = int(e["slide"])
                log.append({"op": op, "slide": s,
                            **patch_slide(prs.slides[s - 1], notes=e.get("text", ""))})
            elif op == "replace_text":
                s = int(e["slide"])
                n = replace_text(prs, s, e.get("find", ""), e.get("replace", ""))
                log.append({"op": op, "slide": s, "replacements": n})
            elif op == "delete_slide":
                s = int(e["slide"])
                log.append({"op": op, "slide": s, "deleted": delete_slide(prs, s)})
            elif op == "insert_slide_after":
                s = int(e["slide"])
                new = duplicate_slide(prs, s, insert_at=s + 1)
                spec = e.get("slide_spec") or e.get("slide") or {}
                log.append({"op": op, "slide": s + 1,
                            **patch_slide(new, title=spec.get("title"),
                                          bullets=spec.get("bullets"), notes=spec.get("notes"))})
            elif op == "move_slide":
                move_slide(prs, int(e["slide"]), int(e["to"]))
                log.append({"op": op, "slide": e["slide"], "to": e["to"]})
            else:
                log.append({"op": op, "status": "unknown_op"})
        except Exception as ex:
            log.append({"op": op, "slide": e.get("slide"), "status": f"error: {ex}"})
    return log
