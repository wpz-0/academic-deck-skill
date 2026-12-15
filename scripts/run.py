#!/usr/bin/env python3
"""One-command entry point for the academic-deck skill.

  python scripts/run.py --input /input --work /app/work --out /app/output
  python scripts/run.py ... --plan /app/work/plan.json      # use an authored plan
  python scripts/run.py ... --mode adapt                    # rewrite a starting deck
  python scripts/run.py ... --revise /app/work/edits.json   # new version + diff

Exit code 0 means "a result.json was written"; read `status` inside it
(complete / partial / failed) instead of trusting the exit code.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from deckkit import build as builder  # noqa: E402
from deckkit import deckops, plan as planner, render, result as resultkit, verify  # noqa: E402
from deckkit.source import (discover_materials, extract_pdf, load_case,  # noqa: E402
                            read_task_md)


class Log:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(path, "a", encoding="utf-8")

    def __call__(self, msg: str):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        print(line, flush=True)
        self.f.write(line + "\n")
        self.f.flush()

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def sanitize_plan(plan: dict, source: dict, log) -> list[dict]:
    """Drop references the source cannot support instead of failing the build."""
    issues = planner.validate_plan(plan, source)
    fig_labels = {f.get("label") for f in source.get("figures", [])}
    for i, s in enumerate(plan.get("slides") or [], 1):
        fig = s.get("figure") or {}
        if fig.get("label") and fig["label"] not in fig_labels:
            log(f"plan: drop unknown figure {fig['label']} on slide {i}")
            s.pop("figure", None)
    hard = [i for i in issues if i.get("level") == "error" and
            i.get("code") not in ("unknown_figure", "number_not_in_source")]
    if hard:
        log(f"plan: {len(hard)} hard issue(s) remain: {hard[:3]}")
    return issues


def stage(name, log, fn, errors, *a, **kw):
    t0 = time.time()
    log(f"== {name} ==")
    try:
        out = fn(*a, **kw)
        log(f"== {name} done in {time.time() - t0:.1f}s")
        return out
    except Exception as e:
        tb = traceback.format_exc()[-1200:]
        log(f"!! {name} failed: {e}\n{tb}")
        errors.append({"stage": name, "error": str(e)[:400], "trace": tb})
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build an evidence-mapped academic deck.")
    ap.add_argument("--input", default="/input", help="dir containing case.json / task.md")
    ap.add_argument("--case", default=None, help="explicit path to case.json")
    ap.add_argument("--task-md", default=None)
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--plan", default=None, help="plan.json to build from (skips heuristic)")
    ap.add_argument("--emit-plan", default=None, help="write the heuristic plan here and exit")
    ap.add_argument("--mode", default="build", choices=["build", "adapt"])
    ap.add_argument("--revise", default=None, help="edits.json applied to the built deck")
    ap.add_argument("--template", default=None, help="override the .pptx master template")
    ap.add_argument("--slides", type=int, default=None, help="override slide count")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--max-seconds", type=float, default=780.0,
                    help="soft budget; render/preview are skipped when exceeded")
    args = ap.parse_args(argv)

    t_start = time.time()
    work = Path(args.work)
    out = Path(args.out)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    log = Log(work / "run.log")
    log(f"academic-deck start {now()} pid={os.getpid()}")
    errors: list[dict] = []
    versions = work / "versions"
    versions.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------------- inputs
    input_dir = Path(args.input)
    case_path = Path(args.case) if args.case else input_dir / "case.json"
    if not case_path.exists():
        cands = list(input_dir.rglob("case.json")) if input_dir.exists() else []
        case_path = cands[0] if cands else case_path
    case = load_case(case_path) if case_path.exists() else {
        "case_id": input_dir.name, "constraints": {}, "output_contract_raw": None,
        "_dir": str(input_dir), "raw": {}}
    if args.slides:
        case["constraints"]["slide_count"] = args.slides
    task_md = Path(args.task_md) if args.task_md else None
    task_text = task_md.read_text(encoding="utf-8", errors="replace") if task_md and task_md.exists() \
        else read_task_md(input_dir, case)
    mats = discover_materials(input_dir, case)
    pdf = None
    for c in (input_dir / "paper.pdf", input_dir / "reference" / "paper.pdf"):
        if c.exists():
            pdf = c
    pdf = pdf or (mats["pdf"][0] if mats["pdf"] else None)
    log(f"case={case.get('case_id')} pdf={pdf} pptx={[str(p) for p in mats['pptx']]} "
        f"task_md_chars={len(task_text)}")

    def write_partial(status, extra=None):
        payload = {"case_id": case.get("case_id"), "status": status,
                   "started_at": now(), "input": {"case_json": str(case_path),
                                                  "pdf": str(pdf) if pdf else None},
                   "stages_failed": errors, "uncertainty": []}
        if extra:
            payload.update(extra)
        res = resultkit.build_result(case, payload)
        resultkit.write_result(res, out)
        return res

    if pdf is None:
        write_partial("failed", {"error": "no_pdf_found",
                                 "hint": "place the paper PDF under the input directory "
                                         "(paper.pdf or reference/paper.pdf)"})
        log("no PDF found -> result.json status=failed")
        return 0

    source = stage("extract_pdf", log, extract_pdf, errors, pdf, work)
    if source is None:
        write_partial("failed", {"error": "pdf_extraction_failed"})
        return 0
    meta = source["metadata"]
    log(f"source: {meta['pages']} pages, {len(source['figures'])} figures, "
        f"{len(source['tables'])} tables, title={meta['title'][:60]!r}")
    write_partial("in_progress", {"source": {
        "pdf": str(pdf), "pages": meta["pages"], "figures": len(source["figures"]),
        "tables": len(source["tables"]), "title": meta["title"]}})

    # ------------------------------------------------------------------ plan
    if args.plan and Path(args.plan).exists():
        plan = planner.load_plan(args.plan)
        plan["planner"] = "model"
        log(f"plan loaded from {args.plan}: {len(plan['slides'])} slides")
    else:
        plan = stage("plan_deck", log, planner.build_auto_plan, errors, source, case, task_text)
        if plan is None:
            write_partial("failed", {"error": "planning_failed"})
            return 0
        (work / "plan.auto.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2),
                                             encoding="utf-8")
        log(f"heuristic plan: {len(plan['slides'])} slides")
    if args.emit_plan:
        Path(args.emit_plan).write_text(json.dumps(plan, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
        log(f"plan written to {args.emit_plan}")
        return 0

    plan_issues = sanitize_plan(plan, source, log)
    (work / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    (work / "plan.md").write_text(planner.plan_to_markdown(plan), encoding="utf-8")

    # ----------------------------------------------------------------- build
    template = args.template
    if not template:
        for p in mats["pptx"]:
            if "template" in p.name.lower() or "master" in p.name.lower():
                template = str(p)
                break
    starting_deck = None
    for p in mats["pptx"]:
        if p.name.lower().startswith(("deck", "slides", "start", "base")) or \
                ("template" not in p.name.lower() and "master" not in p.name.lower()):
            starting_deck = str(p)
    if args.mode == "adapt" and starting_deck is None and mats["pptx"]:
        starting_deck = str(mats["pptx"][0])
    if starting_deck and template and starting_deck == template:
        starting_deck = None
    if starting_deck and args.mode == "build" and not args.plan and len(mats["pptx"]) == 1:
        # a single pptx with real content is a starting deck, not an empty master
        try:
            from pptx import Presentation
            if len(Presentation(starting_deck).slides) > 0:
                args.mode = "adapt"
        except Exception:
            pass

    change_log = []
    deck_path = None
    slide_meta = []
    if args.mode == "adapt" and starting_deck:
        def _adapt():
            from pptx import Presentation
            prs = Presentation(starting_deck)
            inv = deckops.inventory(starting_deck)
            log(f"starting deck: {len(inv['slides'])} slides, layouts={inv['masters'][0]['layouts'][:4] if inv['masters'] else []}")
            changes = deckops.adapt_starting_deck(prs, plan, None)
            p = out / "deck.pptx"
            prs.save(str(p))
            return str(p), changes, inv
        r = stage("adapt_deck", log, _adapt, errors)
        if r:
            deck_path, changes, _inv = r
            change_log.append({"version": 1, "at": now(), "action": "adapt",
                               "mode": args.mode, "slides": len(plan["slides"]),
                               "file": "deck.pptx", "changes": changes})
    if deck_path is None:
        def _build():
            b = builder.DeckBuilder(source, plan, template, out, work)
            return b.build()
        r = stage("build_deck", log, _build, errors)
        if r:
            deck_path, slide_meta = r
    if deck_path is None:
        write_partial("failed", {"error": "build_failed"})
        return 0
    shutil.copy2(deck_path, versions / "deck_v001.pptx")
    if not change_log:
        change_log.append({"version": 1, "at": now(), "action": "build",
                           "mode": args.mode, "slides": len(plan["slides"]),
                           "file": "deck.pptx"})
    log(f"deck built: {deck_path} ({Path(deck_path).stat().st_size // 1024} KB)")

    # -------------------------------------------------------------- verify
    verification = stage("verify_facts", log, verify.verify, errors, plan, source) or \
        {"status": "not_run", "totals": {}, "slides": [], "hard_issues": -1}
    (work / "verification.json").write_text(json.dumps(verification, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
    verify.write_report(verification, out / "VERIFICATION.md")
    log(f"verification: {verification['status']} hard={verification['hard_issues']}")

    # -------------------------------------------------------------- render
    render_info = {"status": "skipped", "pdf": None, "previews": [], "checks": {}}
    if not args.no_render and (time.time() - t_start) < args.max_seconds:
        def _render():
            info = {"status": "pending", "pdf": None, "previews": [], "checks": {}}
            exp = render.export_pdf(Path(deck_path), out / "rendered")
            info["export"] = exp
            if exp.get("ok"):
                pngs = render.pdf_to_png(exp["pdf"], out / "preview")
                info.update({"status": "ok", "pdf": exp["pdf"], "previews": pngs})
                info["checks"]["png_edges"] = render.check_png_edges(pngs)
            else:
                fb = render.render_pdf_from_pptx(Path(deck_path), out / "rendered")
                info["fallback"] = fb
                if fb.get("ok"):
                    pngs = render.pdf_to_png(fb["pdf"], out / "preview")
                    info.update({"status": "fallback", "pdf": fb["pdf"],
                                 "previews": pngs,
                                 "error": exp.get("error"), "hint": exp.get("hint")})
                    info["checks"]["png_edges"] = render.check_png_edges(pngs)
                else:
                    ap = render.approx_preview(deck_path, out / "preview_approx")
                    info.update({"status": "approximate", "previews": ap,
                                 "error": exp.get("error"), "hint": exp.get("hint")})
            info["checks"]["geometry"] = render.check_geometry(deck_path)
            fonts = render.collect_fonts(deck_path)
            info["fonts"] = {"used": fonts,
                             "system": sorted(__import__("deckkit.textfit", fromlist=["x"])
                                              .system_font_families())}
            return info
        rr = stage("render", log, _render, errors)
        if rr:
            render_info = rr
    else:
        render_info = {"status": "skipped", "reason": "budget_exhausted_or_disabled",
                       "pdf": None, "previews": [], "checks": {}}
    log(f"render: {render_info.get('status')}")

    # -------------------------------------------------------------- revise
    if args.revise and Path(args.revise).exists():
        def _revise():
            from pptx import Presentation
            spec = json.loads(Path(args.revise).read_text(encoding="utf-8"))
            prs = Presentation(deck_path)
            edits = spec.get("edits", spec if isinstance(spec, list) else [])
            log_rows = deckops.apply_edits(prs, edits)
            p2 = out / "deck_v2.pptx"
            prs.save(str(p2))
            shutil.copy2(p2, versions / f"deck_v{len(list(versions.glob('*.pptx'))) + 1:03d}.pptx")
            return str(p2), log_rows, len(prs.slides)
        rv = stage("revise", log, _revise, errors)
        if rv:
            deck2, log_rows, n2 = rv
            change_log.append({"version": 2, "at": now(), "action": "revise",
                               "edits": log_rows, "file": "deck_v2.pptx", "slides": n2})
            (out / "CHANGES.md").write_text(
                "# 修改记录 / Change log\n\n" + "\n".join(
                    f"- v{c['version']} {c['at']} {c['action']}: "
                    + (f"{len(c['changes'])} 处页级改动" if c.get("changes") else
                       json.dumps(c.get("edits", ""), ensure_ascii=False)[:300])
                    for c in change_log), encoding="utf-8")
            deck_path = deck2

    # -------------------------------------------------------------- result
    fig_used = [s.get("figure", {}).get("label") for s in plan["slides"] if s.get("figure")]
    ev_total = sum(len(s.get("evidence") or []) for s in plan["slides"])
    ev_ok = sum(1 for s in plan["slides"] for e in (s.get("evidence") or [])
                if e.get("resolved"))
    hard = verification.get("hard_issues", 0)
    status = "complete"
    reasons = []
    if render_info.get("status") in ("approximate", "skipped"):
        status = "partial"
        reasons.append("no_real_pdf_export" if render_info.get("status") == "approximate"
                       else "render_skipped")
    if hard and hard > 0:
        status = "partial"
        reasons.append(f"fact_issues={hard}")
    if any(s.get("status", "").startswith("error") for s in slide_meta):
        status = "partial"
        reasons.append("slide_build_errors")
    if errors:
        status = "partial"
        reasons.append("stage_errors")

    uncertainty = []
    if plan.get("planner") == "heuristic":
        uncertainty.append("页序与标题由启发式规划器生成，未经人工/模型润色；建议用 --plan 提供改写后的计划。")
    clip_figs = [f for f in source["figures"] if f.get("method") == "clip"]
    if clip_figs:
        uncertainty.append(f"{len(clip_figs)} 张图按版面区域裁切渲染（矢量图/无位图），"
                           f"可能含少量正文边缘，需人工目检。")
    unresolved = [i for i in plan_issues if i.get("code") == "evidence_unresolved"]
    if unresolved:
        uncertainty.append(f"{len(unresolved)} 条证据引用未能在原文中逐字定位（可能因 PDF 断行/连字符）。")
    miss = verification.get("totals", {}).get("missing", 0)
    if miss:
        uncertainty.append(f"{miss} 个页面数字未能在原文中找到，已在 VERIFICATION.md 列出。")
    if not template and args.mode != "adapt":
        uncertainty.append("未提供母版模板，使用内置排版（未覆盖任何既有母版）。")
    if render_info.get("status") == "fallback":
        uncertainty.append(
            "运行环境缺少 LibreOffice：PDF 由内置 PyMuPDF 渲染器按 pptx 的形状坐标重绘"
            "（同版式、同文字、同图片），不是 Office 导出，字体替换可能带来细微差异。")
    if render_info.get("status") == "approximate":
        uncertainty.append("运行环境缺少 LibreOffice，未生成真实 PDF；preview_approx/ 仅为近似预览。")

    slides_payload = []
    for i, s in enumerate(plan["slides"], 1):
        slides_payload.append({
            "index": i, "role": s.get("role"), "layout_hint": s.get("layout_hint"),
            "title": s.get("title"), "claim": s.get("title"),
            "bullets": s.get("bullets", []),
            "figure": s.get("figure"), "table": s.get("table"),
            "notes": (s.get("notes") or "")[:400],
            "evidence": [{"page": e.get("page"), "quote": e.get("quote", "")[:160],
                          "resolved": e.get("resolved", True)} for e in (s.get("evidence") or [])],
            "overflow_moved_to_notes": bool(s.get("_overflow")),
            "figure_box": s.get("_figure_box"),
        })

    metrics = {
        "slides": len(plan["slides"]),
        "figures_used": len([f for f in fig_used if f]),
        "figures_available": len(source["figures"]),
        "tables_available": len(source["tables"]),
        "bullets": sum(len(s.get("bullets") or []) for s in plan["slides"]),
        "evidence_items": ev_total,
        "evidence_resolved": ev_ok,
        "evidence_coverage": round(ev_ok / ev_total, 3) if ev_total else 0.0,
        "numbers_checked": sum(verification.get("totals", {}).get(k, 0) for k in
                               ("exact", "rounded", "missing")),
        "numbers_missing": verification.get("totals", {}).get("missing", 0),
        "wall_seconds": round(time.time() - t_start, 1),
    }

    payload = {
        "case_id": case.get("case_id"),
        "status": status,
        "status_reasons": reasons,
        "finished_at": now(),
        "input": {"case_json": str(case_path), "pdf": str(pdf),
                  "task_md_chars": len(task_text), "materials": {
                      k: [str(x) for x in v] for k, v in mats.items() if v}},
        "deck": {"pptx": str(deck_path), "slide_count": len(plan["slides"]),
                 "template": template, "mode": args.mode, "slides": slides_payload,
                 "size_in": render_info.get("checks", {}).get("geometry", {}).get("size_in")},
        "pdf": {"path": render_info.get("pdf"), "status": render_info.get("status"),
                "error": render_info.get("error")},
        "previews": render_info.get("previews", []),
        "plan": str(work / "plan.json"),
        "evidence_map": [{"slide": s["index"], "evidence": s["evidence"]} for s in slides_payload],
        "verification": verification,
        "render": render_info,
        "versions": {"dir": str(versions), "change_log": change_log},
        "change_log": change_log,
        "uncertainty": uncertainty,
        "sources": {"pdf": str(pdf), "title": meta.get("title"), "pages": meta["pages"],
                    "figures": [{"label": f["label"], "page": f["page"],
                                 "method": f.get("method"), "png": f.get("png")}
                                for f in source["figures"]]},
        "metrics": metrics,
        "stages_failed": errors,
        "notes": "每页讲稿见 pptx 备注与 plan.json；证据定位见 evidence_map 与 VERIFICATION.md。",
    }
    res = resultkit.build_result(case, payload)
    resultkit.write_result(res, out)
    resultkit.write_result_md(res, out)
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "plan.md").write_text(planner.plan_to_markdown(plan), encoding="utf-8")
    (work / "change_log.json").write_text(json.dumps(change_log, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    log(f"result: status={status} slides={len(plan['slides'])} "
        f"evidence={ev_ok}/{ev_total} numbers_missing={metrics['numbers_missing']} "
        f"seconds={metrics['wall_seconds']}")
    log.close()
    return 0


if __name__ == "__main__":
    _argv = sys.argv[1:]
    try:
        sys.exit(main(_argv))
    except SystemExit:
        raise
    except Exception as exc:  # last resort: never leave the output dir without a result
        _out = Path("/app/output")
        for i, a in enumerate(_argv):
            if a == "--out" and i + 1 < len(_argv):
                _out = Path(_argv[i + 1])
            elif a.startswith("--out="):
                _out = Path(a.split("=", 1)[1])
        try:
            _out.mkdir(parents=True, exist_ok=True)
            _case = {}
            for _p in (Path("/input/case.json"), Path("input/case.json")):
                if _p.exists():
                    _case = json.loads(_p.read_text(encoding="utf-8"))
                    break
            (_out / "result.json").write_text(json.dumps({
                "case_id": _case.get("case_id"),
                "status": "failed",
                "status_reasons": ["unhandled_exception"],
                "error": str(exc)[:500],
                "trace": traceback.format_exc()[-1500:],
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        sys.exit(0)
