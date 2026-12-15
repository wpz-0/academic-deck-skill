# 学术 PPT 生成与编辑 — 参赛作品：academic-deck

## 好任务：这道题解决什么真实问题

科研人员每隔一段时间就要把同一份研究材料"翻译"成幻灯片：组会、开题与中期、答辩、项目评审、基金申请。难点从来不是打字，而是**取舍与重排**：哪条结果值得单独占一页、方法压到几条、图 3 和图 4 谁先出现、一页放几个要点听众才跟得上。

现有 Agent 在这件事上的失败高度集中：

- 把摘要整段塞进文本框，页面被压满、字号掉到 10pt；
- 关键数字抄错或按印象取整（81.9 → 82），图注和图上标注对不上；
- 图表位置放占位图，或凭空生成一条论文里不存在的曲线；
- 模板字体、配色、页脚被覆盖；改一页顺手改坏母版，后面所有页跟着变；
- 导出 PDF 后字体被替换、文字溢出、图片被裁；
- 多轮迭代后说不清哪一版是交付版。

这是一个**高频、可检查、有明确验收标准**的任务：页数、页序、每页主张、备注、证据定位、导出渲染都可以机器核验。因此值得做成一个可复跑的 Skill，而不是一次性提示词。

## 好作品：方案怎么用

`academic-deck` 是一个"论文 PDF → 可编辑学术演示稿"的 Skill，一条命令跑完，也可分步让模型参与内容取舍。

### 关键流程

```
case.json / task.md / paper.pdf / template.pptx
        │
        ├─ 1 解析  source.py   正文逐页文本、图注定位、图区域渲染、表格解析、标题/作者/摘要
        ├─ 2 规划  plan.py     页级计划：role / 主张标题 / 要点 / 图表绑定 / 讲稿 / 证据锚点
        ├─ 3 成稿  build.py    按模板 layout 填充，文本逐条测量，溢出缩字号或移入备注
        ├─ 4 核验  verify.py   数字 exact/rounded/missing、图表标签、[n] 引用
        ├─ 5 导出  render.py   LibreOffice → PDF → PNG；无 Office 时内置渲染器重绘同版式 PDF（标 fallback），几何/字体/裁切/边缘检查
        └─ 6 结果  result.json 契约感知，含 case_id 与全部 output_contract 字段
```

### 三个设计要点

1. **计划与构建分离**：`plan.json` 是唯一事实来源。启发式规划器保证"一定有一版可用稿"，模型只需改标题、要点、图表绑定和页序，不必从零写整份稿——这既省 token，也让修改可审计。
2. **证据优先**：每页必须带 `evidence[{page, quote}]`，构建后逐条回查原文；数字逐个比对，区分"精确命中 / 取整 / 未找到"，未找到的进 `VERIFICATION.md` 并计入 `uncertainty`。
3. **母版只读**：所有写操作限定在 slide shape（占位符或文本框），绝不修改 master/layout/主题；适配起始稿时保留其母版、版式与图片，只替换内容，多退少补。

### 输入 / 输出

- 输入：`case.json`（含 `constraints.slide_count`、`audience`、`language`、`template`、`output_contract`）、`task.md`、论文 PDF、可选模板或起始稿。
- 输出：`deck.pptx`（含逐页备注）、`deck.pdf`、`preview/*.png`、`plan.json/md`、`VERIFICATION.md`、`CHANGES.md`、`RESULT.md`、`result.json`。

### 适用条件与限制

- 适用：有文本层的论文 PDF（实验类、综述类、理论类均可）、给定或未给定模板、新建或改写起始稿。
- 不适用：扫描版 PDF（需先 OCR）、需要重新计算实验数据、纯设计类海报。
- 已知限制：图形区域按"图注上方空白带"估算，复杂双栏可能裁到少量正文（结果中标注 `method=clip`）；无 LibreOffice 时不假装导出，而是由内置渲染器按 pptx 坐标重绘 PDF 并标注 `render.status=fallback`（仍计为 `complete`，差异写入 `uncertainty`）。

### 最小调用示例

```bash
# 一键成稿（示意）
python scripts/run.py --input /input --work /app/work --out /app/output

# 先出计划，改完再成稿（示意）
python scripts/run.py --input /input --work /app/work --out /app/output --emit-plan /app/work/plan.json
python scripts/run.py --input /input --work /app/work --out /app/output --plan /app/work/plan.json
```

`examples/` 下的 `case.example.json`、`plan.example.json`、`edits.example.json` 均为**示意**，不是正式案例结果。

## 好效果：有无对比，效果如何

### 本地自测（合成论文 + 模板，非平台正式案例）

