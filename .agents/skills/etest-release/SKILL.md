---
name: etest-release
description: 发布 ETest-MySQL（E-Test 考培系统）新版本时使用。当需要确定当前版本号与 building、在 CHANGELOG.md 追加发布条目、升级主版本或检查版本徽章时触发。
---

# ETest-MySQL 发版

## 何时使用

准备发布新版本、补写或修改 CHANGELOG 发布条目、确认当前版本号 / building、检查版本徽章是否同步时使用。

## 版本号机制（动手前必读）

- 完整版本 = `{APP_VERSION}.{building}`
  - `APP_VERSION`：定义在 `app/config.py`，是主版本号，只有主版本升级时才改。
  - `building`：`verinfo` 表的 `SUM(pyMC)`（`commModules.getVerInfo()` 第一个返回值，**不是**三项相加）。由 `commFunc.updatePyFileinfo()` 统计，不要手改 `verinfo` 表。
- building 统计规则：扫描**项目根目录**的直接 `.py` 文件（排除以 `test-` 开头的文件）；文件 mtime 变化则对应 `pyMC + 1`，新文件插入 `pyMC = 1`。`app/`、`local_rag/` 等子目录中的 `.py` 不参与统计。
- 登录页、侧边栏、主页、关于页、README 统一显示 `APP_VERSION.building`。
- `CHANGELOG.md` 最新条目的版本号应与发布时的 building 一致。

## 发版步骤

### 1. 冻结改动并确认 building

1. 完成并保存所有代码改动。
2. 刷新统计并读取 building（需本机 MySQL 可用）：

   ```powershell
   python -c "from commFunc import updatePyFileinfo; updatePyFileinfo(); from commModules import getVerInfo; print(getVerInfo()[0])"
   ```

   也可打开应用查看关于页显示的 `building`；或在刷新后查询 `SELECT SUM(pyMC) FROM verinfo`。
3. 若本次只改文档 / 数据、没有根目录 `.py` 变更，沿用当前 building，不要为了凑号改文件。

### 2. 判断是否升级主版本

- 日常迭代：不改 `APP_VERSION`。
- 主版本升级：修改 `app/config.py` 的 `APP_VERSION`，并在该版 CHANGELOG 条目里写明「软件主版本升级为 X.YY」。
- 不要顺手改动 `APPNAME_CN`、`APPNAME_EN`、`LOGIN_TOKEN_KEY` 等无关常量（改 `LOGIN_TOKEN_KEY` 会使已登录用户令牌失效）。

### 3. 追加 CHANGELOG 条目

- 位置：`CHANGELOG.md` 中 `## Todo` 之后、现有最新 `### 版本 ...` 之前。条目必须位于文件前 30 行内（`get_update_content()` 只读前 30 行，否则首页不显示）。
- 标题格式：`### 版本 {APP_VERSION}.{building} (YYYY-MM-DD)`。
- 分类行沿用现有 emoji：`- ✨ 新增`、`- 🚀 优化`、`- 🐞 修复`、`- 📝 数据`、`- 🧹 清理`、`- 🔒 安全`、`- ⚡ 升级`；子项两空格缩进 `  - ...`。
- 第一个 `  - ` 行会被首页「更新内容」取为摘要，写最重要的用户可感知变化。
- 面向用户写结果，尽量少用专业术语：用学员和管理员能看懂的话描述功能变化，如「知识库检索」「保存」「练习记录」；避免 RAG、索引、向量、Embedding、BM25 等技术词，不写函数名、文件名、表名、字段名。确实绕不开的技术词优先换成日常表述（如「大模型」而不是模型名与参数），保持与既有条目相同的语气。不要删除旧版本条目。

### 4. 同步 README 与版本徽章

- README 顶部 `![E-Test ver]`、`![E-Test updated]` 及包版本行会由 `app/ui/common.py` 的 `aboutReadme()` 在打开关于页的 Readme 时自动回写；发版时也可手动把 ver 行改为 `ver-{APP_VERSION}.{building}-blue.svg`，避免仓库里滞后。
- `Images/badges/*.svg` 由登录页 / 关于页调用 `gen_badges.gen_badge()` 自动刷新（`package_info` 去重，并拉取 GitHub commit 徽章），无需手工生成。
- 只有本次确实增删依赖时才改 `requirements.txt`，并同步 README 依赖徽章。

### 5. 验证

- 编译检查改动文件，或启动应用；确认登录页 / 关于页显示 `{APP_VERSION}.building`。
- 首页「更新内容」显示刚写的第一条摘要。
- 确认 `CHANGELOG.md` 新条目在前 30 行内、缩进与分类行格式正确。
- 若手工同步了 README，确认 ver 行与当前版本一致。

### 6. 提交与推送

- 仅在用户明确要求时才执行 Git 提交或推送。
- 提交信息沿用仓库风格：`feat:` / `fix:` / `docs:` / `chore:` + 中文摘要（发版可用 `chore: 发布 {APP_VERSION}.{building}`）。
- 用户要求 push 时默认提交工作区全部改动，不自行挑选排除；`.gitignore` 已排除的敏感/本地产物不入库。
- 不要提交 `.key.salt`、`mysql_pool.py`、`QuesRefer/`、`ExamResult/`、`ID_Photos/`、`*.log` 等。

## 常见坑

- building 是 `SUM(pyMC)`，不是前一版本号 +1，也不是 verinfo 各列之和。
- 改了 `app/` 等子目录的 `.py` 不会增长 building；只改非 `.py` 文件也不会。
- 改了根目录 `.py` 后要先运行 `updatePyFileinfo()` 再统计，程序启动 / 关于页也会自动刷新。
- 不要把新条目插到超过 30 行的位置，也不要破坏 `- 分类` 与两个空格缩进的 `  - 内容` 格式，否则首页摘要解析失败。
- 写完逐条检查是否出现专业术语或内部名词（函数、文件、表、字段、算法名），有则改成用户视角的日常描述。
- 版本号与 building 查询依赖本机 MySQL 配置（`mysql_pool.py`、`.mysql.cnf`，不入库）；换电脑需先配置好。
