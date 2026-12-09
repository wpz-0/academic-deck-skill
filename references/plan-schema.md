# plan.json 字段详解

## 顶层

| 字段 | 类型 | 说明 |
|---|---|---|
| schema | string | 固定 `academic-deck/plan@1` |
| deck_title | string | 封面标题（默认取论文标题） |
| subtitle | string | 作者 · 单位 |
| audience | string | 组会 / 评审 / 答辩 / 基金申请 |
| language | `zh` / `en` | 影响字体选择与图注语言 |
| slide_count | int | 必须等于 `slides` 长度 |
| slides | list | 见下 |

## 每页

| 字段 | 必填 | 说明 |
|---|---|---|
| role | 是 | `title` `background` `gap` `method` `setup` `result` `discussion` `conclusion` `table` `section` |
| title | 是 | 结论式主张，≤ 80 字符 |
| bullets | 否 | 2–4 条，≤ 190 字符/条 |
| layout_hint | 否 | `title` `section` `content` `figure_right` `table` `two_column` |
| figure | 否 | `{"label": "Figure 3", "page": 5}`，label 必须存在于 `source.json` |
| table | 否 | `{"label": "Table 2", "page": 6}` |
| notes | 否 | 讲稿 80–200 字 |
| evidence | 否 | `[{page, quote, supports}]`，quote 为原文逐字片段 |

## 最小示例

```json
{
  "schema": "academic-deck/plan@1",
  "deck_title": "Attention-Guided Retrieval for Scientific QA",
  "subtitle": "A. Example, B. Sample",
  "audience": "组会",
  "language": "en",
  "slide_count": 3,
  "slides": [
    {"role": "title", "title": "Attention-Guided Retrieval for Scientific QA",
     "subtitle": "A. Example, B. Sample", "bullets": [], "layout_hint": "title"},
    {"role": "method", "title": "两阶段门控：128 段召回，24 段精选",
     "bullets": ["Bi-encoder 召回 128 个候选段落", "Cross-attention 门控精选 24 段"],
     "figure": {"label": "Figure 1", "page": 3},
     "notes": "先讲整体流程，再讲门控如何打分。", "layout_hint": "figure_right",
     "evidence": [{"page": 3, "quote": "The gate selects the top-24 passages out of 128."}]},
    {"role": "conclusion", "title": "三个数字：+7.4 F1、−12% 延迟、0 额外参数",
     "bullets": ["F1 从 74.5 提升到 81.9", "延迟从 186 ms 降到 163 ms"],
     "notes": "用三个数字收束，并回到开场的问题。", "layout_hint": "content",
     "evidence": [{"page": 2, "quote": "improves answer F1 from 74.5 to 81.9"}]}
  ]
}
```

## 编辑建议

- 只改 `title`、`bullets`、`figure`、`notes`、`evidence`，不要改 `schema`。
- 想调整页序：直接调换 `slides` 中对象顺序，保持 `slide_count` 一致。
- 想删页：删除对象并把 `slide_count` 减 1。
- 想加页：复制一个同 role 的对象，改内容与 `evidence`，`slide_count` 加 1。
- 数字拿不准就删掉该要点，保留能核验的部分。
