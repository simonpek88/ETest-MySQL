# 常用命令

Windows PowerShell / cmd，工作目录 = 项目根；中文路径建议加 `-X utf8`。`D:/Local_RAG`、`D:/Local_LLM` 两台电脑目录一致。

- 运行应用：`python -X utf8 -m streamlit run etest.py --server.port 8501`（测试实例常用 8502）。
- 安装依赖：`pip install -r requirements.txt`（含 `cryptography==51.0.1`、`argon2-cffi==25.1.0`）。
- 本地模型：双击本机 `D:/Local_LLM/start_local_llm.bat`（llama-server 8766，脚本不入库）。改 Python 提示词后只需重启 Streamlit，不必重启 llama-server。原始返回在 `D:/Local_LLM/last_raw.txt`。详见 `mem:local_llm`。
- 备份：`python -X utf8 db_tool.py backup`（mysqldump → gzip → Fernet，文件头 `ETESTBK01`，输出 `DB/MySQL_Backup/ETest-MySQL_Backup_<时间戳>.sql.enc` 与同名 `.sha256`，完成打印 KB 大小；两个文件都纳入 Git）。无需密码，需本机 `.fernet.key`。
- 恢复：`python -X utf8 db_tool.py restore <时间戳>`（不再提示输入密码）。旧 AES / 密码派生 Fernet 备份需用 Git 回退旧版 `db_tool.py`。
- 不再有 `python db_tool.py init`；`aikeys.bskey` 已删除。一次性迁移脚本 `migrate_crypto.py` 已完成并删除。
- 生成 README 徽章：`python -X utf8 gen_badges.py`。
- 更新 CHANGELOG：先完整读 `.codebuddy/skills/changelog-updater/SKILL.md`，再 `python .codebuddy/skills/changelog-updater/scripts/next_version.py` 取 `suggested_version`（禁止手工编版本号）；写完后用 `python .codebuddy/skills/changelog-updater/scripts/next_version.py --check-entry` 校验首条格式，再 `python .codebuddy/skills/changelog-updater/scripts/sync_readme_badge.py <版本>` 同步 README 徽章。`updatePyFileinfo()` 只扫根目录 `.py`，`app/services/` 改动若阻塞需手工补 `verinfo`（用户已永久授权）。
- 本地知识库服务（2026-12-16 起程序在项目内）：双击 `D:/Local_RAG/start_local_rag.bat`（经 junction `D:/Local_RAG/project` 切到项目根，再 `python -m uvicorn local_rag.app.main:app --host 127.0.0.1 --port 8765`）。**冷启动加载模型约 30 秒**，期间 `/health` 连不上正常。也可在项目根直接跑这条 uvicorn 命令。`GET http://127.0.0.1:8765/health` 看 index_exists/chunks/dimension。
- 两台机器分别初始化 Git LFS（`git lfs install`）。日常先在题目审核或知识缺口管理页保存内容，再由用户从项目根 `git pull` 后执行 `python -m local_rag.tools.build_index --rebuild BJ`（局部）或 `python -m local_rag.tools.build_index --rebuild all`（全量）。命令会先从数据库覆盖导出相应站室的两份补充 Markdown，再重建并发布到 `local_rag/data/`。单独导出仍可用 `--docs BJ`，完整参数见 `--help`。发布的五个索引文件放在同一提交里推送。
- `python -m local_rag.tools.build_index --reload`：拉取完成或发布完成后执行，核对项目目录及 `index_id`。`GET /v1/index_count` 查看服务实际使用的内存索引。服务端代码更新后先重启服务以加载新代码。详见 `mem:local_rag`。
- 切片审计：`python -m local_rag.tools.audit_chunks --source BJ --tag <标签>`，报告写本机 `D:/Local_RAG/reports/`（不进 Git）。
- RAG 评测（项目根执行）：`python local_rag/tools/rag_eval.py --test 北京站 50 --top-k 8`（新批次随机抽 50 并覆盖 `data/test_<站室>_50.jsonl`；同批复测加 `--questions-file Test/rag_evals/data/test_<站室>_50.jsonl`）；固定回归集 `test_北京站_固定50.jsonl` 仅用于版本对比、不可覆盖。规则见 `.codebuddy/skills/rag-eval-workflow/SKILL.md`。
- `POST /v1/search` body `{"question":...,"chapter":"","top_k":8,"source":"北京站","mode":"rank"}`；`source` 站室名/来源代码，`mode=rank` 加权 / `filter` 过滤 / 空全开放。详见 `mem:local_rag`。
- 最低语法校验：`python -X utf8 -m py_compile etest.py`；导入冒烟：`python -X utf8 -c "import etest"`。

注意：
- 本地 RAG 服务相关 Python 依赖（sentence-transformers/transformers/torch/jieba/fastapi 等）装在共用 `K:/Python311`，**不在项目 requirements.txt**（2026-12-16 确认 `D:/Local_RAG/requirements.txt` 已删、不建 venv）；台式机 3.11、笔记本 3.13 均兼容。模型留本机 `D:/Local_RAG/models/`，已下载不要重复下载。
- 测试一律不用 Playwright：本地 RAG 逻辑用 Python 脚本（建临时题→验 doubtFlag/文案/审核闭环→删题），前端按 Streamlit skill 的 agent API 或 AppTest（见 `mem:conventions`）。
- 正常 CLI 备份不应出现 Streamlit `missing ScriptRunContext` / `Session state does not function` 警告；出现说明有代码经 `app.db.session()` 访问了 `st.session_state`，CLI 路径应直接 `mysql_pool.get_connection()`。
- 旧脚本 `DBBackup.ps1`、`restoredb.bat` 已不存在，勿再引用。
- 旧文档提到 `.git/check.py` / `check_sql.py` / `verify_move.py` / `calltest.py`，当前仓库中不存在，不能依赖。
- MySQL：库 `etest-mysql`，端口 3001；`.mysql.cnf` / `mysql_pool.py` / `.key.salt` / `.fernet.key` 含本机敏感信息，不入 git。
- `mysqldump`、`mysql` 需在 PATH 中。详见 `mem:project-overview`。
- Git push 失败优先判断 VPN/代理节点异常，提示用户换节点，不要反复改 git 配置。
