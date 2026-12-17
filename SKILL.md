---
name: literature-auto-curator
description: "Curates and reorganizes local research material directories using Python 3.9+ stdlib over read-only /input into /app/work and /app/output per case.json output_contract while loading scripts, rules, schemas, and examples from the skill root (科研文献自动分类、受控标签、规范命名、三层去重、版本谱系、检索与可验证回滚). Use when tasks ask to classify, tag, rename, deduplicate, audit versions or companions, quarantine unreadable files, or build searchable rollback-safe libraries. Do not use for live literature search, full-text translation, prose polishing, or OCR/decryption against external databases."
---

# 文献与资料自动分类
接收已有资料目录、工作单和输出约定，交付可用目录、索引、变更证据与恢复入口。
按以下六步实际执行，最终依据 `$OUT/final_reply_brief.md` 给出磁盘证据和未解决项。

执行预算：单案 64 次模型请求、900 秒，单轮路由有效输出上限 4096 tokens。单次写入
JSON/参数控制在 3000 tokens 内；命令输出统一带 `--summary --max-chars 3500` 或重定向
日志后用 `head -c 3500` 读取，禁止裸读大文件。最终答复直接依据 `$OUT/final_reply_brief.md`
（不超过 1,100 字符），严禁把整份报告或索引贴入对话。每段命令都在全新 Shell 中运行：
不继承上一回合变量，不切换目录，不开启 errexit。

## 1. 确定案例范围并生成启动保底与双骨架
- 先读取原始 `case.json` 与随附 `task.md`，保留原始 `case_id`；以工作单指定的
  资料根目录、授权模式、目录规则和问题为准。平台的目录名可能因案例而异。
- 默认把材料复制到输出库。官方 `/input` 只读，使用复制模式。
- 读取完整 `output_contract`，记下字段、结构、所需的检索问题和产物路径。
- `schemas/` 提供 questions 与 classifications 的正式 JSON Schema；`examples/` 含
  `ILLUSTRATIVE_EXAMPLE_ONLY` 标记，仅用于核对接口和结构。

```sh
export PYTHONDONTWRITEBYTECODE=1
SKILL_ROOT="${SKILL_DIR:-/skills/weekly-skill}"
[ -d "$SKILL_ROOT/scripts" ] || { echo "Invalid SKILL_ROOT: $SKILL_ROOT" >&2; exit 2; }
INPUT_DIR="${INPUT_DIR:-/input}"; CASE="${CASE_FILE:-$INPUT_DIR/case.json}"
WORK="${WORK_DIR:-/app/work}"; OUT="${OUTPUT_DIR:-/app/output}"
mkdir -p "$WORK" "$OUT"
MATERIALS="${MATERIALS_DIR:-$(python3 -B "$SKILL_ROOT/scripts/scan_inventory.py" --resolve-materials --case "$CASE" --input-base "$INPUT_DIR")}"
[ -d "$MATERIALS" ] || { echo "Invalid MATERIALS: $MATERIALS" >&2; exit 2; }
ls -la "$INPUT_DIR"; head -c 3500 "$CASE"; head -c 3500 "$INPUT_DIR/task.md" 2>/dev/null || true
python3 -B "$SKILL_ROOT/scripts/scan_inventory.py" --bootstrap --case "$CASE" --input "$MATERIALS" --work "$WORK" --output "$OUT" --summary --max-chars 3500
```

- `--bootstrap` 落盘 `$WORK/scope.json`、`$WORK/questions_skeleton.json`、
  `$WORK/classifications_skeleton.json`，并立即生成严格契约安全的启动保底
  `$OUT/result.json`、`$OUT/_index/validation.json`、`$OUT/curation_report.md`、
  `$OUT/final_reply_brief.md` 与 `$WORK/partial_diagnostics.json`（partial）。
- `case.json` 损坏或资料根不可读时，同样先落盘保底产物再返回 2；按简报如实交付。
- 平铺 `/input` 时自动排除 `case.json` 与 `task.md` 控制文件；可用 `--exclude` 追加
  工作单确认的相对路径。资料根目录与工作区、输出目录必须分开。

