# Brave Search MCP 安装方法

在 CodeBuddy 中接入 Brave Search MCP 服务器的完整步骤，含国内网络环境下的踩坑记录。

## 1. 前置条件

| 依赖 | 要求 |
| ------ | ------ |
| Node.js | **≥ 24.5**（或 22.21+），必须支持 `NODE_USE_ENV_PROXY` |
| 代理软件 | 需要能翻墙的代理，并知道本地代理端口（本例 `10818`） |
| Brave API Key | 免费层即可 |

## 2. 获取 API Key

1. 访问 <https://brave.com/search/api/>
2. 选择 **Free** 计划（每月 $5 免费额度 ≈ 1000 次搜索）
3. 绑卡仅用于身份验证，**不充值就不会扣款**；免费额度用完自动停用
4. 在 <https://api.search.brave.com/app/keys> 生成 key

## 3. 配置 `.mcp.json`

在项目根目录的 `.mcp.json` 中添加 `brave` 条目：

```json
{
  "mcpServers": {
    "brave": {
      "type": "stdio",
      "command": "npx",
      "args": ["-y", "@brave/brave-search-mcp-server"],
      "env": {
        "BRAVE_API_KEY": "YOUR_BRAVE_API_KEY",
        "HTTP_PROXY": "http://127.0.0.1:10818",
        "HTTPS_PROXY": "http://127.0.0.1:10818",
        "NODE_USE_ENV_PROXY": "1"
      }
    }
  }
}
```

> 把 `YOUR_BRAVE_API_KEY` 换成真实 key；`10818` 换成你自己的代理端口。

## 4. 连接

在 CodeBuddy 的 MCP 面板中重连 `brave`（断开再连接），首次会自动 `npx` 下载官方包。

## 5. 踩坑记录（重要）

按出现顺序，这些坑都可能踩到：

1. **国内直连失败**：`api.search.brave.com` 在国内直连超时（`curl` 返回 `HTTP 000`），必须走代理。
2. **代理环境变量对 Node fetch 无效**：Node 的原生 `fetch` 默认**不读取** `HTTP_PROXY`/`HTTPS_PROXY` 环境变量（用 `axios`/Python `requests` 则没问题）。
3. **需要 `NODE_USE_ENV_PROXY=1`**：该开关从 Node **24.5.0 / 22.21.0** 才支持。旧版本（如 `v23.11.0`）即使设了也不生效，`fetch` 依然 `ERR fetch failed`。
4. **升级 Node 后要重连 MCP**：MCP 进程是启动时快照环境变量的，改完配置必须重连才生效。

### 验证命令

```powershell
# 通过代理带 key 调 API，返回 HTTP 200 即通
curl -x http://127.0.0.1:10818 "https://api.search.brave.com/res/v1/web/search?q=hello&count=1" `
  -H "X-Subscription-Token: YOUR_BRAVE_API_KEY" -H "Accept: application/json"

# 验证 Node fetch + 代理开关
$env:HTTPS_PROXY="http://127.0.0.1:10818"
$env:HTTP_PROXY="http://127.0.0.1:10818"
$env:NODE_USE_ENV_PROXY="1"
node -e "fetch('https://api.search.brave.com/res/v1/web/search?q=hello&count=1',{headers:{'X-Subscription-Token':'YOUR_BRAVE_API_KEY'}}).then(r=>console.log('STATUS',r.status)).catch(e=>console.log('ERR',e.message))"
```

## 6. 其他说明

- Brave 免费层每月 $5 ≈ 1000 次搜索，**超额自动停用、不会扣卡**。
- `.mcp.json` 含本机代理端口和 key，属机器相关配置，换电脑需改代理端口。
