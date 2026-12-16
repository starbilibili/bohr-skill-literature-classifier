---
name: literature-auto-curator
description: "整理已有科研资料库，实际建立目录、命名、归档重复件，保留论文版本和伴随材料关系，并交付可检索索引与可验证回滚。适用于成批 PDF、文档与文献目录的分类、去重、修复和移交。"
---

# 文献与资料自动分类

接收已有资料目录、工作单和输出约定，交付可用目录、索引、变更证据与恢复入口。
按以下六步实际执行。最终给出磁盘证据和未解决项。

## 1. 确定案例范围和运行路径

- 先运行 `ls -la /input` 确认材料与控制文件位置，再读取原始 `/input/case.json` 和随附的 `task.md`，保留原始 `case_id`。
- 以工作单指定的资料根目录、授权模式、目录规则和问题为准。
- 从案例文件及实际目录结构确认资料路径。平台的目录名可能因案例而异。
- 默认把材料复制到输出库。官方 `/input` 使用复制模式。
- 将 `/app/work` 用于中间文件，将 `/app/output` 用于最终资料和报告。
- 资料根目录与工作区、输出目录分开。若 `/input` 平铺材料与控制文件，
  仅排除工作单确认的控制文件。可重复使用 `--exclude`，传入相对路径，例如 `--exclude case.json --exclude task.md`。
- 读取完整 `output_contract`，记下字段、结构、所需的检索问题和产物路径。
- 对原案例中只有工作单载明的问题，转录成工作区的 JSON 数组，并保留原始问题 ID 和文字。
- 示例文件含 `ILLUSTRATIVE_EXAMPLE_ONLY`，适合核对接口和结构。

官方 DeepSeek Harness 从 `/skills/weekly-skill` 安装本 Skill。
本地或其它安装位置从实际 `SKILL.md` 所在目录解析相对路径 `scripts/`、
`config/` 和 `examples/`。脚本按自身路径读取默认配置。

```sh
export PYTHONDONTWRITEBYTECODE=1
SKILL_ROOT=/skills/weekly-skill
WORK=/app/work
OUT=/app/output
CASE=/input/case.json
mkdir -p "$WORK" "$OUT"
```

把 `MATERIALS` 设置为案例实际资料根目录。预算较紧时先盘点并落盘，再补证和回答。
脚本使用 Python 3.9+ 标准库。核心流程可离线执行。

## 2. 盘点真实文件和可读证据

```sh
python3 "$SKILL_ROOT/scripts/scan_inventory.py" --input "$MATERIALS" --work "$WORK"
```

- 先读 `$WORK/scan_digest.md`，再根据需要查看 `inventory.json` 中的条目和提取片段。
- 核对资料根目录、相对路径、文件类型、权限、大小、SHA-256 和解析状态。
- 目录无法枚举时保留目录事件，标为 `partial`。守恒门禁只核对实际发现的条目。
- 每个明示的符号链接和非普通文件保留跳过记录。按实际可访问权限操作。
- PDF 检查头部、尾标记、加密线索、图像与可提取文字。
- PDF 文本不足 80 字符或疑似乱码时自动尝试本机 pdftotext、pypdf、fitz，均不可用时用标准库。
- `--optional-tools` 保留自动模式，`--stdlib-only` 禁用增强。检查 `inspection.extractor` 和页面行号。
- 核对 Info、XMP 与首页参考文献之前的标识。创建日期保存在检查记录中，出版年须另有证据。
- 碰到复杂字体、CID、字形映射或容器结构时，按可用工具核查实际页面。
- 对扫描件记录图像线索、文字提取状态和所需人工复核。解析状态保留在清单。
- DOCX 解析正文和部分核心属性。BibTeX、RIS、CSV、TSV、JSON、ENW、NBIB 解析条目。
- MD、TXT、TeX、HTML/HTM、XML 与 YAML/YML 提取文本。YAML 仅处理简单键值与行内列表。
- 解码按文件记录，已识别的可逆乱码修复只用于读取；两种材料字节均按原样复制。
- 从行政版本说明、别名表和参考文献目录核对映射。若路径或书目关系不唯一，保留不确定性。
- 看到 DOI 或 arXiv 字符串时先判明它标识哪份资料，引用文献中的标识属于引用对象。

## 3. 生成分类、去重和版本计划

```sh
python3 "$SKILL_ROOT/scripts/plan_curation.py" --work "$WORK" --output "$OUT"
```

