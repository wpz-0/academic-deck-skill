# 输出契约（result.json）

平台在 `/input/case.json` 中可能给出 `output_contract`（字符串数组、对象数组或键值映射）。
本 Skill 的 `scripts/deckkit/result.py` 会：

1. 始终输出标准字段（见下）；
2. 读取契约中的每个键：能通过别名映射到标准字段的，复制一份；
3. 不能映射的，填 `{"status": "not_available", "reason": "..."}`，绝不伪造；
4. 在 `_contract` 中记录 `keys` / `filled_by_alias` / `unfilled`，便于复核。

## 标准字段

| 字段 | 含义 |
|---|---|
| case_id | 案例标识，来自 case.json |
| status | `complete` / `partial` / `failed` |
| status_reasons | 导致降级的具体原因列表 |
| deck | `pptx` 路径、`slide_count`、`template`、`mode`、逐页 `slides` |
| pdf | 导出 PDF 路径与导出状态 |
| previews | 逐页 PNG 路径 |
| slides | 页级结构：index、role、layout_hint、title/claim、bullets、figure、table、notes、evidence |
| evidence_map | 每页证据：`[{slide, evidence:[{page, quote, resolved}]}]` |
| verification | 数字/图/表/引用核验结果与汇总 |
| render | 导出信息、字体、几何检查、边缘检查 |
| versions / change_log | 版本目录与修改记录 |
| uncertainty | 不确定性与限制（启发式规划、裁切图、缺字体等） |
| sources | 论文路径、标题、页数、图清单及提取方式 |
| metrics | 页数、图表数、证据覆盖率、数字核验数、耗时 |
| stages_failed | 失败阶段及错误栈 |

## 状态判定

- `complete`：pptx 生成成功、PDF 导出成功、无硬性事实问题、无页面构建错误。
- `partial`：缺少真实 PDF 导出、存在未找到的数字、页面构建异常或阶段失败。
- `failed`：未找到 PDF 或未能生成 pptx。

`partial` 不是失败：它表示“已交付可用结果，但明确标注了限制”。
