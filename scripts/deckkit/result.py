"""Contract-aware result.json writer.

The organiser's case.json carries an output contract. We always emit the full
standard payload *and* guarantee that every contract key exists, filling unknown
keys with an honest "not available" marker instead of silently dropping them.
"""
from __future__ import annotations

import json
from pathlib import Path


def contract_keys(raw) -> list[str]:
    if raw is None:
        return []
    keys: list[str] = []
    if isinstance(raw, str):
        raw = [raw]
    if isinstance(raw, dict):
        # {key: description} or {"fields": [...]}
        if isinstance(raw.get("fields"), list):
            raw = raw["fields"]
        elif isinstance(raw.get("required"), list):
            raw = raw["required"] + raw.get("optional", [])
        else:
            return list(raw.keys())
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                for k in ("key", "name", "field", "id", "path"):
                    if isinstance(item.get(k), str):
                        keys.append(item[k])
                        break
    out = []
    for k in keys:
        k = k.strip()
        if k and k not in out:
            out.append(k)
    return out


ALIASES = {
    "case_id": ["case_id", "caseId", "id", "case"],
    "status": ["status", "state", "result_status"],
    "deck": ["deck", "presentation", "pptx", "pptx_path", "editable_deck",
             "presentation_file", "output_pptx", "slides", "slide_deck"],
    "pdf": ["pdf", "pdf_path", "exported_pdf", "export", "rendered_pdf"],
    "previews": ["previews", "preview_images", "png", "images", "rendered_pages"],
    "slides": ["slides", "slide_plan", "page_structure", "pages", "slide_structure"],
    "evidence_map": ["evidence_map", "evidence", "page_evidence", "source_map",
                     "evidence_mapping", "citations"],
    "verification": ["verification", "fact_check", "checks", "validation"],
    "render": ["render", "render_check", "render_report", "export_check"],
    "versions": ["versions", "version_history", "version", "change_records", "change_log"],
    "uncertainty": ["uncertainty", "uncertainties", "limitations", "caveats", "limits"],
    "sources": ["sources", "source_files", "inputs", "input_files", "references"],
    "notes": ["notes", "speaker_notes", "notes_text"],
    "metrics": ["metrics", "statistics", "stats", "counts"],
}


def _lookup(payload: dict, key: str):
    for alias in ALIASES.get(key, [key]):
        if alias in payload:
            return payload[alias], True
    # fuzzy: contract key is a substring of a payload key or vice versa
    lk = key.lower()
    for pk, pv in payload.items():
        if lk and (lk in pk.lower() or pk.lower() in lk) and len(lk) > 3:
            return pv, True
    return None, False


def build_result(case: dict, payload: dict) -> dict:
    result = dict(payload)
    result["case_id"] = case.get("case_id")
    missing = []
    for key in contract_keys(case.get("output_contract_raw")):
        if key in result:
            continue
        val, found = _lookup(payload, key)
        if found:
            result[key] = val
        else:
            result[key] = {"status": "not_available",
                           "reason": "该字段未由本次运行产生；见 status 与 uncertainty"}
            missing.append(key)
    result["_contract"] = {"keys": contract_keys(case.get("output_contract_raw")),
                           "filled_by_alias": [k for k in contract_keys(
                               case.get("output_contract_raw")) if k not in missing],
                           "unfilled": missing}
    return result


def write_result(result: dict, out_dir: Path) -> str:
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / "result.json"
    p.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                 encoding="utf-8")
    return str(p)


def write_result_md(result: dict, out_dir: Path) -> str:
    deck = result.get("deck") or {}
    slides = deck.get("slides") if isinstance(deck, dict) else None
    lines = ["# 运行结果摘要 / Result summary", "",
             f"- case_id: `{result.get('case_id')}`",
             f"- status: **{result.get('status')}**",
             f"- 可编辑演示稿: `{deck.get('pptx') if isinstance(deck, dict) else deck}`",
             f"- 页数: {deck.get('slide_count') if isinstance(deck, dict) else 'n/a'}"]
    pdf = result.get("pdf")
    if isinstance(pdf, dict):
        lines.append(f"- 导出 PDF: `{pdf.get('path') or pdf.get('pdf')}`（{pdf.get('status', '')}）")
    ver = result.get("verification") or {}
    if isinstance(ver, dict):
        t = ver.get("totals", {})
        lines += [f"- 事实核验: {ver.get('status')}（未找到数字 {t.get('missing', 0)}，"
                  f"取整 {t.get('rounded', 0)}）"]
    if isinstance(slides, list):
        lines += ["", "## 页级结构", "", "| # | 角色 | 主张/标题 | 证据 |", "|---|---|---|---|"]
        for s in slides:
            ev = s.get("evidence") or []
            evs = ", ".join(f"p.{e.get('page')}" for e in ev[:3]) if ev else "—"
            lines.append(f"| {s.get('index')} | {s.get('role')} | "
                         f"{(s.get('title') or '')[:48]} | {evs} |")
    unc = result.get("uncertainty") or []
    if isinstance(unc, list) and unc:
        lines += ["", "## 不确定性 / 限制", ""] + [f"- {u}" for u in unc]
    p = out_dir / "RESULT.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return str(p)