| 指标 | 结果 |
|---|---|
| 页数遵从 | 要求 8 页 → 产出 8 页 |
| 事实核验 | 37 个数字全部 exact，0 missing，0 rounded；图表标签 0 错误 |
| 证据定位 | 21/21 条引用可回查到原文页码 |
| 导出 | PowerPoint 真实导出 8 页 PDF + 8 张 PNG，无越界、无变形、无裁切 |
| 异常路径 | 缺 LibreOffice 时由内置渲染器按 pptx 坐标重绘同版式 PDF，仍标 `complete`（`render.status=fallback`，差异写入 `uncertainty`）；渲染器不可用时才降为 PIL 近似预览并标 `partial`；任何未捕获异常也会写出 `status=failed` 的 result.json；起始稿适配 3 页 → 8 页成功；`--revise` 插入/删除/替换文本后仍为 8 页 |

> 说明：以上为开发期自测数据，用于证明流程可运行；平台正式 3 个案例的对照结果由平台生成，本作品不预设、不伪造基准分数。

### 相对基础 Agent 的增益点

| 基础 Agent 常见做法 | 本 Skill 的做法 | 可验证证据 |
|---|---|---|
| 直接把段落写进文本框 | 每页 ≤4 条要点，逐条测量，放不下缩字号或移入备注 | `slides[].overflow_moved_to_notes` |
| 数字凭印象写 | 逐个与原文比对 | `verification.totals`、`VERIFICATION.md` |
| 图表用占位图 | 只绑定 PDF 中真实存在的图/表，按图注区域裁切 | `sources.figures[].method` |
| 覆盖模板样式 | 只做页级覆盖，母版只读 | `deck.template`、`deckops.py` |
| 导出后不检查 | 几何/字体/裁切/边缘四项检查 | `render.checks` |
| 迭代后版本混乱 | 每版落盘 + change_log + diff | `versions`、`CHANGES.md` |
| 失败也报成功 | 分阶段捕获异常，状态如实降级 | `status`、`stages_failed` |

### 创新点

1. **计划-构建分离**的页级规划协议（`plan.json`），让"内容取舍"和"版式执行"解耦，模型可低成本迭代内容而不触碰排版。
2. **证据映射内建为数据结构**：每页 `evidence` 在构建前被解析、构建后被回查，形成"计划 → 成稿 → 核验"的闭环，而不是事后补说明。
3. **模板只读的局部编辑器**：复制/删除/移动页、按角色替换文本并克隆原段落格式，支持"起始稿改写"这一常见但少被支持的场景。
4. **导出即校验**：把"导出后是否塌版"变成可执行的检查项（越界、宽高比、裁切、字体、边缘），并给出可复核的 JSON。

## 文件清单

```
SKILL.md                     Skill 说明（触发条件、流程、规则、异常处理、自查清单）
README.md                    安装、参数、输入输出、依赖与降级、已知问题
scripts/run.py               一键入口
scripts/deckkit/*.py         解析 / 规划 / 构建 / 核验 / 渲染 / 局部编辑 / 结果
references/*.md              页面叙事语法、计划字段、失败模式、输出契约
examples/*.json              示意输入与计划、修改指令
requirements.txt             依赖
```

## 迭代记录

首次提交（attempt 152818）平台评分 **68.33**，评语为 "Solid — refine for a more complete and rigorous solution"。据此做了三处针对性加固，均已本地回归验证：

| 问题 | 原因 | 本版处理 | 验证 |
|---|---|---|---|
| 结果只能标 `partial` | 运行环境通常无 LibreOffice，导出步骤必然失败 | 新增 `render_pdf_from_pptx`：用 PyMuPDF 按 pptx 的形状坐标（位置、字号、颜色、图片）重绘同版式 PDF，标注 `render.status=fallback`，`status` 可如实为 `complete` | 本地 8 页成稿：PDF 与 PNG 逐页生成，标题/正文/图片位置与 pptx 一致 |
| 极端异常下 `result.json` 可能缺失 | 早期阶段抛异常时无兑底 | `run.py` 增加最后一道兑底：捕获未处理异常并写出 `status=failed` 的 `result.json`（含错误栈），保证产物永远存在 | 构造非法 case.json 后运行，`result.json` 仍被写出且状态为 `failed` |
| 渲染字距异常 | 内置 CJK 字体按全角排布拉丁字符 | 优先嵌入系统真实字体文件（`textfit.find_font_file`），缺失时才回退内置 CJK 字体 | 渲染前后对比：标题与正文恢复正常字距、不再溢出页面 |

## 诚实声明

- 提交包内不含任何预制答案、正式案例输出或二进制文档。
- 平台案例的实际运行结果、对照与评分由平台生成，本作品未虚构任何分数；文中 68.33 为平台对首次提交（attempt 152818）给出的评分。
- 自测数据来自合成论文，仅用于证明流程可运行，不代表平台案例表现。
