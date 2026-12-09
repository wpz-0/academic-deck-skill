# 常见失败模式与处置

本 Skill 的每个模块都对应一类真实失败。运行结束后对照本表检查 `result.json`。

| 失败模式 | 表现 | 本 Skill 的处置 | 结果字段 |
|---|---|---|---|
| 整段论文塞进文本框 | 页面被压满、字号 < 12pt | 每页 ≤ 4 条要点，逐条测量高度，放不下就缩字号（≥13pt）或把尾部要点移入备注 | `slides[].overflow_moved_to_notes` |
| 数字抄错/按印象取整 | 81.9 写成 82 | 数字逐个与原文比对，区分 exact / rounded / missing | `verification.totals`、`VERIFICATION.md` |
| 图注与图不对应 | 图 3 配了图 4 的说明 | 只按 `figure.label` 绑定真实图，标签不存在则丢弃 | `verification.slides[].unknown_figure` |
| 占位图 / 凭空生成曲线 | 出现论文里没有的图 | 图只来自 PDF 渲染裁切或原图提取，不生成任何图像 | `sources.figures[].method` |
| 模板字体/配色被覆盖 | 整份稿变成默认字体 | 使用模板主题字体与 accent 色；仅做页级覆盖 | `deck.template`、`render.fonts` |
| 改一页改坏母版 | 后面所有页都变了 | 所有写操作限定在 slide shape，master/layout 只读 | `deckops.py` 设计约束 |
| 导出后字体被替换 | PDF 与 pptx 字体不一致 | 记录 pptx 字体与系统字体；PDF 预览人工复核 | `render.fonts` |
| 文字溢出边界 | 文字压到页脚 | 几何检查：所有 shape 在页内；文本框按测量高度写入 | `render.checks.geometry.issues` |
| 图片被裁切 | 图少了一截 | 图片按原宽高比放置，crop 全为 0 | `render.checks.geometry.pictures` |
| 多轮迭代找不到交付版 | 不知道哪版是最终 | 每次构建/修改写入 `versions/`，`change_log` 记录动作 | `versions`、`change_log` |
| 运行失败却假装成功 | result.json 写 complete | 分阶段捕获异常，`status` 如实降级 | `status`、`status_reasons`、`stages_failed` |
| 证据无法定位 | 引用页码错 | 归一化匹配原文，失败标 `resolved=false` | `evidence_map[].evidence[].resolved` |
| 缺图 | 结果页无图可用 | 退化为纯文字 + 表格页，并在 uncertainty 说明 | `uncertainty` |
| 位图无法取数 | 不能重绘 | 只引用原图，不伪造数据点 | `uncertainty` |
| 页数超限 | 12 页要求给了 15 页 | 按约束裁剪，多余要点进备注 | `metrics.slides` |

## 排查顺序

1. `status` 是否为 `complete`？不是就看 `status_reasons`。
2. `stages_failed` 是否为空？非空按 stage 定位。
3. `verification.hard_issues` 是否为 0？非空看 `VERIFICATION.md` 的页码。
4. `render.checks.geometry.issues` 是否为空？非空说明越界/变形/裁切。
5. `previews` 是否有图？没有则导出失败，检查 LibreOffice。
