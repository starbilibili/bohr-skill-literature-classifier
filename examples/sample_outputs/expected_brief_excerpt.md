<!-- ILLUSTRATIVE_EXAMPLE_ONLY · 合成示例 final_reply_brief.md 样板（<=1,100 字符），非官方结果 -->
## complete 样板
```text
# 文献资料整理简报 · illustrative-local-case
内部状态: complete
发现 1 / 索引 1 / 落盘 1 / 跳过 0 / 失败 0
分类: unclassified=1
精确重复 0 件；隔离/不可用 0 件；命名冲突 0 件
有向版本/伴随边 0 条；身份/方向待核冲突 0 条；元数据冲突 0 条；目录枚举缺口 0 处
问答 1/1
门禁 5/5
回滚预检 verified (checked=1)；入口 python3 rollback.py
产物: result.json, curation_report.md, final_reply_brief.md, rollback.py, _index/manifest.csv, _index/library.bib, _index/validation.json, _index/answers.json
局限: 无阻断；未决项与证据缺口见报告第 6 节
```

## 不可恢复 exit 2 降级 partial 样板
```text
# 文献资料整理简报 · illustrative-local-case
内部状态: partial（result.json 按封闭契约仅输出允许键）
发现 0 / 索引 0 / 落盘 0 / 跳过 0 / 失败 0
门禁 0/5，未过: file_conservation（validation interrupted: FileNotFoundError）
回滚预检 unavailable (checked=0)；入口 python3 rollback.py
局限: 缺少 _index/catalog.json；保留已物化产物，修复后重跑对应步骤
```
