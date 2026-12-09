"""Source material ingestion: case.json, task.md, PDF text, figures and tables.

Design rule: read the actual files, never infer content from labels. Everything
extracted carries a locator (page + bbox or character span) so that a slide can
be traced back to the paper.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pymupdf

FIG_RE = re.compile(r"^\s*(Fig(?:ure)?s?\.?|图)\s*(\d+)[A-Za-z]?\s*[.:|)\-—]?\s*(.*)$", re.I)
TAB_RE = re.compile(r"^\s*(Table|表)\s*(\d+)\s*[.:|)\-—]?\s*(.*)$", re.I)


# --------------------------------------------------------------------- helpers
def _jdump(obj, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _walk(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")
    else:
        yield path, obj


def load_case(case_path: str | Path) -> dict:
    p = Path(case_path)
    raw = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(raw, list):  # tolerate a list of cases
        raw = raw[0] if raw else {}
    case = {"_path": str(p), "_dir": str(p.parent), "raw": raw}
    for key in ("case_id", "caseId", "id", "case", "name"):
        if isinstance(raw.get(key), str):
            case["case_id"] = raw[key]
            break
    case.setdefault("case_id", p.stem)

    flat = dict(_walk(raw))
    contract = None
    for k in ("output_contract", "contract", "outputContract", "outputs",
              "required_outputs", "result_schema", "output_schema"):
        for fk, fv in flat.items():
            if fk == k or fk.endswith("." + k):
                contract = fv
                break
        if contract is not None:
            break
    case["output_contract_raw"] = contract

    def grab(*names, default=None):
        for n in names:
            for fk, fv in flat.items():
                if fk.split(".")[-1].lower() == n.lower():
                    return fv
        return default

    case["constraints"] = {
        "slide_count": grab("slide_count", "slides", "num_slides", "page_count", "n_slides"),
        "max_slides": grab("max_slides", "slide_count_max", "max_pages"),
        "min_slides": grab("min_slides", "slide_count_min"),
        "audience": grab("audience", "target_audience"),
        "duration_min": grab("duration", "duration_min", "minutes", "time_limit"),
        "language": grab("language", "lang"),
        "deck_title": grab("deck_title", "presentation_title"),
        "template": grab("template", "template_path", "pptx_template"),
        "starting_deck": grab("starting_deck", "start_deck", "base_deck", "input_deck"),
        "tone": grab("tone", "style"),
    }
    case["task_text"] = None
    return case


def read_task_md(input_dir: Path, case: dict) -> str:
    cands = [input_dir / "task.md", input_dir / "instruction.md",
             Path(case["_dir"]) / "task.md"]
    for c in cands:
        if c.exists():
            return c.read_text(encoding="utf-8", errors="replace")
    return ""


def discover_materials(input_dir: Path, case: dict) -> dict:
    """Find the PDF, the template, the starting deck and any data files."""
    found = {"pdf": [], "pptx": [], "docx": [], "data": [], "other": []}
    roots = [input_dir, Path(case["_dir"])]
    seen = set()
    for root in roots:
        if not root or not root.exists():
            continue
        for p in sorted(root.rglob("*")):
            if not p.is_file() or p in seen or p.stat().st_size == 0:
                continue
            seen.add(p)
            suf = p.suffix.lower()
            if suf == ".pdf":
                found["pdf"].append(p)
            elif suf == ".pptx":
                found["pptx"].append(p)
            elif suf == ".docx":
                found["docx"].append(p)
            elif suf in (".csv", ".xlsx", ".json", ".tsv", ".txt", ".md"):
                found["data"].append(p)
            else:
                found["other"].append(p)
    # explicit pointers in case.json win over directory scanning
    for key in ("template", "starting_deck"):
        val = case["constraints"].get(key)
        if isinstance(val, str) and val:
            for root in roots:
                cand = Path(val) if Path(val).is_absolute() else root / val
                if cand.exists():
                    found["pptx"].insert(0, cand)
                    break
    for k in found:
        seen2, dedup = set(), []
        for p in found[k]:
            rp = str(p.resolve())
            if rp not in seen2:
                seen2.add(rp)
                dedup.append(p)
        found[k] = dedup
    return found


# ------------------------------------------------------------------ PDF ingest
def _clean(s: str) -> str:
    s = s.replace("\u00ad\n", "").replace("\u00ad", "")
    s = re.sub(r"[ \t]+", " ", s)
    return s.strip()


def _page_blocks(page):
    try:
        return page.get_text("dict")["blocks"]
    except Exception:
        return []


def _caption_candidates(page):
    out = []
    for b in _page_blocks(page):
        if b.get("type") != 0:
            continue
        txt = _clean(" ".join(s["text"] for l in b["lines"] for s in l["spans"]))
        if not txt:
            continue
        m = FIG_RE.match(txt)
        if m:
            out.append({"kind": "figure", "label": f"Figure {m.group(2)}",
                        "caption": txt, "bbox": list(b["bbox"]), "page": page.number + 1})
            continue
        m = TAB_RE.match(txt)
        if m:
            out.append({"kind": "table", "label": f"Table {m.group(2)}",
                        "caption": txt, "bbox": list(b["bbox"]), "page": page.number + 1})
    return out


def _figure_region(page, cap):
    """Estimate the figure box for a caption: raster image above it, else the
    whitespace band between the previous text block and the caption."""
    W, H = page.rect.width, page.rect.height
    x0, y0, x1, y1 = cap["bbox"]
    best = None
    try:
        for info in page.get_image_info():
            bx = info["bbox"]
            if bx[3] <= y0 + 4 and (bx[2] - bx[0]) > 40 and (bx[3] - bx[1]) > 30:
                gap = y0 - bx[3]
                if best is None or gap < best[0]:
                    best = (gap, bx, "raster")
    except Exception:
        pass
    if best and best[0] < 120:
        return [round(v, 1) for v in best[1]], best[2]

    tops = [0.04 * H]
    for b in _page_blocks(page):
        if b.get("type") != 0:
            continue
        if b["bbox"][3] <= y0 - 2 and b["bbox"][3] > 0.04 * H:
            tops.append(b["bbox"][3] + 2)
    top = max(tops)
    rect = [max(0, x0 - 6), top, min(W, max(x1, x0) + 6), y0 - 2]
    if rect[3] - rect[1] < 40:  # caption above its figure -> look below
        bottoms = [H * 0.96]
        for b in _page_blocks(page):
            if b.get("type") == 0 and b["bbox"][1] >= y1 + 2:
                bottoms.append(b["bbox"][1] - 2)
        rect = [max(0, x0 - 6), y1 + 2, min(W, max(x1, x0) + 6), min(bottoms)]
    if rect[3] - rect[1] < 24 or rect[2] - rect[0] < 30:
        return None, "none"
    return [round(v, 1) for v in rect], "clip"


def _extract_tables(page):
    out = []
    try:
        tf = page.find_tables()
    except Exception:
        return out
    try:
        tabs = tf.tables
    except Exception:
        return out
    for t in tabs:
        try:
            rows = t.extract()
        except Exception:
            continue
        rows = [[_clean(c) if isinstance(c, str) else ("" if c is None else str(c)) for c in r] for r in rows]
        rows = [r for r in rows if any(c for c in r)]
        if len(rows) < 2:
            continue
        ncol = max(len(r) for r in rows)
        if ncol < 2:
            continue
        filled = sum(1 for r in rows for c in r if c) / float(len(rows) * ncol)
        if filled < 0.55:
            continue
        out.append({"rows": rows, "bbox": [round(v, 1) for v in t.bbox], "page": page.number + 1})
    return out


def extract_pdf(pdf_path: Path, work: Path, max_figures: int = 24) -> dict:
    doc = pymupdf.open(str(pdf_path))
    fig_dir = work / "figs"
    fig_dir.mkdir(parents=True, exist_ok=True)
    pages, figures, tables = [], [], []
    for page in doc:
        pno = page.number + 1
        txt = page.get_text("text")
        pages.append({"page": pno, "text": txt, "chars": len(txt)})
        for cap in _caption_candidates(page):
            if cap["kind"] == "figure":
                if len(figures) >= max_figures:
                    continue
                rect, method = _figure_region(page, cap)
                item = dict(cap)
                item["method"] = method
                if rect:
                    try:
                        pix = page.get_pixmap(clip=pymupdf.Rect(rect), dpi=200, alpha=False)
                        fp = fig_dir / f"fig_p{pno}_{cap['label'].replace(' ', '').lower()}.png"
                        pix.save(str(fp))
                        item["png"] = str(fp)
                        item["bbox"] = rect
                        item["width"], item["height"] = pix.width, pix.height
                    except Exception as e:  # pragma: no cover - environment dependent
                        item["error"] = f"render_failed: {e}"
                figures.append(item)
            else:
                tables.append({"label": cap["label"], "caption": cap["caption"],
                               "page": pno, "bbox": cap["bbox"]})
        for t in _extract_tables(page):
            t["label"] = None
            tables.append(t)

    # attach parsed rows to table captions on the same page (nearest bbox)
    for cap in [t for t in tables if t.get("caption")]:
        cand = [t for t in tables if t.get("rows") and t["page"] == cap["page"]]
        if cand:
            cb = cap["bbox"]
            cand.sort(key=lambda t: abs(t["bbox"][1] - cb[1]) + abs(t["bbox"][0] - cb[0]))
            if cand:
                cap["rows"] = cand[0]["rows"]
                cap["bbox"] = cand[0]["bbox"]
    tables = [t for t in tables if t.get("caption")] or [t for t in tables if t.get("rows")]

    full = "\n".join(p["text"] for p in pages)
    meta = {
        "title": (doc.metadata or {}).get("title") or "",
        "authors": (doc.metadata or {}).get("author") or "",
        "pages": len(pages),
        "word_count": len(full.split()),
        "has_cjk": bool(re.search(r"[\u4e00-\u9fff]", full)),
    }
    meta.update(_guess_title_abstract(pages))
    doc.close()

    src = {"file": str(pdf_path), "metadata": meta, "pages": pages,
           "figures": figures, "tables": tables, "full_text": full}
    _jdump(src, work / "source.json")
    return src


def _guess_title_abstract(pages):
    title, abstract = "", ""
    if not pages:
        return {"title": "", "abstract": "", "authors": ""}
    first = pages[0]["text"]
    lines = [l.strip() for l in first.splitlines() if l.strip()]
    title, authors = "", ""
    if lines:
        title = lines[0][:200]
        consumed = 1
        # a wrapped title continues on the next short line before the author block
        for nxt in lines[1:4]:
            if len(nxt.split()) <= 6 and "@" not in nxt and not re.search(r"\d", nxt) \
                    and "," not in nxt \
                    and not title.endswith((".", "?", "!")) and len(title) < 150:
                title = f"{title} {nxt}"
                consumed += 1
            else:
                break
        cand = []
        for ln in lines[consumed:consumed + 4]:
            low = ln.lower()
            if low.startswith("abstract") or len(ln) > 90:
                break
            if "@" in ln and len(ln.split()) < 3:
                continue
            cand.append(ln)
        authors = ", ".join(cand)[:200]
    m = re.search(r"(?is)abstract[\s.:]*(.{60,2200}?)(?:\n\s*(?:1\.?\s*introduction|keywords|index terms|I\.\s+INTRODUCTION))",
                  first)
    if m:
        abstract = _clean(m.group(1))
    else:
        m = re.search(r"(?is)abstract[\s.:]*(.{60,1600})", first)
        if m:
            abstract = _clean(m.group(1))
    return {"title": title, "abstract": abstract, "authors": authors}


# ------------------------------------------------------- sentences & anchoring
SENT_SPLIT = re.compile(r"(?<=[.!?。！？])\s+(?=[A-Z0-9(（\"“])")


def sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text or "")
    parts = [p.strip() for p in SENT_SPLIT.split(text) if p.strip()]
    return [p for p in parts if len(p) > 25]


def norm_for_match(s: str) -> str:
    s = s.lower()
    s = re.sub(r"[\u00ad\u200b]", "", s)
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff%]+", "", s)
    return s


class Locator:
    """Map a sentence back to (page, char span) in the source PDF."""

    def __init__(self, pages):
        self.pages = pages
        self.norm_pages = [(p["page"], norm_for_match(p["text"])) for p in pages]
        self.spans = []
        for p in pages:
            self.spans.append((p["page"], p["text"]))

    def find(self, quote: str, hint_page: int | None = None) -> dict:
        q = norm_for_match(quote)[:160]
        if not q:
            return {"page": None, "found": False}
        order = list(self.norm_pages)
        if hint_page:
            order.sort(key=lambda t: 0 if t[0] == hint_page else 1)
        for pno, hay in order:
            i = hay.find(q)
            if i >= 0:
                return {"page": pno, "found": True, "match": "normalized"}
        # fuzzy: longest common prefix of 60 chars
        for pno, hay in order:
            if q[:60] and q[:60] in hay:
                return {"page": pno, "found": True, "match": "prefix60"}
        return {"page": None, "found": False}
