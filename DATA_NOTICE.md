# 数据说明（DATA NOTICE）

## 许可证划分

- **数据内容**：Apache-2.0。每个 SQLite 数据库中的数据内容按上游数据集的 Apache-2.0 许可证提供。
- **脚本和文档**：MIT。仓库中的 Python 脚本、Markdown 文档和 CI 配置使用 MIT 许可证（见 [LICENSE](LICENSE)）。

## 上游来源

- 上游数据集名称：`DictionaryData`。
- 未提供公开的原始 URL（`source_url` 为 `null`）。
- Apache-2.0 许可证全文已随仓库提供，见 [LICENSE-DICTIONARYDATA](LICENSE-DICTIONARYDATA)；该文件的 SHA-256 为 `C71D239DF91726FC519C6EB72D318EC65820627232B2F796219E87DCF35D0AB4`。
- Apache-2.0 许可证的官方地址：<https://www.apache.org/licenses/LICENSE-2.0>。
- 公开证据 ID：`EVID-DICTIONARYDATA-APACHE2-C71D239D`。

## 修改内容

相对上游数据集，本仓库进行了以下处理：

1. CSV 数据抽取（CSV extraction）。
2. 按书籍拆分（book splitting）。
3. 生成练习题目（generated questions）。
4. 字段选择（field selection）。
5. 两表 SQLite 转换（two-table SQLite conversion）。
6. VACUUM 空间整理。
7. 将 `definitions_json` 中粘连的多个词性拆分为独立数组项。

## 版权与商标

资料包中出现的出版社名称与版次信息仅用于署名和溯源，不构成对任何商标或品牌权利的授权许可。

## 权利投诉

如认为仓库中的内容侵犯了你的权利，或对数据的授权和署名有疑问，请联系维护者：`MAINTAINER_EMAIL`
