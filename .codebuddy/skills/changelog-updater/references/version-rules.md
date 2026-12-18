# 版本与格式规则

## 版本号公式

完整版本号 = `APP_VERSION` + `.` + `building`

- `APP_VERSION` 来自 `app/config.py`，当前为 `1.15`。
- `building` = `SUM(verinfo.pyMC)`，由 `commModules.getVerInfo()` 的第一个返回值取得。
- 页面显示位置：`app/ui/common.py` 的 `displayAppInfo_static()`，格式为“软件版本: 1.15 building NNNN”。

示例：`APP_VERSION=1.15`、`SUM(pyMC)=5134` → 版本号 `1.15.5134`。

## 计数来源

- `commFunc.updatePyFileinfo()` 扫描项目目录下所有 `.py` 文件（排除以 `test-` 开头的文件）。
- 文件修改时间发生变化时，对应 `verinfo.pyMC` 加 1；新文件会插入一条新记录。
- `getAppVerInfo()` 在一次 rerun 内只执行一次 `updatePyFileinfo()`，然后缓存结果。
- 因此：刚改过 `.py` 文件但尚未运行应用时，数据库里的 `SUM(pyMC)` 还没反映这些改动。脚本会检测未提交的 `.py` 改动并提示；先让用户运行一次应用或明确授权更新计数，不要擅自写库。
- 本 skill 自带的两个脚本也是 `.py` 文件，首次加入项目后会在应用下次运行时被计入，属正常现象。

## 基线补偿记录

2026-12-18 清理天气/热力图时，删除了 `verinfo` 中 `gd_weather`、`hf_weather` 两条统计行，`SUM(pyMC)` 从 5134 降到 5109。为保持版本号单调递增，已向 `etest` 行的 `pyMC` 补回 25，使 `SUM(pyMC)=5134`，与当时 CHANGELOG 最新条目一致。**不要重复补偿。**

## 单调性约束

- 新版本号必须大于 `CHANGELOG.md` 中已有的最新版本号。
- 比较时按数字段逐段比较，不做字符串比较。
- 若 `SUM(pyMC)` 小于或等于最新日志号，停止写入并报告原因。常见原因：从旧备份恢复了数据库、误删了 `verinfo` 记录。
- 禁止为了让数字好看而手工编造版本号。

## 条目格式

```markdown
### 版本 1.15.NNNN (YYYY-MM-DD)

- ✨ 新增
  - 使用者视角的一句话描述

- 🚀 优化
  - 使用者视角的一句话描述
```

约束：

- 新条目插在 `## Todo` 列表之后、现有第一条 `### 版本` 之前。
- 日期使用本地当天日期，格式 `YYYY-MM-DD`。
- 分类标签固定为六类：✨ 新增、🚀 优化、🐞 修复、🔒 安全、🧹 清理、📝 数据。
- 分类行以 `- ` 开头（两个空格缩进不重要），内容行以两个空格加 `- ` 开头。
- `commModules.get_update_content()` 只读取文件前 30 行，找到第一个 `### 版本` 后取第一个 `- ` 行作为更新类型、第一个 `  - ` 行作为更新内容。因此新条目必须排在最前，且第一条内容应是最重要的变化。
- 不要在条目里粘贴大段代码、数据库字段名或内部函数名。

## README 徽章

- README 中版本徽章行形如：`    ![E-Test ver](https://img.shields.io/badge/ver-1.15.5062-blue.svg)`。
- 用 `scripts/sync_readme_badge.py <版本>` 替换该行版本号，其他徽章不动。
- `app/ui/common.py` 的 `aboutReadme()` 会在用户打开「关于」页时按当时版本重写徽章；手动同步是为了避免日志和 README 长期不一致。

## 禁止事项

- 不执行 `git commit`，除非用户明确要求。
- 不修改 `app/config.py` 的 `APP_VERSION`，除非用户明确要求升级主版本。
- 不修改数据库计数来“凑”版本号，唯一例外是上文已记录的基线补偿，且不得重复执行。
