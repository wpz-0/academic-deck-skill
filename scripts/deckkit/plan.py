"""Deck planning: turn extracted source material into a page-level plan.

The plan is the single source of truth for the build step *and* the artefact the
agent is supposed to edit. A heuristic planner guarantees that a usable deck
exists even when the model contributes nothing; the model then improves titles,
ordering and figure binding instead of writing a deck from scratch.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .source import FIG_RE, TAB_RE, Locator, norm_for_match, sentences
from .textfit import truncate_sentences

HEADING_RE = re.compile(
    r"^(abstract|introduction|background|related\s*work|preliminar\w*|methods?|methodology|"
    r"materials?\s+and\s+methods|approach|model|experiments?|experimental\s+setup|setup|"
    r"results?(\s+and\s+discussion)?|discussion|analysis|conclusions?|limitations|"
    r"future\s+work|acknowledg\w*|references)$", re.I)
NUMBERED_RE = re.compile(r"^\d+(\.\d+)*\.?\s+[A-Z][^.]{2,60}$")

ROLE_ORDER = ["title", "background", "gap", "method", "setup", "result",
              "result", "result", "discussion", "conclusion"]

ROLE_LABEL = {
    "title": "开场：题目与主张",
    "background": "背景：为什么值得研究",
    "gap": "问题：现有工作的缺口",
    "method": "方法：我们怎么做",
    "setup": "设置：数据、模型与评价协议",
    "result": "结果：一条被证据支撑的结论",
    "discussion": "讨论：限制与适用边界",
    "conclusion": "收束：带走的三句话",
    "table": "表格：关键数值对照",
    "section": "章节过渡页",
}


def _is_heading(line: str) -> bool:
    s = line.strip()
    if not s or len(s) > 72:
        return False
    if s.endswith((".", ",", ";", ":")) or s.count(" ") > 7:
        return False
    if HEADING_RE.match(s):
        return True
    return bool(NUMBERED_RE.match(s))


def sectionize(pages):
    out, cur = [], "front"
    for p in pages:
        for line in p["text"].splitlines():
            s = line.strip()
            if _is_heading(s):
                cur = re.sub(r"^\d+(\.\d+)*\.?\s*", "", s).strip().lower() or cur
            out.append({"page": p["page"], "line": s, "section": cur})
    return out


ROLE_SECTION = {
    "background": {"introduction", "background", "related work"},
    "gap": {"introduction", "background", "related work", "abstract"},
    "method": {"method", "methods", "methodology", "approach", "model",
               "materials and methods", "preliminaries"},
    "setup": {"experimental setup", "setup", "experiments", "experimental results",
              "materials and methods", "datasets", "implementation details"},
    "result": {"results", "results and discussion", "experiments", "analysis",
               "experimental results", "evaluation"},
    "discussion": {"discussion", "results and discussion", "limitations", "analysis"},
    "conclusion": {"conclusion", "conclusions", "discussion", "summary"},
}


def _is_caption(line: str) -> bool:
    return bool(FIG_RE.match(line) or TAB_RE.match(line))


def _is_tableish(line: str) -> bool:
    toks = line.split()
    if len(toks) < 4:
        return False
    nums = sum(1 for t in toks if re.fullmatch(r"[\d.,%]+", t))
    return nums >= max(3, len(toks) * 0.5)


def _page_sentences(pages, loc_lines, skip_first_page=True):
    """Sentences with (page, section, quote). Headings, captions, table rows and
    the title block are skipped as content."""
    per_page = {}
    for p in pages:
        per_page[p["page"]] = [l for l in loc_lines if l["page"] == p["page"]]
    result = []
    for p in pages:
        if skip_first_page and p["page"] == 1:
            continue
        body_lines = [l["line"] for l in per_page[p["page"]]
                      if not _is_heading(l["line"]) and not _is_caption(l["line"])
                      and not _is_tableish(l["line"])]
        text = " ".join(body_lines)
        for s in sentences(text):
            if len(s.split()) < 5:
                continue
            if "@" in s or "University" in s:
                continue
            if len(re.findall(r"\d+(?:\.\d+)?", s)) > 6:  # table row, not a claim
                continue
            sec = "front"
            head = s[:40]
            for l in per_page[p["page"]]:
                if head[:25] and head[:25] in l["line"]:
                    sec = l["section"]
                    break
            result.append({"page": p["page"], "section": sec, "text": s})
    return result


def _score(s: dict, role: str) -> float:
    t, sec = s["text"].lower(), s["section"]
    sc = 0.0
    allowed = ROLE_SECTION.get(role)
    if allowed is not None:
        sc += 7 if sec in allowed else -7
    if role in ("result",) and re.search(r"\d", t):
        sc += 3
    if role in ("result",) and re.search(r"outperform|improve|achieve|increase|reduce|"
                                          r"decrease|accuracy|f1|bleu|auc|precision|recall|"
                                          r"significant|better|faster|higher|lower", t):
        sc += 3
    if role in ("gap", "background") and re.search(
            r"however|remain|challenge|difficult|limit|cannot|lack|but|issue|"
            r"unclear|despite|fail", t):
        sc += 3
    if role in ("gap",) and re.search(r"we propose|we present|we introduce|in this (paper|work|"
                                      r"letter)|this paper|we show|we demonstrate", t):
        sc += 3
    if role in ("method",) and re.search(
            r"we (use|train|adopt|design|propose|build|employ|introduce)|our (model|method|"
            r"approach)|consists of|is composed of|defined as", t):
        sc += 3
    if role in ("setup",) and re.search(
            r"dataset|benchmark|baseline|hyperparameter|learning rate|batch|epoch|"
            r"gpu|hours|split|train|evaluation metric|protocol", t):
        sc += 3
    if role in ("discussion",) and re.search(
            r"limitation|future work|however|fail|cannot|do not|not address|"
            r"assumption|broader impact|threats to validity", t):
        sc += 3
    if role in ("conclusion",) and re.search(
            r"we (have )?(show|present|propose|demonstrate|find|conclude)|in summary|"
            r"overall|takeaway|in conclusion", t):
        sc += 3
    if role in ("background",) and sec in ("introduction", "background", "front"):
        sc += 2
    if role in ("method", "setup") and sec in ("method", "methods", "methodology", "approach",
                                              "model", "materials and methods", "experimental setup",
                                              "setup", "experiments"):
        sc += 2
    if role in ("result", "discussion") and sec in ("results", "results and discussion",
                                                   "experiments", "discussion", "analysis"):
        sc += 2
    if role == "conclusion" and sec.startswith("conclusion"):
        sc += 4
    if 60 <= len(s["text"]) <= 210:
        sc += 1.5
    elif len(s["text"]) > 260:
        sc -= 2
    if len(s["text"]) < 45:
        sc -= 2
    return sc


def _pick(pool, role, n, used):
    cands = [s for s in pool if id(s) not in used]
    scored = sorted(((_score(s, role), s) for s in cands), key=lambda t: -t[0])
    good = [s for sc, s in scored if sc >= 0]
    rest = [s for sc, s in scored if sc < 0]
    ordered = good + rest
    out = []
    for c in ordered:
        if len(out) >= n:
            break
        # avoid near-duplicate sentences
        if any(norm_for_match(c["text"])[:50] == norm_for_match(o["text"])[:50] for o in out):
            continue
        out.append(c)
        used.add(id(c))
    if not out and cands:  # section detection failed -> fall back to positional order
        out = cands[:n]
        for c in out:
            used.add(id(c))
    return out


def _claim_title(text: str, role: str, max_len: int = 78) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    t = re.sub(r"^(however|therefore|thus|in addition|moreover|furthermore|specifically)[,:\s]+", "", t,
               flags=re.I)
    if role in ("result", "setup") and len(t) > max_len:
        cut = t[:max_len]
        m = max([cut.rfind(ch) for ch in (",", ";", " ", "，", "；")])
        t = cut[:m].rstrip(" ,;，；") if m > 30 else cut.rstrip()
    t = t.rstrip(".。")
    if t and t[0].islower():
        t = t[0].upper() + t[1:]
    return t[:110] if t else ROLE_LABEL.get(role, role)


def parse_slide_count(value, default: int = 10) -> tuple[int, int]:
    if isinstance(value, dict):
        lo, hi = value.get("min"), value.get("max")
        return int(lo or default), int(hi or lo or default)
    if isinstance(value, (int, float)):
        return int(value), int(value)
    if isinstance(value, str):
        m = re.match(r"^\s*(\d+)\s*[-–~至]\s*(\d+)", value)
        if m:
            return int(m.group(1)), int(m.group(2))
        m = re.search(r"(\d+)", value)
        if m:
            return int(m.group(1)), int(m.group(1))
    return default, default


def _roles_for(n: int) -> list[str]:
    base = ["title", "background", "gap", "method", "setup"]
    tail = ["discussion", "conclusion"]
    n_res = max(1, n - len(base) - len(tail))
    return base + ["result"] * n_res + tail


def _drop_weak(bullets: list[str], title: str) -> list[str]:
    """Remove bullets that merely repeat the title or only point at a figure."""
    tn = norm_for_match(title)[:45]
    out = []
    for b in bullets:
        bn = norm_for_match(b)
        if tn and (bn.startswith(tn[:30]) or bn[:45] == tn):
            continue
        if re.match(r"^(figure|fig\.|table|图|表)\s*\d+\s*(shows?|compares?|reports?|"
                    r"presents?|illustrates?|gives?)\b", b.strip(), re.I):
            continue
        if re.match(r"^(see|as shown in)\s+(figure|fig\.|table)\b", b.strip(), re.I):
            continue
        out.append(b)
    return out


def build_auto_plan(source: dict, case: dict, task_text: str = "") -> dict:
    pages = source["pages"]
    pool = _page_sentences(pages, sectionize(pages))
    used: set[int] = set()
    lo, hi = parse_slide_count(case["constraints"].get("slide_count") or
                               case["constraints"].get("max_slides"), 10)
    if lo == hi:
        target = lo
    else:
        target = min(max(lo, 6), max(hi, 6))
    target = max(4, min(target, 16))
    roles = _roles_for(target)

    meta = source["metadata"]
    figures = [f for f in source["figures"] if f.get("png")]
    title_fig = None
    for f in figures:
        if re.search(r"overview|framework|architecture|pipeline|schematic", f.get("caption", ""), re.I):
            title_fig = f
            break
    tabs = [t for t in source.get("tables", []) if t.get("rows")]
    if tabs and roles.count("result") >= 2:
        roles[max(i for i, r in enumerate(roles) if r == "result")] = "table"

    def make_slide(role: str) -> dict:
        if role == "title":
            return {"role": "title", "title": meta.get("title") or "Academic presentation",
                    "subtitle": meta.get("authors") or "", "bullets": [],
                    "notes": "开场：一句话说明这篇工作解决了什么问题、为什么与听众相关。",
                    "evidence": [], "layout_hint": "title"}
        if role == "table":
            t = tabs[0]
            return {"role": "table",
                    "title": f"关键数值对照（{t.get('label') or 'Table'}，原文 p.{t['page']}）",
                    "bullets": [], "table": {"page": t["page"], "label": t.get("label")},
                    "notes": "逐列解释指标含义；数字直接取自原文表格，不做四舍五入。",
                    "evidence": [{"page": t["page"], "quote": (t.get("caption") or "")[:200],
                                  "supports": "table"}], "layout_hint": "table"}
        picks = _pick(pool, role, 3, used)
        title = _claim_title(picks[0]["text"], role) if picks else ROLE_LABEL.get(role, role)
        bullets = _drop_weak(truncate_sentences([p["text"] for p in picks]), title)
        keep = [p for p in picks if p["text"][:60] in " ".join(bullets)]
        slide = {
            "role": role,
            "title": title,
            "bullets": bullets,
            "notes": "",
            "evidence": [{"page": p["page"], "quote": p["text"][:220],
                          "supports": p["text"][:60], "section": p["section"]} for p in keep],
            "layout_hint": "figure_right" if role == "result" else "content",
        }
        if role == "method" and title_fig is not None:
            slide["figure"] = {"label": title_fig["label"], "page": title_fig["page"]}
            slide["layout_hint"] = "figure_right"
        elif role == "result" and figures:
            taken = {s.get("figure", {}).get("label") for s in slides if s.get("figure")}
            cand = next((f for f in figures if f is not title_fig and f["label"] not in taken), None)
            if cand is not None:
                slide["figure"] = {"label": cand["label"], "page": cand["page"]}
        return slide

    slides = []
    for role in roles:
        slides.append(make_slide(role))
    plan = {
        "schema": "academic-deck/plan@1",
        "case_id": case.get("case_id"),
        "deck_title": (case["constraints"].get("deck_title") or meta.get("title") or
                       "Academic presentation"),
        "subtitle": meta.get("authors") or "",
        "audience": case["constraints"].get("audience") or "组会/同行评审",
        "language": case["constraints"].get("language") or
                    ("zh" if meta.get("has_cjk") else "en"),
        "slide_count": len(slides),
        "slides": slides,
        "planner": "heuristic",
    }
    return plan


# ------------------------------------------------------------------ validation
def validate_plan(plan: dict, source: dict) -> list[dict]:
    issues = []
    slides = plan.get("slides") or []
    if not slides:
        issues.append({"level": "error", "code": "no_slides", "msg": "plan has no slides"})
        return issues
    loc = Locator(source["pages"])
    num_re = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?%?")
    full = norm_for_match(source.get("full_text", ""))
    for i, s in enumerate(slides, 1):
        if not (s.get("title") or "").strip():
            issues.append({"level": "error", "code": "empty_title", "slide": i})
        if s.get("role") not in ROLE_LABEL:
            issues.append({"level": "warn", "code": "unknown_role", "slide": i,
                           "msg": s.get("role")})
        if s.get("role") != "title" and not s.get("bullets") and not s.get("figure") \
                and not s.get("table"):
            issues.append({"level": "warn", "code": "empty_slide", "slide": i})
        for ev in s.get("evidence", []) or []:
            q = ev.get("quote") or ""
            if q:
                r = loc.find(q, ev.get("page"))
                if not r.get("found"):
                    issues.append({"level": "warn", "code": "evidence_unresolved",
                                   "slide": i, "quote": q[:60]})
                    ev["resolved"] = False
                else:
                    ev["resolved"] = True
                    ev["page"] = r.get("page", ev.get("page"))
            for n in num_re.findall(q or ""):
                if n and norm_for_match(n) not in full:
                    issues.append({"level": "error", "code": "number_not_in_source",
                                   "slide": i, "number": n})
        for b in s.get("bullets", []) or []:
            for n in num_re.findall(b or ""):
                if n and norm_for_match(n) not in full:
                    issues.append({"level": "error", "code": "number_not_in_source",
                                   "slide": i, "number": n, "text": b[:60]})
        if len(s.get("bullets") or []) > 5:
            issues.append({"level": "warn", "code": "too_many_bullets", "slide": i})
    labels = {f["label"] for f in source.get("figures", [])}
    for i, s in enumerate(slides, 1):
        fig = s.get("figure") or {}
        if fig.get("label") and fig["label"] not in labels:
            issues.append({"level": "error", "code": "unknown_figure", "slide": i,
                           "label": fig["label"]})
    return issues


def plan_to_markdown(plan: dict) -> str:
    lines = [f"# deck plan — {plan.get('deck_title','')}", "",
             f"audience: {plan.get('audience')} | slides: {plan.get('slide_count')} | "
             f"language: {plan.get('language')}", ""]
    for i, s in enumerate(plan.get("Slides") or [], 1):
        lines.append(f"## {i}. [{s.get('role')}] {s.get('title','')}")
        for b in s.get("bullets") or []:
            lines.append(f"- {b}")
        if s.get("figure"):
            lines.append(f"- FIGURE: {s['figure'].get('label')} (p.{s['figure'].get('page')})")
        if s.get("table"):
            lines.append(f"- TABLE: {s['table'].get('label')} (p.{s['table'].get('page')})")
        if s.get("notes"):
            lines.append(f"- NOTES: {s['notes']}")
        for ev in s.get("evidence") or []:
            lines.append(f"  - evidence p.{ev.get('page')}: {ev.get('quote','')[:100]}")
        lines.append("")
    return "\n".join(lines)


def load_plan(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    plan = json.loads(p.read_text(encoding="utf-8"))
    plan.setdefault("schema", "academic-deck/plan@1")
    plan.setdefault("slides", [])
    for s in plan["slides"]:
        s.setdefault("bullets", [])
        s.setdefault("evidence", [])
        s.setdefault("role", "content")
        s.setdefault("layout_hint", "content")
    return plan