## 2. 盘点真实文件和可读证据
```sh
export PYTHONDONTWRITEBYTECODE=1
SKILL_ROOT="${SKILL_DIR:-/skills/weekly-skill}"
[ -d "$SKILL_ROOT/scripts" ] || { echo "Invalid SKILL_ROOT: $SKILL_ROOT" >&2; exit 2; }
INPUT_DIR="${INPUT_DIR:-/input}"; CASE="${CASE_FILE:-$INPUT_DIR/case.json}"
WORK="${WORK_DIR:-/app/work}"; OUT="${OUTPUT_DIR:-/app/output}"
mkdir -p "$WORK" "$OUT"
MATERIALS="${MATERIALS_DIR:-$(python3 -B "$SKILL_ROOT/scripts/scan_inventory.py" --resolve-materials --case "$CASE" --input-base "$INPUT_DIR")}"
[ -d "$MATERIALS" ] || { echo "Invalid MATERIALS: $MATERIALS" >&2; exit 2; }
python3 -B "$SKILL_ROOT/scripts/scan_inventory.py" --input "$MATERIALS" --case "$CASE" --work "$WORK" --output "$OUT" --emit-skeleton --summary --max-chars 3500
```

- 分页续读用 `--work "$WORK" --summary --offset 25 --max-chars 3500`（无需 `--input`）；
  单文件详情用 `--entry <相对路径或ID> --max-chars 3500`。先读摘要，再按需查看提取片段。
  核对资料根目录、相对路径、文件类型、权限、大小、SHA-256 和解析状态。
- 目录无法枚举时保留目录事件，标为 partial；守恒门禁只核对实际发现的条目。
  符号链接和非普通文件保留跳过记录，按实际可访问权限操作。
- PDF 检查头部、尾标记、加密线索、图像与可提取文字；文本不足 80 字符或疑似乱码时
  自动尝试本机 pdftotext、pypdf、fitz，均不可用时用标准库。`--stdlib-only` 禁用增强。
- 核对 Info、XMP 与首页参考文献之前的标识。创建日期不是出版年；出版年须另有证据。
- DOCX 解析正文与核心属性。BibTeX、RIS、CSV、TSV、JSON、ENW、NBIB 解析条目。
  MD、TXT、TeX、HTML/HTM、XML、YAML/YML 提取文本；GB18030 与可逆乱码按文件记录。
- 从行政版本说明、别名表和参考文献目录核对映射；路径或书目关系不唯一时保留不确定性。
- DOI 或 arXiv 字符串先判明标识哪份资料；引用文献中的标识属于引用对象。
- 刷新后的 `classifications_skeleton.json` 逐条列出 id、target、source、parse_status、
  editable、missing_fields；裁决字段 excerpt、category、version、metadata、aliases 全留空。

## 3. 生成分类、去重和版本计划
```sh
export PYTHONDONTWRITEBYTECODE=1
SKILL_ROOT="${SKILL_DIR:-/skills/weekly-skill}"
[ -d "$SKILL_ROOT/scripts" ] || { echo "Invalid SKILL_ROOT: $SKILL_ROOT" >&2; exit 2; }
INPUT_DIR="${INPUT_DIR:-/input}"; CASE="${CASE_FILE:-$INPUT_DIR/case.json}"
WORK="${WORK_DIR:-/app/work}"; OUT="${OUTPUT_DIR:-/app/output}"
mkdir -p "$WORK" "$OUT"
python3 -B "$SKILL_ROOT/scripts/plan_curation.py" --work "$WORK" --output "$OUT" --summary --max-chars 3500
```

核对 `$WORK/plan.json` 的分类依据、版本边、归档目录、冲突和隔离理由。
规则文件 `config/taxonomy_rules.yaml` 使用 YAML 1.2 的 JSON 子集，可复制调整后用
`--taxonomy` 指定。默认按类别和年份建目录；`--layout` 调整 category、year、topic、
project 维度顺序，项目名由工作单提供，例如 `--layout project,category,year --project "实际项目名"`。

- 标签从 54 个中英受控词匹配，优先正文和目录关键词，同义词合并，默认最多 8 项；
  上位词见 broader_terms。每项记录原词、原文位置和规范标签。
- 元数据字段为标题、作者、年份、期刊或会议、DOI、arXiv；缺失保留 JSON null。
- 命名在作者、年份、标题、版本可得时使用已证实的值，并安全裁剪 UTF-8 字节长度；
  缺标题用原名，未知年份进 unknown-year，无法确定类别进 unclassified。
