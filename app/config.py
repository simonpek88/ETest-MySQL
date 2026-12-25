# -*- coding: utf-8 -*-
"""应用级常量。

这里只放与界面显示、登录令牌相关的固定配置，不含业务逻辑：
- 资源路径见 app/paths.py
- 会话状态键见 app/state.py

注意：修改 LOGIN_TOKEN_KEY 会使已登录浏览器的令牌失效（用户需重新登录）。
"""

APPNAME_CN = "安全生产业务学习考试系统"
APPNAME_EN = "E-Test"
APP_VERSION = "1.16"

# 关于页评分文案，按星级（1-5）索引，顺序不可调整
EMOJI = [
    ["🥺", "very sad!"],
    ["😣", "bad!"],
    ["😋", "not bad!"],
    ["😊", "happy!"],
    ["🥳", "fab, thank u so much!"],
]

# 浏览器登录令牌（localStorage），TTL 单位为秒
LOGIN_TOKEN_KEY = "etest_login_token"
LOGIN_TOKEN_TTL = 8 * 60 * 60

# 会话空闲超时（秒）：连续无操作超过该时长自动登出，等保二级身份鉴别要求
SESSION_IDLE_TIMEOUT = 180 * 60
