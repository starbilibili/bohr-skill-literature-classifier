# Literature Auto Curator v2.0

面向已有科研资料库的离线分类、命名、标签、版本识别、检索和可回滚移交。使用 Python 3.9+ 纯标准库，无需安装包。支持 POSIX Harness，硬链接受限时会在独占锁下检查目标空位并原子改名。运行期间应避免其他程序写入目录。实际回滚须保留同一输出位置与事务日志。公开仓库地址见 `GITHUB_URL.txt`。

## 3 步换成你自己的科研资料库

1. 准备材料目录与 `case.json`（保留原始 `case_id`、检索问题与 `output_contract`；资料根可写在 `materials_root`，缺省自动探测 `/input/materials` 或 `/input`）。
2. 跑 `scripts/scan_inventory.py --bootstrap` 与全量盘点；视需要把 `$WORK/questions_skeleton.json`、`$WORK/classifications_skeleton.json` 复制为 `questions.json`、`classifications.json` 并填入逐字核对的真实内容（占位符会被拒绝）。
3. 一键跑 `plan_curation.py` → `apply_library.py` → `query_library.py` → `validate_and_pack.py`，查看 `curation_report.md`、`final_reply_brief.md`、`_index/manifest.csv` 与 `_index/library.bib`。

## 包内自检

从本包根目录执行：

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/self_check.py
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/self_check.py --stdlib-only
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/self_check.py --strict-github
```

默认与 `--stdlib-only` 在 `/tmp` 生成合成材料完成静态合规与七组场景（a–g）后清理，两种模式的 `core_sha256` 位一致。`--strict-github` 校验公开仓与 raw `main/SKILL.md` 双 HTTP 200（需联网，发布后执行）。`--skip-scenarios` 仅做静态合规。只需 Python 标准库与可更改权限的 POSIX 临时目录。

最小演示：`PYTHONDONTWRITEBYTECODE=1 python3 -B examples/verify.py --keep-out /tmp/s3_demo`（保留产物并打印摘要框与 `core_sha256`）。

## 本地运行

将下列路径换成实际位置。资料根目录应与工作区和输出区域分开。安装到官方 Harness 后，脚本目录位于 `/skills/weekly-skill/scripts`；其它安装位置用 `SKILL_DIR` 指向 `SKILL.md` 所在目录。

```sh
export PYTHONDONTWRITEBYTECODE=1
INPUT=/absolute/path/to/materials
CASE=/absolute/path/to/case.json
WORK=/absolute/path/to/work
OUT=/absolute/path/to/output

python3 -B scripts/scan_inventory.py --bootstrap --case "$CASE" --input "$INPUT" --work "$WORK" --output "$OUT" --summary --max-chars 3500
python3 -B scripts/scan_inventory.py --input "$INPUT" --case "$CASE" --work "$WORK" --output "$OUT" --emit-skeleton --summary --max-chars 3500
python3 -B scripts/plan_curation.py --work "$WORK" --output "$OUT" --summary --max-chars 3500
python3 -B scripts/apply_library.py --work "$WORK" --output "$OUT" --mode copy --max-chars 3500
python3 -B scripts/query_library.py --output "$OUT" --case "$CASE" --summary --max-chars 3500
python3 -B scripts/validate_and_pack.py --case "$CASE" --work "$WORK" --output "$OUT" --summary --max-chars 3500
python3 -B "$OUT/rollback.py" --dry-run --verify --max-chars 3500
```

全链路 stdout 为受控合法 JSON（默认 `--max-chars 3500`，`0` 不限）；全量答案与验证仍完整写入 `_index/answers.json` 与 `_index/verification.json`。仅对获得移动授权的可写资料库使用 `--mode move`。重复执行 apply 时保留原计划、日志、输出路径及模式。

## 产物

| 路径 | 内容 |
|---|---|
| `work/inventory.json`、`work/scan_digest.md` | 全部条目、权限、哈希、解析状态与摘录定位 |
| `work/scope.json`、`work/*_skeleton.json` | 案例范围、问题与分类双骨架（裁决字段留空防抄） |
| `work/plan.json` | 计划路径、隔离判定、重复关系、版本边、命名冲突 |
| `work/partial_diagnostics.json` | 全量运行诊断、未解契约与回滚证据（降级保底） |
| `output/library/` | 已物化的资料、重复件和可读隔离件 |
| `output/_index/` | 目录与字段证据、谱系、别名、异常、前后路径、事务日志、验证结果及查询 |
| `output/_index/manifest.csv` | 每个来源一行，列出实际落盘路径、原权限、内容哈希、标签和元数据 |
| `output/_index/library.bib` | 有题名且可解析的非重复正文，可直接导入 Zotero |
| `output/rollback.py` | 自包含恢复程序，读取相邻的事务日志 |
| `output/result.json`、`output/curation_report.md`、`output/final_reply_brief.md` | 严格合同投影、6 节表格化报告与 <=1,100 字符交付简报 |

请保管 `_index/catalog.json`，其中按条目保留原文件文本摘录。PDF 默认在文字不足或乱码时自动尝试已安装的 Poppler pdftotext、pypdf、PyMuPDF（fitz），无需下载；`--stdlib-only` 或环境变量 `LITERATURE_STDLIB_ONLY=1` 锁定标准库路径。OCR、密码处理和联网元数据补全不在覆盖范围。

可通过 `--layout project,topic,year --project "项目名"` 调整规划。检索可单独执行 `python3 -B scripts/query_library.py --output "$OUT" --kind lineage`。打包接受 `--projection '{"repair_count":"main_result.counts.applied"}'` 或 JSON 文件路径；字段需在案例合同中声明。严格合同以外的门禁结果见 `_index/validation.json`。工作单与复核覆写的正式契约为 `schemas/questions.schema.json` 与 `schemas/classifications.schema.json`。

## 维护

默认词表、目录类别和版本优先级位于 `config/taxonomy_rules.yaml`。**该文件使用标准库可读的 YAML 1.2 JSON 子集写法：请按 JSON 语法编辑，勿加注释或无引号缩进。** 输出字段基线位于 `config/output_contract_defaults.json`。规则更新后用新输出库和同一批输入复跑，分别检查元数据缺失、误关联、冲突、哈希和回滚。代码使用 MIT 许可证。