- 同名异内容分配哈希短后缀并记录冲突，每个来源保留单独索引记录，零覆盖。

按证据强度核查三层身份：SHA-256 完全相同记录代表件并分别归档字节；DOI 或 arXiv
系列相符核对角色和修订号，不同字节保持独立；标题、首作者、年份与明确别名用于候选
关联，无法定向时保留冲突。版本边由较早角色指向后续版本（预印本、会议版、修订版、
正式版及正式版修订）；补充材料和勘误保留独立条目，由证据最强的母文献指向。

人工/Agent 补证：从 `$WORK/classifications_skeleton.json` 复制为
`$WORK/classifications.json`（可只留有变动的条目），逐字核对 excerpt 后在重新规划时
传 `--classifications "$WORK/classifications.json"`；兼容 `--review` 列表写法。
字段速查（TODO、TBD、placeholder、待填等占位符一律被硬拦截并返回 2）：

| 字段 | 要求 |
|---|---|
| target / source | 唯一相对路径或文件名；重名时给完整相对路径 |
| excerpt | 逐字来自 source 提取文本的可核对片段，禁止编造 |
| metadata | 仅限 title、authors、year、venue、doi、arxiv，值须出现在 excerpt |
| category | 词表 category_directories 之一 |
| version | preprint、conference、revision、version_of_record、published_revision、supplementary_material、erratum |
| aliases | 字符串数组，逐个出现在 excerpt |

全部裁决字段留空的骨架条目安全跳过；任一覆写非空必须附真实匹配的 excerpt。复核与
现有字段冲突时保留两条证据，检查目录和索引中的冲突说明。

## 4. 真实物化、幂等双遍与回滚预检
```sh
export PYTHONDONTWRITEBYTECODE=1
SKILL_ROOT="${SKILL_DIR:-/skills/weekly-skill}"
[ -d "$SKILL_ROOT/scripts" ] || { echo "Invalid SKILL_ROOT: $SKILL_ROOT" >&2; exit 2; }
INPUT_DIR="${INPUT_DIR:-/input}"; CASE="${CASE_FILE:-$INPUT_DIR/case.json}"
WORK="${WORK_DIR:-/app/work}"; OUT="${OUTPUT_DIR:-/app/output}"
mkdir -p "$WORK" "$OUT"
python3 -B "$SKILL_ROOT/scripts/apply_library.py" --work "$WORK" --output "$OUT" --mode copy --max-chars 3500 > "$WORK/apply.log"
head -c 3500 "$WORK/apply.log"
python3 -B "$OUT/rollback.py" --dry-run --verify --max-chars 3500 > "$WORK/rollback_verify.log"
head -c 3500 "$WORK/rollback_verify.log"
```

- 独占锁下事务化落盘，内置幂等双遍核验零漂移；硬链接受限时降级原子改名。仅对
  获得移动授权的可写资料库使用 `--mode move`，验证目标后移除原路径。
- 真实回滚用 `python3 "$OUT/rollback.py"`。复制模式验证原件后撤销受管副本，
  移动模式先验证并恢复源路径和字节。目标、原件或日志偏离时先查看错误。
- 需要改分类规则时，用新工作区和输出目录重新创建计划；已回滚日志保留可核对记录。

## 5. 用索引完成查询和审计
```sh
export PYTHONDONTWRITEBYTECODE=1
SKILL_ROOT="${SKILL_DIR:-/skills/weekly-skill}"
[ -d "$SKILL_ROOT/scripts" ] || { echo "Invalid SKILL_ROOT: $SKILL_ROOT" >&2; exit 2; }
INPUT_DIR="${INPUT_DIR:-/input}"; CASE="${CASE_FILE:-$INPUT_DIR/case.json}"
WORK="${WORK_DIR:-/app/work}"; OUT="${OUTPUT_DIR:-/app/output}"
mkdir -p "$WORK" "$OUT"
python3 -B "$SKILL_ROOT/scripts/query_library.py" --output "$OUT" --case "$CASE" --summary --max-chars 3500 > "$WORK/query_summary.json"
head -c 3500 "$WORK/query_summary.json"
```