核对 `$WORK/plan.json`，重点检查分类依据、版本边、归档目录、冲突和隔离理由。
在物化之前，可按案例约定复制并调整 `config/taxonomy_rules.yaml`，通过
`--taxonomy` 指定调整后的文件。规则文件使用 YAML 1.2 的 JSON 子集。

- 默认按文献类别和年份建立目录，规则可调整 `directory_layout` 的维度顺序。
- 支持的维度为 `category`、`year`、`topic`、`project`。项目名称由工作单提供。
- 例如规划时追加 `--layout project,category,year --project "实际项目名"`。项目维度需出现在布局中。
- 标签从 54 个中英受控词匹配，优先处理正文和目录关键词，同义词合并，默认最多 8 项。
- 上位词见 `broader_terms`，作为层级信息保留。每项记录原词、原文位置和规范标签。多标签共享一份物化文件。
- 元数据字段为标题、作者、年份、期刊或会议、DOI、arXiv。缺失保留 JSON `null`。
- 文件命名在作者、年份、标题、版本可得时使用已证实的值，并安全裁剪 UTF-8 字节长度。
- 缺少标题时以原名生成可读文件名，元数据继续保留缺失状态。
- 未知年份使用 `unknown-year` 目录，无法确定类别的材料进入 `unclassified`。
- 同名异内容分配哈希短后缀，记录冲突。每个来源保留单独索引记录。

按证据强度核查三层身份。

1. SHA-256 完全相同，记录代表件和重复来源，并分别归档字节。
2. DOI 或 arXiv 系列相符，核对角色和修订号；不同字节保持独立。
3. 标题、首作者、年份与明确别名用于候选关联；无法定向时保留冲突。
   
版本边由较早角色指向后续版本。核对预印本、会议版、修订版、正式版及正式版修订。
补充材料和勘误保留独立条目，由证据最强的母文献指向，母件不明时记录候选。
对原版、Zotero 条目或发行商修订之类的提问，使用资料中实际存在的行政记录和出版标识。
若文本层提取到了字段但自动识别遗漏，可将核实的字段写入 `$WORK/review.json`。

```json
[
  {
    "target": "资料.pdf",
    "source": "资料.pdf",
    "excerpt": "这里填写实际提取文本中的可逐字核对片段",
    "metadata": {"title": "片段中出现的实际标题"}
  }
]
```

在重新规划时追加 `--review "$WORK/review.json"`。每条记录中的实际值须出现在对应片段。
也可为经复核的条目设置 `version`，例如 `version_of_record`，并附支持该判断的片段。
目标和来源支持唯一文件名或相对路径。重名时提供完整相对路径。
可用词表中的 `category` 覆写分类，用 `aliases` 字符串数组覆写别名。别名须逐个出现在摘录中。
核对 Markdown 表格的文件、别名、版本列，以及 BibTeX 引用键和 Zotero 附件路径的对应关系。
复核与现有字段冲突时保留两条证据，检查目录和索引中的冲突说明。

## 4. 真实物化并自检

```sh
python3 "$SKILL_ROOT/scripts/apply_library.py" --work "$WORK" --output "$OUT" --mode copy
```

- 输出库在 `$OUT/library/`。正常件、重复归档和可读隔离件各有可定位路径。
- 无法读字节的项具备权限、路径及跳过记录。目标路径和事后哈希为空。
- 物化先校验输入哈希，再以排他方式建立目标，最后核验目标哈希。
- 输出副本保留用户写权限，原权限见 `original_mode`。硬链接受限时在独占锁下核对空位并原子改名。
- 物化和回滚期间保持目录独占，避免其它程序同时写入。
- 权限或哈希变化、磁盘和重名冲突都会留下失败记录。
- 日志中有事务状态。重试时使用已保存的计划、同一输出和同一模式。
- 执行器自动跑第二遍，检查操作状态与日志稳定性，并运行生成的回滚校验。
- 授权的可写资料库支持 `--mode move`，验证目标后移除原路径。
- 官方提交前保留已物化的结果，并仅进行只读回滚检验。

```sh
python3 "$OUT/rollback.py" --dry-run --verify
```

真实回滚使用 `python3 "$OUT/rollback.py"`。复制模式验证原件后撤销已管理的目标，
移动模式先验证并恢复源路径和字节，再撤销目标。目标、原件或日志偏离时先查看错误。
需要改分类规则时，使用新工作区和输出目录重新创建计划；已回滚日志保留可核对记录。

## 5. 用索引完成查询和审计

