---
name: academic-deck
description: Turn a research paper (PDF) or research material into an editable academic presentation (pptx) that follows the required master/template and slide count, with one claim per slide, speaker notes, page-level evidence mapping back to the paper, numeric fact checking, and real PDF/PNG export inspection. Use when asked to make slides, a deck, 汇报PPT, 组会/开题/答辩/评审 slides, 学术报告, poster-style summary from a paper, or to edit/iterate an existing deck while keeping evidence and template intact.
---

# academic-deck — 学术汇报生成与编辑

把一篇论文（或研究材料）变成**可编辑、可追溯、可复核**的学术演示稿。核心不是"把段落塞进文本框"，而是：

1. **每页一个主张**（claim-first），标题写结论而不是写"实验结果"；
2. **每个数字都能回到原文**（页级证据映射 + 数字核验）；
3. **模板母版不被破坏**（只在幻灯片上做覆盖，绝不改 master/layout）；
4. **导出后不塌版**（真实 PDF/PNG 渲染检查 + 几何/字体/裁切校验）；
5. **每一轮修改都有版本和 diff**（改坏可回退）。

## 0. 何时使用

- 输入：论文 PDF、`case.json`（可能含 `constraints`、`output_contract`）、`task.md`、可选 `.pptx` 母版或起始稿。
- 输出：`deck.pptx`（可编辑）、`deck.pdf` + `preview/*.png`（渲染件；无 LibreOffice 时由内置 PyMuPDF 渲染器按 pptx 同一坐标重绘，标注 `fallback`）、`plan.json/md`（页级计划）、`VERIFICATION.md`（事实核验）、`result.json`（结构化结果，含 `case_id` 与 output_contract 字段）、`RESULT.md`。
- 不适用：需要从零撰写论文、需要重新计算实验数据、需要纯设计类海报（无科学内容）。

## 1. 一分钟跑通（优先用这条）

在 Skill 目录下执行（路径按实际安装位置替换，`/skills/weekly-skill` 是平台安装位置）：

```bash
python /skills/weekly-skill/scripts/run.py \
  --input /input --work /app/work --out /app/output
```

它会自动完成：读 `case.json`/`task.md` → 解析 PDF（正文、图、表）→ 生成页级计划 → 按模板生成 pptx（含备注）→ 数字/图表引用核验 → 导出 PDF/PNG 并检查 → 写 `result.json`。

**先出稿，再优化**：启发式规划器保证一定能交付一版可用稿；随后用 `--plan` 提供你改写过的计划来提升质量。

## 2. 推荐工作流（模型参与的部分）

预算有限（通常 ≤64 次请求 / ≤900 秒），按下面的顺序，不要重复劳动：

1. **读输入**（1 次）：`/input/case.json`、`/input/task.md`，确认页数、受众、语言、模板、是否给定起始稿、output_contract 字段。
2. **解析**（1 次）：`python <skill>/scripts/run.py --input /input --work /app/work --out /app/output --emit-plan /app/work/plan.json`
   这条命令只解析并输出计划，不生成 pptx。
3. **改计划**（1–3 次）：读 `/app/work/plan.json`，按第 4 节的规则改标题、要点、图表绑定和顺序，写回 `/app/work/plan.json`。**不要重写整个文件，只改需要改的字段。**
4. **成稿**（1 次）：`python <skill>/scripts/run.py --input /input --work /app/work --out /app/output --plan /app/work/plan.json`
5. **自查**（1 次）：读 `/app/output/VERIFICATION.md` 与 `/app/output/RESULT.md`；若 `status` 为 `partial`，按第 7 节处理或写清限制。
6. **如需修改**（可选）：写 `/app/work/edits.json`，用 `--revise` 生成 v2 与 `CHANGES.md`。

如果时间/请求紧张，直接跑第 1 节的一条命令即可，它会写出诚实的结果而不是空手而归。

## 3. 计划文件（plan.json）结构

```json
{
  "schema": "academic-deck/plan@1",
  "deck_title": "论文标题或汇报标题",
  "subtitle": "作者 · 单位",
  "audience": "组会 / 评审 / 答辩",
  "language": "zh | en",
  "slide_count": 10,
  "slides": [
    {
      "role": "result",
      "layout_hint": "figure_right",
      "title": "一句话主张（结论式，≤ 80 字符）",
      "bullets": ["要点 1", "要点 2"],
      "figure": {"label": "Figure 3", "page": 5},
      "table": {"label": "Table 2", "page": 6},
      "notes": "讲稿：先说什么、再说什么、可能被问什么",
      "evidence": [{"page": 5, "quote": "原文原句（≤220 字符）", "supports": "要点 1"}]
    }
  ]
}
```

- `role` 取值：`title` `background` `gap` `method` `setup` `result` `discussion` `conclusion` `table` `section`。
- `layout_hint` 取值：`title` `section` `content` `figure_right` `table` `two_column`。
- `figure.label` / `table.label` 必须来自 `source.json` 里真实存在的标签（如 `Figure 3`、`Table 2`），否则会被自动丢弃。
- 每页 `evidence` 至少 1 条；`quote` 必须是原文逐字片段（可截断，不要改写数字）。

## 4. 内容规则（直接决定"实际效果"得分）

**取舍**
- 页数严格遵守 `constraints.slide_count`（如 8 页就是 8 页，含标题页与结论页）。
- 每页 2–4 个要点；单条要点 ≤ 190 字符，超长在子句处截断并加 `…`。
- 一页只讲一件事：结果页用"结论 + 证据"，方法页用"步骤/结构 + 关键设定"。
- 页序：背景 → 问题/缺口 → 方法 → 设置 → 结果（按论文图序）→ 讨论/限制 → 结论。

