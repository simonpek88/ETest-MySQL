---
name: changelog-updater
description: ETest-MySQL 项目的更新日志维护技能。当需要记录改动、编写或补充 CHANGELOG.md、生成发版说明、核对版本号或同步 README 版本徽章时使用；按项目公式计算版本号，用通俗语言面向使用者描述变更。
---

# Changelog Updater

## Overview

维护 `CHANGELOG.md`：把本次改动写成使用者看得懂的更新条目，按项目公式生成版本号，并同步 README 版本徽章。仅修改日志与徽章，不提交 Git。

## 何时使用

- 用户要求“更新 CHANGELOG”“记一笔更新”“写版本说明”“写发版说明”。
- 一批代码改动完成后需要落下版本记录。
- 需要核对当前版本号、README 徽章是否与日志一致。

## 必读参考

- 写版本号之前，完整读取 `references/version-rules.md`。
- 组织文案之前，完整读取 `references/writing-style.md`。
- 禁止在未读参考的情况下凭记忆写版本号或文案。

## Workflow

### 1. 收集改动

- 以当前对话中实际发生的改动为准，辅以 `git diff` / `git status` 核对。
- 只记录用户可感知的变化：新增功能、界面变化、修复的问题、数据修正、清理项。
- 排除纯调试、临时脚本、没有用户影响的内部调整。
- 按 `references/writing-style.md` 中的六类分组，一类一条列表项。

### 2. 计算版本号

- 在项目根目录执行：

  ```bash
  python .codebuddy/skills/changelog-updater/scripts/next_version.py
  ```

- 读取输出中的 `suggested_version` 作为新版本号，禁止手工编造或顺手加一。
- 当 `monotonic_ok` 为 `false` 时立即停止并报告，不要强写版本号。
- 当输出提示存在未计数的 `.py` 改动时，提示用户先运行一次应用或明确授权更新计数，不要擅自写数据库。

### 3. 写入条目

- 在 `CHANGELOG.md` 的 `## Todo` 列表之后、现有第一条 `### 版本` 之前插入新条目。
- 严格使用以下结构（注意缩进）：

  ```markdown
  ### 版本 1.15.NNNN (YYYY-MM-DD)

  - 🚀 优化
    - 面向使用者的一句话描述，说明改了什么、对用户有什么影响
  ```

- 分类标签固定为：✨ 新增、🚀 优化、🐞 修复、🔒 安全、🧹 清理、📝 数据。
- `get_update_content()` 只读前 30 行，取第一个 `### 版本` 后的第一个 `- ` 分类和第一个 `  - ` 内容。把最重要的一条放在第一位。
- 文案必须遵守 `references/writing-style.md`。

### 4. 校验条目

- 执行：

  ```bash
  python .codebuddy/skills/changelog-updater/scripts/next_version.py --check-entry
  ```

- 确认 `entry_version` 等于 `suggested_version`，且 `parsed_type` / `parsed_content` 能被解析出来。
- 校验失败先修格式或版本号，不要交付。

### 5. 同步 README 徽章

- 执行：

  ```bash
  python .codebuddy/skills/changelog-updater/scripts/sync_readme_badge.py 1.15.NNNN
  ```

- 该脚本只替换 README 中 `![E-Test ver]` 那一行的版本号，其他徽章不动。

### 6. 收尾

- 报告写入的版本号、分类数量、README 是否已同步。
- 不执行 `git commit`，除非用户明确要求。
- 使用手册与 Demo 知识库不在本技能范围内；RAG 索引重建放到手册大改之后单独处理。

## Resources

- `references/version-rules.md` — 版本公式、计数来源、单调性约束、条目格式与徽章位置。
- `references/writing-style.md` — 通俗化写法、六类定义、正反示例。
- `scripts/next_version.py` — 计算并校验版本号，输出可被程序读取的字段。
- `scripts/sync_readme_badge.py` — 同步 README 版本徽章。
