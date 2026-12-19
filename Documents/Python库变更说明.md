# 本机 Python 库变更说明（2026-12-19）

本文记录 2026-12-19 在本机 Python 环境中删除和更新的库，供其他电脑排查依赖问题时参考。

## 删除的库

| 库名 | 删除前版本 | 删除原因 |
|---|---:|---|
| `snowflake-connector-python` | 4.1.0 | 项目代码未使用；与 `pyOpenSSL==26.5.1` 的版本约束冲突（它要求 `pyOpenSSL<26`） |
| `snowflake-snowpark-python` | 1.42.0 | 项目代码未使用；它依赖 `snowflake-connector-python<5`，单独删除 connector 会留下破损依赖，因此一并卸载 |

说明：删除后已清理残留的 `.dist-info` 目录，`pip check` 显示 `No broken requirements found.`。

## 主要更新的库

| 库名 | 原版本 | 更新后版本 | 是否在 requirements.txt 中登记 |
|---|---:|---:|---|
| `cryptography` | 45.0.4 | 51.0.1 | 是 |
| `cffi` | 1.17.1 | 2.1.1 | 否，作为 `cryptography` 依赖安装 |
| `pyOpenSSL` | 25.1.0 | 26.5.1 | 否，本机其他包依赖 |
| `msal` | 1.33.0 | 1.40.0 | 否，本机其他包依赖 |

更新原因：GitHub Dependabot 报告 `cryptography==45.0.4` 存在高危漏洞；实际安装问题涉及 `cryptography` 与本机已有的 `pyOpenSSL`、`msal` 版本约束，因此四个包一起升级到兼容组合。

`pyOpenSSL` 未从项目代码中找到引用，但本机其他已安装包（`aiortc`、`selenium-wire` 等）依赖它，因此保留并升级，未卸载。

## 连带更新的库

这些是安装上述四个包时由 pip 自动升级的传递依赖：

| 库名 | 原版本 | 更新后版本 |
|---|---:|---:|
| `urllib3` | 2.5.0 | 2.8.1 |
| `charset-normalizer` | 3.4.2 | 3.5.3 |
| `idna` | 3.21 | 3.22 |
| `PyJWT` | 2.10.1 | 2.15.1 |
| `pycparser` | 2.22 | 3.12 |

`requests==2.34.2`、`certifi==2026.11.20`、`typing-extensions==4.16.0` 已是目标版本，未变化。

## 更新后的验证

- `cryptography.__version__ = 51.0.1`
- `cffi.__version__ = 2.1.1`
- `OpenSSL.__version__ = 26.5.1`
- `msal.__version__ (或包元数据) = 1.40.0`
- `pip check`：无破损依赖
- aikey 解密、Argon2 密码校验、备份子密钥生成均通过
- 新格式备份可解密成完整 SQL
- Streamlit 应用 agent API 启动正常

## 注意事项

- 项目 `requirements.txt` 只登记了 `cryptography==51.0.1`，因为 ETest 项目本身不直接依赖 `pyOpenSSL` 和 `msal`。
- `.fernet.key` 是本机密钥文件，必须备份；它用于 aikeys 解密和数据库备份恢复。
- 如果其他电脑不需要 Snowflake 相关工具，可以按同样方式卸载这两个 Snowflake 包；如果需要使用，请不要直接卸载，先确认依赖。
- 如果 Git push 失败，优先判断 VPN/代理节点异常，通常换节点即可，不要反复修改 git 配置。