**标题**
- 写主张，不写标签：✅「注意力门控把候选段从 128 降到 24」 ❌「方法介绍」。
- 标题不要与要点逐字重复（生成器会自动剔除重复项）。

**数字与引用**
- 数字、单位、百分比必须与原文逐字一致；需要取整时保留原文精度，或在要点中写"约"。
- 图表编号、表编号、`[n]` 引用必须真实存在；核验脚本会逐项检查并在 `VERIFICATION.md` 列出未找到项。
- 不确定的数字宁可删除，也不要编造。

**图表**
- 优先绑定论文原图（`figure.label`），脚本会按图注区域裁切渲染并保持宽高比、不裁切。
- 位图无法取数时：只引用原图，不重绘；在 `uncertainty` 中说明。
- 表格：若 PDF 能解析出行列，会生成**原生可编辑表格**；否则退化为图片并在结果中标注。

**讲稿**
- 每页都要有 `notes`（80–200 字）：这页想让听众记住什么、如何过渡到下一页、可能被追问什么。
- 讲稿不要重复页面文字。

## 5. 模板与母版

- 提供 `.pptx` 模板时：使用其 layout 与主题字体/配色，标题与正文写入占位符或文本框，**不修改 master / layout / 主题**。
- 未提供模板时：使用内置 16:9 排版（深色标题 + 主题色分隔线 + 页脚 + 证据条），同样不创建或修改母版。
- 提供的是**起始稿**（已有内容）时：用 `--mode adapt`，保留其母版、版式与图片，只替换标题/要点/备注，多退少补（见 `scripts/deckkit/deckops.py`）。
- 字体：优先模板主题字体；缺失时按 `Noto Sans CJK SC → Microsoft YaHei → Source Han Sans → Arial` 回退，并在 `result.json.render.fonts` 记录实际使用与系统可用字体。

## 6. 输出契约（result.json）

`result.json` 一定包含：`case_id`、`status`（`complete` / `partial` / `failed`）、`deck`（pptx 路径、页数、逐页结构）、`pdf`、`previews`、`slides`、`evidence_map`、`verification`、`render`、`versions`/`change_log`、`uncertainty`、`sources`、`metrics`、`stages_failed`。

若 `case.json` 的 `output_contract` 还要求其他字段，脚本会把它们补齐（能别名映射的映射，不能的填 `{"status": "not_available", "reason": ...}`），保证字段不缺失且不伪造。

## 7. 异常处理（可靠性得分点）

| 情况 | 处理 |
|---|---|
| 找不到 PDF | `status=failed`，写明需要 `paper.pdf` 或 `reference/paper.pdf` |
| PDF 无图 / 图为位图 | 只引用原图不重绘；矢量图按图注区域裁切；在 `uncertainty` 标注裁切风险 |
| 模板缺失 | 使用内置排版，`uncertainty` 说明"未提供母版" |
| 模板槽位不足 | 用文本框补位，保持页边距与字号层级，不改母版 |
| 字体缺失 | 回退字体并记录；导出后检查 PDF 字体 |
| 页数超限 | 按页数裁剪要点，溢出要点移入备注并在 `slides[].overflow_moved_to_notes` 标记 |
| 导出失败（无 LibreOffice） | 用内置 PyMuPDF 渲染器按 pptx 坐标重绘同版式 PDF，`status` 仍可为 `complete`，`render.status=fallback` 并在 `uncertainty` 说明非 Office 导出 |
| PDF 渲染也不可用 | 记录错误，生成 `preview_approx/`（PIL 近似预览，明确标注"非真实导出"），`status=partial` |
| 某页构建异常 | 跳过该页继续生成其余页，错误记入 `stages_failed` |
| 证据定位失败 | 保留引用但标记 `resolved=false`，在 `uncertainty` 汇总 |

## 8. 自查清单（提交前逐条确认）

- [ ] `deck.pptx` 能打开，页数等于 `slide_count`，每页有标题与备注
- [ ] `VERIFICATION.md` 中 `missing = 0`（或已解释）
- [ ] 每页至少 1 条 `evidence`，且 `resolved=true`
- [ ] `render.pdf` 存在，`preview/*.png` 数量与页数一致
- [ ] `render.checks.geometry.issues` 为空（无越界/变形/裁切）
- [ ] `result.json` 含 `case_id` 与全部 output_contract 字段
- [ ] `uncertainty` 如实写明启发式规划、裁切图、缺失字体等限制

## 9. 文件说明

```
SKILL.md                     本文件
README.md                    安装、依赖、常见问题
scripts/run.py               一键入口（解析→计划→成稿→核验→渲染→结果）
scripts/deckkit/source.py    PDF 解析：正文、图注、图区域、表格、标题/作者/摘要
scripts/deckkit/plan.py      页级规划器（启发式）+ 计划校验
scripts/deckkit/build.py     按模板/内置版式生成 pptx，含文本测量与溢出处理
scripts/deckkit/verify.py    数字/图表/引用核验
scripts/deckkit/render.py    LibreOffice 导出、PNG 预览、几何/字体/裁切检查、无 Office 时的内置 PDF 渲染兑底
scripts/deckkit/deckops.py   起始稿适配、局部编辑、复制/删除/移动页（不改母版）
scripts/deckkit/result.py    契约感知的 result.json 生成
references/page-grammar.md   页面叙事语法与页序规则
references/plan-schema.md    plan.json 字段详解与示例
references/failure-modes.md  常见失败模式与处置
references/output-contract.md 输出契约说明
examples/                    case / plan / edits 示例（均为示意，非正式答案）
```

依赖：`python-pptx`、`pymupdf`、`Pillow`、`lxml`；导出优先使用 LibreOffice，缺失时由内置 PyMuPDF 渲染器按同一坐标生成 PDF 并标注 `fallback`。安装见 `README.md`。