- 全量答案完整写入 `_index/answers.json`；stdout 为受控 JSON 摘要或限流列表。
- 仅当 `task.md` 存在 `case.json` 未收录的补充问题时，复制 `questions_skeleton.json`
  为 `$WORK/questions.json`，填入真实 id 与原问题文字，传 `--questions "$WORK/questions.json"`。
  空问题或占位符返回 2。kind 枚举 search、quarantine、duplicates、lineage、operations；
  filters 允许键见 `schemas/questions.schema.json`（alias、doi、arxiv、sha256、tag、
  title、path、status、category、year、version、author、authors、venue、destination、citekey、id）。
- 单次查询可用 `--query`、`--kind` 及精确的 `--filter KEY=VALUE`；歧义问题用过滤字段补查。
- 自然语言查询优先精确标识，再看标题、作者、年份和刊名，最后看标签和正文摘录；
  证据相同时优先展示已确认的正式版。多步推理分别检索并在最终说明中引用对应结果。
- 未命中保留 unresolved，记录缺少的标识、证据或输入。

## 6. 按案例合同验证并交付
```sh
export PYTHONDONTWRITEBYTECODE=1
SKILL_ROOT="${SKILL_DIR:-/skills/weekly-skill}"
[ -d "$SKILL_ROOT/scripts" ] || { echo "Invalid SKILL_ROOT: $SKILL_ROOT" >&2; exit 2; }
INPUT_DIR="${INPUT_DIR:-/input}"; CASE="${CASE_FILE:-$INPUT_DIR/case.json}"
WORK="${WORK_DIR:-/app/work}"; OUT="${OUTPUT_DIR:-/app/output}"
mkdir -p "$WORK" "$OUT"
python3 -B "$SKILL_ROOT/scripts/validate_and_pack.py" --case "$CASE" --work "$WORK" --output "$OUT" --summary --max-chars 3500 > "$WORK/pack_summary.json"
head -c 3500 "$WORK/pack_summary.json"
head -c 1200 "$OUT/final_reply_brief.md"
```

打包时传入与查询相同的 `--questions` 参数（如有）。按原 `output_contract` 比对
`result.json` 的字段和形状；`--projection` 映射专用字段，接受内联 JSON 或映射文件
路径，例如 `--projection '{"repair_count":"main_result.counts.applied"}'`。

封闭契约规则：`result.json` 严格仅输出 `output_contract` 允许的键。契约声明允许
status（含枚举映射如 incomplete）才写入；`additionalProperties: false` 且未声明
status 时绝不硬插 status 或 case_id。全量运行状态（complete/partial）、五道门禁、
未解决合同字段与回滚证据统一存放在 `_index/validation.json`、
`$WORK/partial_diagnostics.json` 与 `curation_report.md`。

五道门禁核对：覆盖守恒（扫描、索引、操作一一对应）；六类覆盖（类型、元数据、目录、
重复、版本、权限与来源）；证据和例外（字段标签可追溯、异常显式降级）；磁盘和恢复
（目标哈希、重跑与回滚验证）；案例合同（原始 case_id、声明字段、实际值）。核对
`_index/manifest.csv` 全部文件行与 `_index/library.bib` 有题名的非重复正文条目。

不可恢复 exit 2 保底：任一步骤或打包返回 2 且根因不可自动修复（如源目录权限拒绝、
合同必填字段无真实材料支撑）时，严禁删除或覆写已物化的 `$OUT/library/` 与 `_index/`；
检查 `$WORK/partial_diagnostics.json`、`_index/validation.json` 与
`$OUT/final_reply_brief.md`，按简报如实交付可用产物、隔离/未决项与回滚核验状态，
严禁宣称严格契约已通过。可恢复失败修复后复核；交付前核对产物路径确实存在。
## 异常处理
| 实际信号 | 处理和交付证据 |
|---|---|
| 路径权限不足、符号链接或特殊文件 | 记录来源和权限，标记不可用，目标及内容哈希留空 |
| PDF 头部或 EOF 异常 | 有可读原字节时哈希归档到隔离目录，标记 corrupt_pdf |
| PDF 检出加密 | 归档原字节并记录 encrypted_pdf，出版字段留空 |
| PDF 图像存在、未获取文字 | 记录 scanned_no_text 或提取受限，保留字节并提示复核 |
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
