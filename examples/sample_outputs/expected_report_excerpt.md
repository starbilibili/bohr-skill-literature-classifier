<!-- ILLUSTRATIVE_EXAMPLE_ONLY · 合成示例 curation_report.md 六节精华摘录，非官方结果 -->
# 文献资料整理报告（摘录）

## 1. 概览与门禁
案例 illustrative-local-case · complete · 发现 1 件，索引 1 件，落盘 1 件，跳过 0 件，失败 0 件。
内部状态 complete · 严格契约投影键: file_inventory, search_answers, rollback_script, version_lineage
分类分布: unclassified=1 · 回滚预检 verified（checked=1）· 幂等双遍核验通过

| 门禁 | 结论 | 待处理 |
|---|---|---|
| file_conservation | 通过 | — |
| six_elements | 通过 | — |
| evidence_honesty | 通过 | — |
| disk_and_recovery | 通过 | — |
| case_contract | 通过 | — |

## 2. 路径、分类、标签和内容校验
| 原路径 | 实际路径 | 分类 | 版本 | 处置 | 标签 | SHA-256 前12位 | 操作 |
|---|---|---|---|---|---|---|---|
| field-note.md | library/unclassified/unknown-year/田野记录.md | unclassified | unknown | organized | — | 535bfd07142a | applied |

## 3. 元数据覆盖与缺失
| 字段 | 有值 / 全部文件 | 缺失来源 |
|---|---|---|
| title | 1 / 1 | — |
| authors | 0 / 1 | field-note.md |
本次未发现元数据候选冲突；字段出处见 _index/catalog.json 的 field_evidence。

## 4. 版本与伴随材料有向谱系
| 起点 | 关系 → | 终点 | 依据 | 定位 |
|---|---|---|---|---|
| 无记录 | — | — | — | — |

## 5. 精确重复与别名
| 文件 | 同哈希代表件 | 别名及出处 |
|---|---|---|
| 无记录 | — | — |

## 6. 检索问答、例外与恢复
| 问题 | 结论 | 来源 | 证据缺口 |
|---|---|---|---|
| 查找题名为田野记录的资料 | indexed_evidence_found | field-note.md | — |
退出码 2 且根因不可自动修复时：保留已物化 library/ 与 _index/，读取工作区
partial_diagnostics.json 与 final_reply_brief.md，按简报如实交付，不得宣称严格契约已通过。
