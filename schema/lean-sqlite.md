# SQLite 数据库结构说明

本仓库中的每个 `.db` 文件都是独立的 SQLite 数据库，结构完全一致。

## 版本

数据库的 `PRAGMA user_version` 固定为 `17`。版本不同的数据库不属于本发行版，不应使用。

## 表

每个数据库只包含两张业务表：

- `learning_packs`：资料包元信息，恰好一行，主键为 `id`。
- `source_words`：词条和练习题目，主键为 `(pack_id, id)`，其中 `pack_id` 关联 `learning_packs(id)`。

下表列出校验器要求的最小必需列（完整定义见 `scripts/lean_sqlite.py`）。实际数据库可能包含更多列，但必需列不允许缺失。

| 表 | 必需列 |
| --- | --- |
| `learning_packs` | `id`, `version`, `title`, `description`, `language_code`, `language_name`, `language_native_name`, `source_kind`, `source_file_name`, `source_sha256`, `source_page_count` |
| `source_words` | `pack_id`, `id`, `sort_index`, `headword`, `reading`, `part_of_speech`, `sense_key`, `definitions_json`, `examples_json`, `forms_json`, `questions_json` |

`source_words` 中的 `definitions_json`、`examples_json`、`forms_json` 和 `questions_json` 都是 JSON 文本列。`definitions_json` 和 `questions_json` 必须能解析为 JSON 数组。

`definitions_json` 还必须满足以下约束：

- 数组至少包含一个元素。
- 每个元素都是非空字符串。
- 每个元素最多包含一个词性。例如 `["n.释义", "v.释义"]` 有效，`["n.释义v.释义"]` 无效。
- `(pl.)` 等括号内缩写属于当前释义，不作为新的词性边界。

## 索引

数据库中包含以下命名索引：

| 索引名 | 所在表 | 索引列 |
| --- | --- | --- |
| `learning_packs_language` | `learning_packs` | `language_code`, `updated_at` |
| `source_words_pack_sort` | `source_words` | `pack_id`, `sort_index` |

主键会自动产生 `sqlite_autoindex_*` 索引，属于 SQLite 内部索引，不属于命名索引要求。

## 文件大小限制

每个 `.db` 文件必须小于 64 MiB。当前 `v1.0.1` 的 558 个数据库全部满足该限制。

## 校验

完整发行版校验命令：

```bash
python scripts/verify_release.py --data data --catalog catalog.json
```

该命令会逐个检查 `integrity_check`、`user_version`、表和必需列、条目数量以及 SHA-256。

修复旧数据库中的混合词性字符串：

```bash
python scripts/normalize_definitions.py --data data
python scripts/normalize_definitions.py --data data --write
```
