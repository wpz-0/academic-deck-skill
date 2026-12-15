# academic-deck

把论文 PDF（或研究材料）变成**可编辑、证据可追溯、可复核**的学术演示稿（pptx），并按模板约束导出检查。

- 一页一个主张，标题写结论
- 每页都有讲稿/备注
- 每页内容都能定位回论文的图、表、章节或原句
- 数字逐项核验（exact / rounded / missing）
- 只在幻灯片上做覆盖，绝不修改母版与版式
- 真实 PDF/PNG 导出 + 越界、变形、裁切、字体检查
- 多轮修改有版本与 diff

## 安装

```bash
pip install -r requirements.txt
# 可选：有 LibreOffice 时优先用它导出 PDF；没有则用内置渲染器，同样产出 PDF
sudo apt-get install -y libreoffice-impress
```

## 用法

```bash
# 一键：解析 → 计划 → 成稿 → 核验 → 导出 → result.json
python scripts/run.py --input /input --work /app/work --out /app/output

# 只看自动规划的计划，人工/模型修改后再成稿
python scripts/run.py --input /input --work /app/work --out /app/output --emit-plan /app/work/plan.json
python scripts/run.py --input /input --work /app/work --out /app/output --plan /app/work/plan.json

# 适配已有的起始稿（保留母版与图片，只换内容）
python scripts/run.py --input /input --work /app/work --out /app/output --mode adapt

# 多轮修改：生成 v2 与 CHANGES.md
python scripts/run.py --input /input --work /app/work --out /app/output --revise /app/work/edits.json
```

### 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--input` | `/input` | 存放 `case.json`、`task.md`、论文与模板的目录 |
| `--case` | 自动查找 | 显式指定 case.json 路径 |
| `--work` | `/app/work` | 中间产物（source.json、plan.json、run.log、versions/） |
| `--out` | `/app/output` | 最终产物（deck.pptx、pdf、preview/、result.json） |
| `--plan` | 无 | 使用指定计划，跳过启发式规划 |
| `--emit-plan` | 无 | 只输出计划后退出 |
| `--mode` | `build` | `build` 新建；`adapt` 改写起始稿 |
| `--revise` | 无 | 应用 edits.json 生成新版本 |
| `--template` | 自动 | 显式指定母版 pptx |
| `--slides` | 约束值 | 覆盖页数 |
| `--no-render` | 关 | 跳过导出（调试用） |
| `--max-seconds` | 780 | 超过该预算跳过渲染，保证按时交付 |

## 输入约定

```
/input/
├── case.json          # 可选：case_id、constraints、output_contract
├── task.md            # 可选：任务说明
├── paper.pdf          # 论文（或 reference/paper.pdf）
└── template.pptx      # 可选：母版；若已有内容则视为起始稿
```

## 输出

```
/app/output/
├── deck.pptx          # 可编辑演示稿（含备注）
├── deck.pdf           # 有 LibreOffice 时为真实导出；否则由内置渲染器按同一坐标重绘（标注 fallback）
├── preview/*.png      # 逐页预览
├── preview_approx/    # 仅当 PDF 渲染也不可用时生成，标注为近似
├── plan.json / plan.md
├── VERIFICATION.md    # 数字与引用核验
├── CHANGES.md         # 有修改时生成
├── RESULT.md          # 结果摘要
└── result.json        # 结构化结果（含 case_id 与契约字段）
```

## 依赖与降级

| 依赖 | 用途 | 缺失时 |
|---|---|---|
| python-pptx | 读写 pptx | 无法运行（必需） |
| pymupdf | PDF 文本/图/表提取、PDF 转图 | 无法运行（必需） |
| Pillow | 图片尺寸、近似预览 | 跳过近似预览 |
| lxml | 段落格式克隆 | 随 python-pptx 安装 |
| LibreOffice | 导出 PDF | 由内置 PyMuPDF 渲染器按 pptx 坐标重绘，仍产出真实 PDF，`render.status=fallback` |
| 系统字体文件 | 渲染器精确测量 | 回退到 MuPDF 内置 CJK 字体，字距略宽 |

## 已知问题

- 图形区域按"图注上方的空白带"估算，复杂双栏排版可能裁到少量正文边缘（`sources.figures[].method=clip`）。
- 启发式规划器不做语义润色，标题可能偏长；建议用 `--plan` 提供改写后的计划。
- 扫描版 PDF（无文本层）需要先 OCR；本 Skill 不内置 OCR，会在 `uncertainty` 提示。
- 中文字体缺失时会回退到可用字体，字形与模板可能有差异。

## 许可

MIT
