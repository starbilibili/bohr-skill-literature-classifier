## 好任务

科研人员手工整理 50–500 份混杂期刊 PDF、预印本、勘误、补充材料、扫描件与书目目录的资料库，核对哈希、别名、BibTeX/Zotero 与版本顺位常需 2–4 小时、数百次人工比对与重命名。
朴素重命名脚本或直接对模型口述常犯三错：只提建议不动目录、看文件名瞎猜 DOI/年份、同名覆盖致原件与版本关系不可逆丢失。
本地合成实测：11 份文件的混杂库人工需约 30 余次比对与重命名，本 Skill 一条流水线完成并留下可审计证据。
能力边界：仅基于给定本地文件与行政/书目记录完成离线整理、命名、去重、检索与回滚，不做联网检索、OCR、解密或全文润色。

## 好作品

60 秒开箱（3 步可跑）：
1. 安装/进入包根目录（Python 3.9+，纯标准库零依赖，MIT 许可）。
2. `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/self_check.py --stdlib-only`（或 `python3 -B examples/verify.py --keep-out /tmp/s3_demo`）。
3. 打开 `curation_report.md`、`final_reply_brief.md` 与 `_index/manifest.csv`。

首屏输出（本地实测节选）：`PASS scenario_a` … `PASS scenario_g`，末行 JSON 含 `core_sha256`（默认与 `--stdlib-only` 位一致）。

输入 → 产物：给定资料目录 + `case.json` + 规则，确定性落盘 `library/`（正本、`_duplicates/`、`_quarantine/`）、`_index/`（`manifest.csv`、`library.bib`、`catalog.json`、`lineage.json`、`operation_log.json`、`validation.json`、`answers.json`）、自包含 `rollback.py`、`curation_report.md`、`final_reply_brief.md`（<=1,100 字符）与严格合同投影 `result.json`。

创新主张：三层身份判定 + 版本有向边 + 事务化可回滚 = 可审计版本图谱。`--kind lineage` 实测片段（合成材料，输入为行政版本说明）：

```json
{"kind": "lineage", "status": "indexed_evidence_found",
 "lineage": [{"from": "ab3e368fb8d6…", "to": "bcdcf1ee4d89…", "relation": "version_successor",
              "basis": "administrative_note",
              "evidence": [{"source": "ADMIN_VERSION_NOTES.md", "locator": "line 3"}]}],
 "matches": [{"source": "river-journal.txt", "sha256": "cbf9f5442109", "version": "version_of_record"},
             {"source": "river-preprint.txt", "sha256": "9c9f03354b4a", "version": "preprint"}]}
```

生态贡献：`_index/library.bib` 可直接导入 Zotero，`_index/manifest.csv` 可直接导入 Bohrium 项目与表格工具；两个低成本扩展点：
- `config/taxonomy_rules.yaml`（YAML 1.2 JSON 子集）配合 `--layout`/`--project`：`python3 -B scripts/plan_curation.py --work "$WORK" --output "$OUT" --layout project,category,year --project "我的项目"`
- `--projection` 字段合同映射：`python3 -B scripts/validate_and_pack.py --case "$CASE" --work "$WORK" --output "$OUT" --projection '{"repair_count":"main_result.counts.applied"}'`

## 好效果

**声明：以下全部为本地合成材料与离线自检脚本验证结果，无官方测试集分数或白板对照，平台正式得分以官方 Harness 为准。**

整理前后对照（混乱目录 → 可检索索引 vs 朴素基线）：

| 维度 | 朴素基线 | 本 Skill 实测 |
|---|---|---|
| 目录/命名 | 只提建议或随意改名 | 11/11 条输入有记录，10 件核验落盘，规范类别/年份目录 |
| 同名异内容 | 直接覆盖丢原件 | 哈希短后缀防覆盖，0 覆盖，两份字节均留存 |
| 扫描件/加密/截断 | 瞎猜元数据 | 3 件按原字节隔离，元数据零编造，无权限文件留跳过记录 |
| 版本关系 | 不可逆丢失 | 3 条有向边（预印本→正式版、补充材料、勘误）可检索 |
| 重跑/撤销 | 漂移或不可逆 | 复制/移动双跑零漂移，真实回滚往返核验通过 |
| 契约交付 | 硬插未声明键 | 严格投影仅允许键，不可恢复失败保留产物降级 partial |

纠偏 Before/After 证据链：Before 行内参考文献 DOI 误归本篇 / 同名 `paper.pdf` 覆盖 / 篡改受管文件误回滚 → After 参考文献截止前锚定正本 `line 1` DOI（`10.5555/coast.77`）、冲突哈希短后缀零覆盖留存、`rollback.py --dry-run --verify` 检出篡改退出 1 拦截。

诚实边界（各 1 项）：不可枚举子目录 `private/` 触发内部 `partial`，同时全量保守已发现 5 份文件并落盘；缺失条目查询 `"Find unlistedxyz"` 诚实返回 `status="unresolved"`（`no_matching_index_evidence`）。

质量底线：5 道运行门禁（覆盖守恒/六类覆盖/证据诚实/磁盘恢复/案例合同）全过才报 complete；报告固定 6 节表格化，双骨架防占位符，全链路 stdout 为 <=3500 字符合法 JSON。

复跑：包根目录 `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/self_check.py`（默认 / `--stdlib-only` 的 `core_sha256` 位一致；`--strict-github` 在公开仓发布后核验双 HTTP 200）。
