# E-Test 项目核心地图

调控中心安全生产业务考培系统（E-Test）。Streamlit 单页应用；MySQL `etest-mysql`（端口 3001）。

## 权威详细记忆
完整模块表、行数、路由、数据库约定与验证口径见 `mem:project-overview`。本文件只保留跨模块不变量和入口图。

## 入口与分层
- `etest.py`（1266 行）：登录门禁 → 侧边栏 `sac.menu` → `ROUTES` 映射页面；答题簇（`exam`/`renderExamArea`/`submit_dialog`/`calcScore` 等）与 4 个 `page_*` 落点仍在此文件。
- `app/config.py`：应用名/版本常量、评分 EMOJI、登录 token 键与 TTL。
- `app/paths.py`：所有资源路径单一来源；写目录前 `ensure_dir()`。
- `app/state.py`：`K` 类集中登记 `st.session_state` 键名。
- `app/db.py`：`session()` 返回 `(conn, cur)`；每会话一条连接跨 rerun 复用，游标每次新建；非 Streamlit 环境退化为新建连接。禁止模块级共享游标。
- `app/audit.py`：`updateKeyAction()` 写 `keyactionlog`。
- `app/ui/`：9 个页面模块；`app/services/`：`export.py`、`ai_judge.py`、`ability_profile.py`。
- 根目录：`commFunc.py`（加密/AI 出题/组卷/SQL helper）、`commModules.py`（版本与题库维护）、`regFunc.py`/`regUI.py`（规章学习）、`face_login.py`、`gd_weather.py`（在用）、`hf_weather.py`（未引用）、`project_rag.py`、`db_tool.py`、`gen_badges.py`、`mysql_pool.py`（本地配置，不入 git）。

## 不变量
- DB 访问统一 `app.db.session()`；值一律 `%s` 绑定；动态表名/列名先校验并反引号包裹。
- 主密钥来自 `.key.salt`；`.mysql.cnf`、`mysql_pool.py`、`.key.salt` 不提交。
- 版本号唯一入口 `app.ui.common.getAppVerInfo()`；不要直接调 `getVerInfo()` 做展示。
- 备份为 `mysqldump -> gzip -> AES-256-CBC`，输出 `DB/MySQL_Backup/*.sql.enc`，兼容旧版未压缩备份；`backup` 自动取密码，`restore` 提示手工输入密码。

## 其他记忆
- 技术栈与依赖：`mem:tech_stack`
- 代码约定：`mem:conventions`
- 常用命令：`mem:suggested_commands`
- 完成检查：`mem:task_completion`
