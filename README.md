# Literature Auto Curator v1.1

面向已有科研资料库的离线分类、命名、标签、版本识别、检索和可回滚移交。使用 Python 3.9+，无需安装包。支持 POSIX Harness，硬链接受限时会在独占锁下检查目标空位并原子改名。运行期间应避免其他程序写入目录。实际回滚须保留同一输出位置与事务日志。

## 包内自检

从本包根目录执行 `PYTHONDONTWRITEBYTECODE=1 python3 scripts/self_check.py`。脚本在 `/tmp` 生成合成材料，完成六组测试后清理。只需 Python 标准库，无正式案例数据。需要可更改权限的 POSIX 临时目录。

## 本地运行

将下列目录和案例路径换成实际位置。案例的资料根目录应与工作区和输出区域分开。安装到官方 Harness 后，脚本目录位于 `/skills/weekly-skill/scripts`。

```sh
export PYTHONDONTWRITEBYTECODE=1
INPUT=/absolute/path/to/materials
CASE=/absolute/path/to/case.json
WORK=/absolute/path/to/work
OUT=/absolute/path/to/output

python3 scripts/scan_inventory.py --input "$INPUT" --work "$WORK"
python3 scripts/plan_curation.py --work "$WORK" --output "$OUT"
python3 scripts/apply_library.py --work "$WORK" --output "$OUT" --mode copy
python3 scripts/query_library.py --output "$OUT" --case "$CASE"
python3 scripts/validate_and_pack.py --case "$CASE" --work "$WORK" --output "$OUT"
python3 "$OUT/rollback.py" --dry-run --verify
```

在 `examples/` 查看输入和输出结构。针对案例有额外的目录、词表、检索问题或字段映射时，见 [SKILL.md](SKILL.md) 的相应步骤。仅对获得移动授权的可写资料库使用 `--mode move`。重复执行 apply 时保留原计划、日志、输出路径及模式。真实回滚运行 `python3 "$OUT/rollback.py"`，完成后可在 `_index/rollback_receipt.json` 查看记录。

## 产物

| 位置 | 可核验内容 |
|---|---|
| `work/inventory.json`、`work/scan_digest.md` | 全量盘点、提取片段、权限、哈希、目录枚举缺口 |
| `work/plan.json` | 计划路径、隔离判定、重复关系、版本边、命名冲突 |
| `output/library/` | 已物化的资料、重复件和可读隔离件 |
| `output/_index/` | 目录与字段证据、谱系、别名、异常、前后路径、事务日志、验证结果及查询 |
| `output/_index/manifest.csv` | 每个来源一行，列出实际落盘路径、原权限、内容哈希、标签和元数据 |
| `output/_index/library.bib` | 有题名且可解析的非重复正文，保留已知字段，缺失字段省略。引用键缺失或冲突时用文件记录 ID 生成本地键 |
| `output/rollback.py` | 自包含恢复程序，读取相邻的事务日志 |
| `output/result.json`、`output/curation_report.md` | 案例合同字段、结果状态、主要计数、异常和门禁 |

请保管 `_index/catalog.json`，其中按条目保留原文件文本摘录。文件名根据规则限定字节长度，原始 Unicode 标题、名称及证据仍记录在清单。扫描检测可访问标记和异常现场，哈希使用实际文件字节。PDF 默认在文字不足或乱码时自动尝试已安装的 Poppler pdftotext、pypdf、PyMuPDF（fitz），无需下载。可用 `--stdlib-only` 锁定标准库路径。提取结果可能随工具和版本变化。OCR、密码处理和联网元数据补全超出 v1.1 覆盖范围。

可通过 `--layout project,topic,year --project "项目名"` 调整规划。检索可单独执行 `python3 scripts/query_library.py --output "$OUT" --kind lineage`。打包接受 `--projection '{"repair_count":"main_result.counts.applied"}'` 或 JSON 文件路径。字段需在案例合同中声明。严格合同以外的门禁结果见 `_index/validation.json`。

## 维护

默认词表、目录类别和版本优先级位于 `config/taxonomy_rules.yaml`，使用可由标准库读取的 YAML 1.2 JSON 子集。输出字段基线位于 `config/output_contract_defaults.json`。规则更新后用新输出库和同一批输入复跑，分别检查元数据缺失、误关联、冲突、哈希和回滚。代码使用 MIT 许可证。
