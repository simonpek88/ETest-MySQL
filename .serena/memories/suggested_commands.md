# 常用命令

Windows PowerShell / cmd，工作目录 = 项目根；中文路径建议加 `-X utf8`。

- 运行应用：`python -X utf8 -m streamlit run etest.py --server.port 8501`（默认端口见 `.streamlit/config.toml`，测试实例常用 8502）。
- 安装依赖：`pip install -r requirements.txt`。
- 初始化备份密码：`python -X utf8 db_tool.py init`（密码用主密钥加密后写入 `aikeys.bskey`）。
- 备份：`python -X utf8 db_tool.py backup`（mysqldump → gzip → AES，输出 `DB/MySQL_Backup/ETest-MySQL_Backup_<时间戳>.sql.enc` 与同名 `.sha256`，完成会打印 KB 大小；两个文件都纳入 Git 追踪，随代码提交）。
- 恢复：`python -X utf8 db_tool.py restore <时间戳>`（会提示手工输入备份密码；旧版未压缩备份也可直接恢复）。
- 生成 README 徽章：`python -X utf8 gen_badges.py`。
- 更新 CHANGELOG：先完整读 `.codebuddy/skills/changelog-updater/SKILL.md`，再 `python .codebuddy/skills/changelog-updater/scripts/next_version.py` 取 `suggested_version`（禁止手工编版本号）；写完后用 `python .codebuddy/skills/changelog-updater/scripts/next_version.py --check-entry` 校验首条格式，再 `python .codebuddy/skills/changelog-updater/scripts/sync_readme_badge.py <版本>` 同步 README 徽章。
- 本地知识库服务（2026-12-16 起程序在项目内）：双击 `D:\Local_RAG\start_local_rag.bat`（经 junction `D:\Local_RAG\project` 切到项目根，再 `python -m uvicorn local_rag.app.main:app --host 127.0.0.1 --port 8765`）。**冷启动加载模型约 30 秒**，期间 `/health` 连不上正常。也可在项目根直接跑这条 uvicorn 命令。`GET http://127.0.0.1:8765/health` 看 index_exists/chunks/dimension。
- 建索引用 CLI（项目根执行）：`python -m local_rag.tools.build_index --status` 看分布、`--rebuild 北京站SOP`（或 `BJ`）清除该来源重建并合并、`--reset` 全清、无参全量；带分批进度输出。HTTP `POST /v1/reindex` 会全量重建且自动 reload，但 CLI 重建后须重启服务才生效。
- 切片审计：`python -m local_rag.tools.audit_chunks --source BJ --tag <标签>`，报告写本机 `D:\Local_RAG\reports\`（不进 Git）。
- 评测（在 `Test/rag_evals/` 下）：`python judge.py` 或 `python eval_questions.py <tag> <jsonl>`；抽样 `python make_bj_sample.py`（需 MySQL）。结果写脚本目录 `results/`。
- `POST /v1/search` body `{"question":...,"chapter":"","top_k":8,"source":"北京站","mode":"rank"}`；`source` 站室名/来源代码，`mode`=`rank` 加权 / `filter` 过滤 / 空全开放。详见 `mem:local_rag`。
- 最低语法校验：`python -X utf8 -m py_compile etest.py`；导入冒烟：`python -X utf8 -c "import etest"`。

注意：
- 本地 RAG 服务相关 Python 依赖（sentence-transformers/transformers/torch/jieba/fastapi 等）装在共用 `K:\Python311`，**不在项目 requirements.txt**（2026-12-16 确认 `d:\Local_RAG\requirements.txt` 已删、不建 venv）；台式机 3.11、笔记本 3.13 均兼容。模型留本机 `D:\Local_RAG\models\`，已下载不要重复下载。
- 测试一律不用 Playwright：本地 RAG 逻辑用 Python 脚本（建临时题→验 doubtFlag/文案/审核闭环→删题），前端按 Streamlit skill 的 agent API 或 AppTest（见 `mem:conventions`）。
- 正常 CLI 备份不应出现 Streamlit `missing ScriptRunContext` / `Session state does not function` 警告；出现说明有代码经 `app.db.session()` 访问了 `st.session_state`，CLI 路径应直接 `mysql_pool.get_connection()`。
- 旧脚本 `DBBackup.ps1`、`restoredb.bat` 已不存在，勿再引用。
- 旧文档提到 `.git/check.py` / `check_sql.py` / `verify_move.py` / `calltest.py`，当前仓库中不存在，不能依赖。
- MySQL：库 `etest-mysql`，端口 3001；`.mysql.cnf` / `mysql_pool.py` / `.key.salt` 含本机敏感信息，不入 git。
- `mysqldump`、`mysql` 需在 PATH 中。详见 `mem:project-overview`。
