# 加密标准（2026-12-19 起）

- **aikeys**：Fernet 对称加密；密钥只存本机项目根 `.fernet.key`，gitignore，不进库、不进 Git。`commFunc.getEncryptKeys()` 统一经 `decrypt_config()` 解密。旧 AES-CBC + `.key.salt` 已迁移完毕，aikeys 中不再有 `bskey`。
- **用户密码**：Argon2id 哈希（`app/services/crypto.py::PasswordHasher()` 默认 Type.ID），`users.userPassword` 只存哈希，不能解密；`verify_password()` 校验。旧 `getUserEDKeys()` 已删除。
- **数据库备份**：`db_tool.py` 的 `backup`/`restore` 用 `.fernet.key` 经 HKDF 派生的备份专用子密钥（`app/services/crypto.py::backup_fernet()`，salt/info 固定），文件头 `ETESTBK01` + Fernet token。不再有 `init` 子命令、备份密码或 `aikeys.bskey`；恢复时不再输密码。旧 AES / 密码派生 Fernet 备份需用 Git 回退旧版 `db_tool.py` 恢复。
- 依赖：`argon2-cffi==25.1.0`、`cryptography==51.0.1`（已修 GitHub 高危告警）；`pycryptodome` 仍留在 requirements，但业务配置/密码不再用 AES。
- `migrate_crypto.py` 是一次性迁移 CLI：`migrate`/`rollback`/`drop-rollback`。迁移已完成，临时回滚表已删除；不要再重跑 `migrate`，除非明确要恢复历史备份。
- `.fernet.key` 丢失会导致 aikeys 无法解密、备份无法恢复；必须像 `.key.salt` 一样备份到安全位置。
- 填空/简答判卷不用 AI：`etest.py::calcScore()` 用 `commFunc.answers_equal()` 按题库标准答案规范化匹配（NFKC、去空格、中英文分号统一、去首尾标点、小写），不再调用 qwen-max；设置项“使用大模型评判错误的填空题答案”和 `ENCYPassword()` 页面已删除。详见 `mem:conventions`。
