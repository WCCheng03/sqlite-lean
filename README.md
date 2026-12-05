# sqlite-lean

sqlite-lean 是一套从 DictionaryData 数据集整理而来的轻量级 SQLite 学习资料合集，包含 558 个 `user_version = 17` 的 SQLite 数据库，专门用于导入[“第一句”（First Sentence）](https://github.com/WCCheng03/first-sentence-mobile)移动应用，在设备本地进行离线学习。每个 `definitions_json` 数组项只包含一个词性的释义。

## 下载

- **Releases（推荐）**：到本仓库的 Releases 页面下载 `v1.0.1` 对应的分类 ZIP 包，每个 ZIP 内是若干 `.db` 数据库文件和一份清单。
- **仓库 `data/` 目录**：如果只需要少量文件，也可以直接在仓库的 `data/` 目录中选择下载单个 `.db` 文件。

这些文件是 SQLite 数据库，不是 `.sql` 脚本，不需要执行 SQL 导入。

## 克隆说明

`.db` 文件通过 Git LFS 存储。要克隆整个仓库，请先安装 [Git LFS](https://git-lfs.com/)，然后在克隆前执行：

```bash
git lfs install
```

## 解压 Releases

从 Releases 下载分类 ZIP 包后，解压到任意本地目录即可，包内的 `.db` 文件保持原文件名，可直接导入应用。

## 导入应用

1. 打开[“第一句”](https://github.com/WCCheng03/first-sentence-mobile)应用的「学习数据」页面。
2. 点按「添加资源素材」，选择「导入学习资料」。
3. 选择刚下载或解压出的 `.db` 文件。

## 选择学习计划

导入成功后，回到「学习数据」页面点按「设置学习计划」，即可为导入的资料创建并开始学习计划。

## 数据维护

`definitions_json` 必须是非空字符串数组，并且每个数组项最多只含一个词性。校验和打包会拒绝旧的混合格式。维护现有数据库时，先试运行，再写回：

```bash
python scripts/normalize_definitions.py --data data
python scripts/normalize_definitions.py --data data --write
```

## 相关文件

- “第一句”应用：[WCCheng03/first-sentence-mobile](https://github.com/WCCheng03/first-sentence-mobile)
- 数据库结构说明：[schema/lean-sqlite.md](schema/lean-sqlite.md)
- 完整目录清单（558 个资料包）：[catalog.json](catalog.json)

## 许可证

- 数据内容：Apache-2.0（见 [LICENSE-DICTIONARYDATA](LICENSE-DICTIONARYDATA)）。
- 脚本和文档：MIT（见 [LICENSE](LICENSE)）。

## 联系方式

数据用途咨询或权利相关投诉请联系：`MAINTAINER_EMAIL`
