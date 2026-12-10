# 调控中心安全生产业务考试系统

- E-Test 考试系统

    ![E-Test ver](https://img.shields.io/badge/ver-0.49.4976-blue.svg)
    ![E-Test updated](https://img.shields.io/badge/updated-2026/12/10%2017:59-orange.svg)
    ![E-Test build](https://img.shields.io/badge/build-passing-green.svg)

## 简介

E-Test 考试系统是一个前端基于 Streamlit、后端基于 Python 数据处理的 Web 应用，旨在帮助用户进行专业技能自我评估与提升。它集考试、练习、查询、题库管理、A.I. 试题生成与答案解析于一体，为用户提供全面的学习与评估平台。

## Contents

- [简介](#简介)
- [安装](#install)
- [项目结构](#construction)
- [功能](#functions)
- [特色](#features)
- [Git 仓库](#git-repository)
- [许可证](#license)

## Install

1. 下载并安装[Python](https://www.python.org/)(3.11 <= 版本 <= 3.15)
2. 下载并安装[MySQL](https://dev.mysql.com/downloads/mysql/)(8.4.9)
3. 克隆仓库到本地或者解压提供的源代码包
4. 配置环境变量, 将Python和Streamlit的安装路径添加到环境变量中
5. 安装依赖
    - 手工安装
      - MySQL # 数据库
      - Streamlit # 前端框架
      - streamlit-antd-components/extras/keyup # 前端组件库
      - pycryptodome # 数据加密模块
      - folium/pydeck # 地图可视化
      - python-docx # Word文档操作
      - openpyxl/XlsxWriter # Excel文档操作
      - ...

      ![Python](https://img.shields.io/badge/Python-3.11.9-blue.svg)
      ![MySQL](https://img.shields.io/badge/MySQL-8.4.9-blue.svg)
      ![Streamlit](https://img.shields.io/badge/Streamlit-1.68.0-blue.svg)
      ![Pandas](https://img.shields.io/badge/Pandas-2.3.3-blue.svg)
      ![Plotly](https://img.shields.io/badge/Plotly-6.9.0-blue.svg)
      ![Openai](https://img.shields.io/badge/Openai-1.109.1-blue.svg)
      ![Folium](https://img.shields.io/badge/Folium-0.20.0-blue.svg)
      ![Python-docx](https://img.shields.io/badge/Python_docx-1.2.0-blue.svg)
      ![Openpyxl](https://img.shields.io/badge/Openpyxl-3.1.5-blue.svg)
      ![XlsxWriter](https://img.shields.io/badge/XlsxWriter-3.3.5-blue.svg)
    - 或使用提供的requirements.txt文件自动安装
      - `pip install -r requirements.txt`
6. 运行程序
    - a. 打开命令行工具cmd或Cmder
    - b. 进入程序目录
    - c. 运行
      - `streamlit run etest.py --server.port 8501`
7. 访问地址
    - 本机运行, 请访问`http://localhost:8501` (端口可使用--server.port参数自行修改)
    - 服务器运行，请访问`http://域名:8501` (具体域名请询问管理员)

## Construction

- .streamlit # Streamlit 配置文件（默认端口 8501，[修改前请查阅文档](https://docs.streamlit.io/develop/api-reference/configuration/config.toml)）
- etest.py # 入口文件及主程序（All in one）
- commFunc.py # 公共函数（AES 加密、A.I. 调用、组卷、能力画像）
- commModules.py # 公共模块（版本信息、表维护）
- face_login.py # 人脸登录/注册
- regFunc.py / regUI.py # 规章学习（后端 / 界面）
- gd_weather.py / hf_weather.py # 天气（高德 / 和风）
- word2picture.py # A.I. 文生图
- gen_badges.py # 徽章生成
- mysql_pool.py # 数据库连接池（本地配置，不入库）
- MyComponentsScript/ # 自定义前端组件脚本
- CSS/ # 样式文件
- JS/ # 脚本文件
- Images/ # 图片资源
- DB/ # 数据库备份目录
- README.md # 项目说明文件（本文件）
- requirements.txt # 依赖清单（自动安装）
- CSC-Project-CustomDict.txt # CSpell 自定义字典
- 其他各种导出导入文件目录

## Functions

### 用户与安全

- 账号登录与人脸登录，密码采用 AES-256 加密，支持修改 / 重置密码。
- 敏感操作二次身份验证，关键操作写入日志，便于审计。

### 考试

- 支持单选、多选、判断、填空等多种题型，具备倒计时、交卷与自动评分。
- 填空题支持人工判分，考试结果与答案解析可查询、可导出。

### 练习与智能练习

- 提供普通练习、专项练习、一键练习与推荐题单。
- 基于个人能力画像自动配置章节范围、题型题量与题源比例，生成个性化练习卷。
- 培训看板展示学习记录、错题收敛与学习覆盖情况。

### 题库与题目管理

- 题目增删改查，支持 A.I. 自动生成试题与答案解析。
- 支持 Excel / Word 批量导入导出题目与考试结果。

### 学习记录与错题

- 学习记录、错题集、关注题集管理，支持错题分析与学习时间线。

### 规章学习

- 独立的规章制度学习模块，与站室题库 / 考试体系隔离（不考试、不留痕、不评分）。
- 支持 Word 上传，自动抽取知识点并生成练习题。

### 排行与可视化

- 个人及站室排行榜、学习热力图与时间线。

### 证书与成就

- 生成考试证书与成就奖牌。

### 系统管理

- 用户、站室、考试信息管理，数据导入导出与过期表清理。
- A.I. 模型切换与系统参数设置。

## Features

- 使用A.I.技术根据提供的参考资料自动生成试题，减少出题者的工作量。
- 使用A.I.技术解析答案，详细描述答案推理过程及引用相关法律和条例，帮助用户更好地理解和掌握知识点。
- 个人及站室排行榜及热力图，方便用户了解自己的成绩和排名情况。
- 系统可扩展性：系统可以方便地扩展功能并实时体现，满足用户的需求。
- 双重保护机制：用户密码和数据库关键数据采用AES 256bits加密技术，保护用户的数据安全，并对敏感操作进行二次身份验证。
- 系统日志：系统记录用户的敏感操作，方便管理员进行管理和审计。
- 系统兼容性：系统可以兼容多种浏览器，方便用户使用。
- 系统易用性：系统界面友好，操作简单。

## Git Repository

[E-Test 考试系统](https://github.com/simonpek88/ETest-MySQL.git)

## License

![MIT License](https://img.shields.io/badge/license-MIT-blue.svg)

MIT © 2024-2027 Simon Lau TradeMark :rainbow[Enjoy for AP] ™
