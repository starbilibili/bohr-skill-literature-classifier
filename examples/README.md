# 示例集（ILLUSTRATIVE_EXAMPLE_ONLY）

本目录全部为合成示意材料，仅用于核对接口与产物结构，不代表官方测试集或平台分数。

## 文件

| 文件 | 用途 |
|---|---|
| `sample_case.json` | 最小案例：资料根、检索问题与输出合同 |
| `sample_result.json` | 对应 `result.json` 的核心结构节选 |
| `verify.py` | 自包含演示：临时目录构造 `field-note.md` 跑通全链并与样例比对 |
| `sample_outputs/expected_report_excerpt.md` | `curation_report.md` 6 节表格精华摘录 |
| `sample_outputs/expected_brief_excerpt.md` | `final_reply_brief.md` 的 complete 与降级 partial 样板 |

## 复用

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B examples/verify.py
PYTHONDONTWRITEBYTECODE=1 python3 -B examples/verify.py --keep-out /tmp/s3_demo
PYTHONDONTWRITEBYTECODE=1 python3 -B examples/verify.py --stdlib-only
```

`--keep-out DIR` 保留全部产物供查看；默认在临时目录运行并自动清理。
脚本打印摘要框与 `core_sha256`（核心结构投影的 SHA-256）。
换成自己的资料库时，按根目录 `README.md` 的 3 步接入，工作单骨架见
`schemas/questions.schema.json` 与 `schemas/classifications.schema.json`。