```sh
python3 "$SKILL_ROOT/scripts/query_library.py" --output "$OUT" --case "$CASE"
```

- 用原问题文字和 ID 生成 `_index/answers.json`。工作单补充问题通过 `--questions` 传入。
- 单次查询可用 `--query`、`--kind` 及精确的 `--filter KEY=VALUE`。
- 可用过滤字段包括 `alias`、`doi`、`arxiv`、`sha256`、`tag`、`title`、`path`、
  `status`、`category`、`year`、`version`、`author`、`authors`、`venue`、`id`、`destination`、`citekey`。歧义问题用过滤字段补查。
- 按问题核对 `matches` 与关联边，回答中包含可定位的来源、路径、哈希或行政记录片段。
- 未指定类型时按问题识别审计意图。四类审计均可单独传入，例如 `--kind operations`。
- 审计问题可用 `--kind quarantine`、`duplicates`、`lineage`、`operations` 定位证据。
- 自然语言查询优先精确标识，再看标题、作者、年份和刊名，最后看标签和正文摘录。证据相同时优先展示已确认的正式版。存在多步推理时，分别检索并在最终说明中引用对应结果。
- 未命中保留 `unresolved`，记录缺少的标识、证据或输入。

## 6. 按案例合同验证并交付

```sh
python3 "$SKILL_ROOT/scripts/validate_and_pack.py" --case "$CASE" --work "$WORK" --output "$OUT"
```

打包时传入与查询相同的 `--questions` 参数（如有）。
按原 `output_contract` 比对 `result.json` 的字段和形状。用 `--projection` 映射专用字段。
该参数接受以左花括号开头的内联 JSON 或映射文件路径，两种写法任选其一。

- `--projection '{"repair_count":"main_result.counts.applied"}'`
- `--projection "$WORK/projection.json"`，文件内容为同一 JSON 对象。

`summary` 按声明取文字或计数。缺失可选字段可省略，严格合同只写允许的键。
若严格合同未开放状态或门禁字段，另查报告和 `_index/validation.json`。
核对 `_index/manifest.csv` 全部文件行与 `_index/library.bib` 有题名的非重复正文条目。
附带 `curation_report.md` 与 `_index/` 中的来源、操作日志和成功物化路径。

五道门禁核对以下内容。

1. 覆盖守恒，扫描、目录索引和操作记录对每个输入条目一一对应。
2. 六类覆盖，文件类型、元数据、目录、重复、版本、权限与来源。
3. 证据和例外，字段与标签可追溯，异常文件显式降级，候选保持可见。
4. 磁盘和恢复，目标哈希、复制或移动的状态、重跑和回滚验证。
5. 案例合同，原始 `case_id`、声明字段和可解析的实际值。

脚本因门禁失败返回 2 时，读取产出的报告和 `result.json`，修复可恢复失败后复核。
交付前核对产物路径确实存在。对照问题逐一注明是否已回答、证据和仍需核实的内容。
文件已守恒但存在隔离、权限问题或未解问题时，顶层仍可为 `partial`。

## 异常处理

| 实际信号 | 处理和交付证据 |
|---|---|
| 路径权限不足、符号链接或特殊文件 | 记录来源和权限，标记不可用，目标及内容哈希留空 |
| PDF 头部或 EOF 异常 | 有可读原字节时哈希归档到隔离目录，标记 `corrupt_pdf` |
| PDF 检出加密 | 归档原字节并记录 `encrypted_pdf`，出版字段留空 |
| PDF 图像存在、未获取文字 | 记录 `scanned_no_text` 或提取受限，保留字节并提示复核 |
| 编码不确定、解析失败或格式未知 | 保留字节到隔离区，描述原因和可能的后续核查 |
| 精确重复或名称冲突 | 记录代表件或唯一目标路径，核验所有目标文件哈希 |
| 版本、补充材料或勘误关系含混 | 保留候选及来源，关联未定时在报告列出 |
| 目标变化或真实回滚条件不符 | 即时登记失败，保持可复核状态，核查事务日志后处理 |

## 适用边界

覆盖现有资料的分类、批量命名、标签、版本关系、索引、核查和恢复。
离线流程依赖原文件与提供的行政记录，可用文本范围共同决定元数据覆盖率。
纯 Python PDF 解析只覆盖常见结构与文字操作，OCR、解密和远程书目补全没有集成。
全文精读、翻译、润色、发现外部文献及判定不存在于材料中的版本均超出范围。
本地测试结果使用自生成资料，平台固定案例的运行与比较由官方 Harness 记录。
