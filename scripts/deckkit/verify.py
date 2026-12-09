"""Fact grounding: every number, figure label and citation on a slide must be
traceable to the source material.

Three verdicts per number:
  exact    - the token appears verbatim in the paper
  rounded  - the paper contains the same value at higher precision (e.g. 12.34% -> 12.3%)
  missing  - no evidence found -> must be fixed or explicitly marked as uncertain
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .source import norm_for_match

NUM_RE = re.compile(r"(?<![\w.])[-−+]?\d+(?:[.,]\d+)?(?:\s*%|％)?")
BRACKET_RE = re.compile(r"\[(\d+(?:\s*[,，-]\s*\d+)*)\]")


def _norm_num(tok: str) -> str:
    t = tok.replace("−", "-").replace("＋", "+").replace("％", "%")
    t = t.replace(" ", "").replace(",", "")
    return t


def _numbers_in(text: str) -> list[str]:
    return [m.group(0) for m in NUM_RE.finditer(text or "")]


def _source_numbers(full_text: str) -> tuple[set, list]:
    exact = set()
    vals = []
    for tok in _numbers_in(full_text):
        n = _norm_num(tok)
        if not n:
            continue
        exact.add(n)
        try:
            vals.append(float(n.rstrip("%")))
        except ValueError:
            pass
    return exact, vals


def check_slide_numbers(slide_text: str, src_exact: set, src_vals: list) -> list[dict]:
    out = []
    for tok in _numbers_in(slide_text):
        n = _norm_num(tok)
        if not n or len(n.replace(".", "").replace("%", "").replace("-", "")) < 2:
            # single digits are usually ordinals / list markers, not data
            verdict = "exact" if n in src_exact else "ignored"
            out.append({"token": tok, "verdict": verdict})
            continue
        if n in src_exact:
            out.append({"token": tok, "verdict": "exact"})
            continue
        try:
            v = float(n.rstrip("%"))
        except ValueError:
            out.append({"token": tok, "verdict": "missing"})
            continue
        hit = None
        for sv in src_vals:
            if abs(sv - v) <= max(abs(v) * 0.005, 0.05) and f"{sv:g}" != f"{v:g}":
                hit = sv
                break
        out.append({"token": tok, "verdict": "rounded" if hit is not None else "missing",
                    "nearest": hit})
    return out


def verify(plan: dict, source: dict) -> dict:
    src_exact, src_vals = _source_numbers(source.get("full_text", ""))
    full_norm = norm_for_match(source.get("full_text", ""))
    fig_labels = {f.get("label") for f in source.get("figures", []) if f.get("label")}
    tab_labels = {t.get("label") for t in source.get("tables", []) if t.get("label")}
    ref_nums = set()
    for m in BRACKET_RE.finditer(source.get("full_text", "")):
        for part in re.split(r"[,，]", m.group(1)):
            if part.strip().isdigit():
                ref_nums.add(int(part.strip()))

    per_slide, totals = [], {"exact": 0, "rounded": 0, "missing": 0, "ignored": 0,
                             "bad_figure": 0, "bad_table": 0, "bad_citation": 0}
    for i, s in enumerate(plan.get("slides") or [], 1):
        texts = [s.get("title", "")] + list(s.get("bullets") or [])
        if s.get("notes"):
            texts.append(s["notes"])
        blob = "\n".join(texts)
        nums = check_slide_numbers(blob, src_exact, src_vals)
        for n in nums:
            totals[n["verdict"]] = totals.get(n["verdict"], 0) + 1
        fig = (s.get("figure") or {}).get("label")
        bad_fig = bool(fig and fig not in fig_labels)
        tab = (s.get("table") or {}).get("label")
        bad_tab = bool(tab and tab not in tab_labels)
        bad_cit = []
        for m in BRACKET_RE.finditer(blob):
            for part in re.split(r"[,，]", m.group(1)):
                if part.strip().isdigit() and int(part.strip()) not in ref_nums:
                    bad_cit.append(m.group(0))
        if bad_fig:
            totals["bad_figure"] += 1
        if bad_tab:
            totals["bad_table"] += 1
        totals["bad_citation"] += len(bad_cit)
        per_slide.append({
            "slide": i, "role": s.get("role"),
            "missing_numbers": [n for n in nums if n["verdict"] == "missing"],
            "rounded_numbers": [n for n in nums if n["verdict"] == "rounded"],
            "unknown_figure": fig if bad_fig else None,
            "unknown_table": tab if bad_tab else None,
            "unknown_citations": bad_cit,
        })
    hard = totals["missing"] + totals["bad_figure"] + totals["bad_table"] + \
        totals["bad_citation"]
    return {
        "totals": totals,
        "hard_issues": hard,
        "status": "pass" if hard == 0 else ("warn" if totals["missing"] <= 2 else "fail"),
        "slides": per_slide,
        "method": "numeric tokens matched against the extracted PDF text; rounded values "
                  "reported separately; figure/table labels and bracketed citations checked "
                  "against the source label sets",
    }


def write_report(verification: dict, path: Path) -> str:
    lines = ["# 事实核验报告 / Fact-grounding report", "",
             f"- 结论: **{verification['status']}**", 
             f"- 数字: 精确 {verification['totals']['exact']} / 四舍五入 "
             f"{verification['totals']['rounded']} / 未找到 {verification['totals']['missing']}",
             f"- 图注错误 {verification['totals']['bad_figure']}，表格引用错误 "
             f"{verification['totals']['bad_table']}，引用编号错误 "
             f"{verification['totals']['bad_citation']}", ""]
    for s in verification["slides"]:
        issues = []
        if s["missing_numbers"]:
            issues.append("未找到数字: " + ", ".join(n["token"] for n in s["missing_numbers"]))
        if s["rounded_numbers"]:
            issues.append("取整: " + ", ".join(n["token"] for n in s["rounded_numbers"]))
        if s["unknown_figure"]:
            issues.append(f"未知图 {s['unknown_figure']}")
        if s["unknown_table"]:
            issues.append(f"未知表 {s['unknown_table']}")
        if s["unknown_citations"]:
            issues.append("未知引用 " + ", ".join(s["unknown_citations"]))
        if issues:
            lines.append(f"- p.{s['slide']} [{s['role']}]: " + "；".join(issues))
    lines += ["", "核验方法: " + verification["method"]]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return "\n".join(lines)
