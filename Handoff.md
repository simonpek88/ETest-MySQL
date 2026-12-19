# 交接说明：本地知识库多来源改造

> 2026-12-14 完成并推送（commit `d0ab327`）。本文是本次改造的交接记录；长期项目认知见 `.serena/memories/`。

## 一、修改目的

把本地知识库检索服务从"北京站 SOP 单库"升级为**多站室 + 多文献体系的知识库**，服务于考试之外的**培训场景**。

起因：知识库 Q&A Demo 与练习解析共用同一个本地检索服务，原先只能检索北京站 11 份 SOP。现推广到"3 站 1 室"（北京站、天津站、武清站、总控室），并纳入调控中心体系、国家标准、公司体系文件。核心判断：知识库不只服务考试，更要服务培训，因此检索要能按来源区分和排序，而非只按站室硬隔离。

## 二、重要上下文

### 1. 架构分工

```
文献(QuesRefer/各来源目录/)
   → 本地知识库服务 本地解析/切片/索引(全程离线,数据不出本机)
   → /v1/search 返回相关条款
   → ETest 的 project_rag.local_rag_answer() 组 prompt
   → DashScope qwen-max 生成带引用答案
   → 界面展示(仅生成环节出网)
```

本地服务只做检索，不调在线模型；送条款给 qwen-max 的是 ETest 侧。`Documents/Local_RAG_Deployment.md` 是目标规范（Qdrant/Docling/SQLite/版本管理等未实现），顶部已加"当前实现状态"对照表，实际以本文为准。

### 2. 来源代码表（全部大写）

| 代码 | 含义 | 类型 |
|---|---|---|
| BJ | 北京站 | 考试站室 |
| TJ | 天津站 | 考试站室 |
| WQ | 武清站 | 考试站室 |
| ZKS | 总控室 | 考试站室 |
| DKZX | 调控中心 | 管理机构（不考试，有自己的规章体系） |
| GJBZ | 国家标准 | 全局通用（原 GJTX 已改） |
| GSTX | 公司体系 | 全局通用 |

TG（塘沽站）、BF（北方站）留在 `extra_sources` 备用，暂不建目录。

### 3. 目录映射（平级，用户自行建立）

```
QuesRefer/北京站SOP      → BJ
QuesRefer/天津站SOP      → TJ
QuesRefer/武清站SOP      → WQ
QuesRefer/总控室SOP      → ZKS
QuesRefer/调控中心体系   → DKZX
QuesRefer/国家标准       → GJBZ
QuesRefer/公司体系       → GSTX
```

`RegWord/` 是规章上传的备份源文件目录，**故意不列入**索引。`DKZX` 与 `GSTX` 必须分开：两者各有自己的规章规范。

### 4. 过滤与排序规则

- **练习解析不过滤来源**：存在公共题库，不能按站室过滤。
- **解析引用顺序**：本站 > 调控中心体系 > 公司体系 > 国家标准。这是**展示/引用优先级**，不是法律效力排序（培训解析不是合规审查）。公共题库无"本站"概念，跳过本站走 `DKZX > GSTX > GJBZ`。
- **Demo 模式**：`source` 不传则检索全部来源。
- 实现：`source` + `mode` 参数。`mode=rank` 在 RRF 融合后按来源加权（不是硬过滤），权重 `1/(1+pos*0.5)`；`mode=filter` 才是硬过滤。

### 5. 索引规则（最终版）

- **唯一对应表** `source_catalog`（`config/settings.yaml`）：每行 `dir/code/name/type/rank`。新增/移除目录只改这里。`config.py::_derive_views()` 自动派生 `docs_dirs`/`sources`/`source_rank` 三视图，不再手工维护三处。
- chunk id 按来源独立编号：`BJ-0001`、`TJ-0001` 各自从 1 开始。
- **版本号与 supersede 已取消**：文件名不再含版本号，内容变更就地更新 sha256；更新流程改为清除该来源索引后重建。
- 去重键 `(source, 正文前200字)`，来源内去重、跨来源保留（避免公司体系引用国标条款时被误删），在 `search.py` 检索阶段做。
- docx 内嵌图片 CRC 损坏时容错解析（只读正文）。版本识别函数已删除。

### 6. 重排（暂不启用）

CUDA 下 CrossEncoder 重排 20 条实测 8.8~9.0 秒，不重排检索 0.1 秒；效果无标注集验证，`use_reranker:false`。

### 7. 项目边界与可移植性

- 改动在独立部署的本地知识库服务内，不在 ETest 项目内；服务目录固定，但 `docs_root` 指向的 `QuesRefer/` 路径随机器不同，换机器时只需改 `settings.yaml` 的 `docs_root` 和 `device`（台式机 NVIDIA 设 `cuda`，演示笔记本 Intel Arc 拟设 `xpu`，见待办）。
- ETest 项目所有资源路径由 `app/paths.py` 从项目根派生，Git 跟踪文件已清除所有绝对路径。
- 索引文件（chunks.json/vectors.npy/manifest.yaml）机器无关，可在台式机（GPU）建好拷到笔记本用，前提是模型一致（若笔记本改走 XPU，需实测向量一致性，见待办）。

### 8. 演示笔记本加速方案：torch.xpu（决策已定，待落地）

- **目的**：演示笔记本是 Intel Arc 独显，无 CUDA；现有逻辑 `cuda unavailable → cpu` 会退化成纯 CPU，编码/检索慢。
- **决策**：采用 PyTorch 原生 XPU 后端（`device: "xpu"`），不用 OpenVINO。理由：PyTorch 2.5+ 原生支持 Intel GPU，`sentence-transformers` 的 `device` 直接传 `"xpu"`，模型权重与 CUDA 完全共用，改动量最小；OpenVINO 需导出 IR 格式，属另一套权重。
- **落地位置**：独立服务 `d:\Local_RAG\config\settings.yaml`（`models.device`）与 `app/models.py` 的 device 选择逻辑；台式机保持 `cuda` 不变，按机器切换配置。`dtype: float16` 在 Arc 上可用，无需改。
- **待验证**：① 笔记本上 `torch.xpu.is_available()` 为 True；② `float16` 编码正常；③ XPU 生成向量与台式机 CUDA 的余弦一致性（关系第 7 节"索引可跨机拷贝"前提）。
- **落地计划**：台式机索引编码完成后同步到笔记本，再在笔记本实施并验证；届时将本节从未落地改为已落地。

### 9. RAG 配置独立化（决策已定，分两次落地）

**问题**：RAG 设置现在是考试练习参数体系的一部分——开关存在 `setup_*` 表的 `RAG检索背景材料` 行（param 为 int），界面塞在「参数设置」页。RAG 是独立服务、独立功能，与考试练习参数不是一套，且白名单/权重等字符串配置 int 字段存不下。

**设计决策**（2026-12-14 讨论定案）：

- **独立表** `rag_config`：`(StationCN, paramName, paramValue VARCHAR, paramType)`，按站室 + 参数名唯一。取代 `setup_*` 里的 `RAG检索背景材料`；白名单/顺序存字符串。
- **独立菜单**：「管理」下新增子菜单，显示名 **「知识库检索设置」**（避免 RAG 技术黑话），与「参数设置」平级。代码/表名内部仍用 rag 命名（`page_rag_settings` / `rag_config`）。
- **权重 = 顺序**：不设数值滑块，用来源排序表达优先级（第 1 位权重最高）。管理员拖拽排序，存成有序代码串（如 `BJ,DKZX,GSTX,GJBZ`）；服务端沿用 `1/(1+pos*0.5)`，只是顺序改为请求可覆盖。
- **Demo 与练习解析共用**同一份 `rag_config`（按当前站室），不在 Demo 里另搞临时覆盖。
- **开关参数**：`启用RAG`（switch）、`检索来源`（whitelist）、`来源顺序`（order）三类参数。

**加新分类的适应性**（关键）：

- 服务新增 `/v1/sources` 接口返回 `source_catalog`（code/name/type/rank），管理页动态拉取生成勾选框和排序行——加分类只改 `source_catalog` yaml + 重建索引，页面自动出现，**ETest 代码不改**。
- 请求 `/v1/search` 增加 `sources`（白名单）+ `order`（顺序）参数，服务端 `search.py:82-99` 改为优先用请求传入的顺序算权重，没传则用 `source_catalog` 默认值兜底。
- `rag_config` 里若含已删除来源，页面按 `/v1/sources` 清单过滤；新来源未配顺序时按默认 rank 排末尾。

**两次落地拆分**：

1. 第一次（文案改名，低风险）：`etest.py` 里 5 处面向用户的 RAG 文案改为"知识库检索"，1 处"本次引用的 SOP 条款"改为"知识库条款"；`Qwen RAG 问答` 模式名保留不动。
2. 第二次（独立配置体系）：建 `rag_config` 表 + 迁移旧开关值 + 删 `setup_*` 旧行；服务加 `/v1/sources` 与 `/v1/search` 的 `sources`/`order` 参数；ETest 加菜单 + `page_rag_settings` 页面 + ROUTES + 调用链改造；删除 `settings.py:720` 旧 RAG 开关分支。

## 三、完成进程

### 已落地

- [x] 本地服务：`source_catalog` 主表 + 三视图派生；多目录扫描；按来源编号；来源内去重；`source`/`mode` 参数；服务标题改「本地知识库 RAG 检索服务」；取消版本号与 supersede；CRC 容错。
- [x] 索引 CLI `build_index.py`（带分批进度输出）：`--status` 查看分布、`--rebuild <目录|缩写>` 清除该来源重建并合并、`--reset` 全清、无参数全量重建。
- [x] ETest 侧：`local_rag_answer()` 本地检索 + qwen-max 生成；命名与 prompt 全部通用化（无 SOP/北京站字样）；Demo 增第三模式「本地知识库问答」；练习解析传当前站室 `source` + `mode=rank`，公共题库传空走默认。
- [x] 绝对路径清理：8 个 Git 跟踪文件（`.serena/memories/*.md`、`Handout.md`、`dlib/complie.txt`）已去路径；`git grep` 复查为空。
- [x] `Documents/Local_RAG_Deployment.md` 顶部加实现状态对照表 + API 实际请求格式。
- [x] 提交推送：`d0ab327`。

### 当前状态与待办

- [ ] `data/` 已按用户要求清空（含备份），从干净状态开始；文档补齐后手工执行 `python build_index.py` 或按目录分批重建。
- [ ] 重建后启动服务（项目根执行）：`python -m uvicorn local_rag.app.main:app --host 127.0.0.1 --port 8765`。
- [ ] `天津站操作规程.docx` 内嵌图片 CRC 损坏，已容错解析；建议重新保存该文件彻底修复。
- [ ] 演示预案：全量索引从台式机拷贝；若领导要求现场演示生成，用小目录跑 `--rebuild`。加速方案见第 8 节 —— 笔记本改走 `torch.xpu`（Intel Arc 独显），不再默认 `device: cpu`，待笔记本落地验证。
- [ ] 第一次文案改名（第 9 节）：`etest.py` 5 处 RAG 文案 + 1 处 SOP→知识库条款；不动数据。
- [ ] 第二次 RAG 配置独立化（第 9 节）：建 `rag_config` 表 + 迁移、服务加 `/v1/sources` 与 `sources`/`order` 参数、ETest 加「知识库检索设置」菜单与页面、删旧开关分支。

## 四、等保合规与 AI 创新项目改造（2026-12-19 起）

### 1. 定级结论与范围

- 系统归属「综合业务办公系统」，按**等保二级**定级；二级不强制双因素、审计报表、异地备份，本项目现有的人脸+口令、本地加密备份已够用。
- 二级必改项（口令复杂度/更换、登录失败锁定、默认账户、越权校验、审计防篡改、空闲超时、HTTPS）排到**落地实施阶段**，与 VPN 接入一起做；现阶段参加 AI 创新项目，不阻塞。
- 人脸识别的单独同意与个人信息保护影响评估（PIA）出自《人脸识别技术应用安全管理办法》，与等保级别无关，本阶段一并准备。

### 2. 本阶段三块工作（按 A→B→C 推进）

**A. AI 在线/本地一键切换总开关（演示价值最高，先做）**

- 方法：开关存 `setup_{站室}` 表「A.I.运行模式」行（paramType=others，0=在线/1=本地），**按站室独立**；管理员在「参数设置 → 其他设置」页切换，写 `keyactionlog`。最初放在 `rag_config`/知识库检索设置页，后按用户要求迁到 setup 表/参数设置页。
- 生效范围：练习解析（强制走本地分支）、知识库 Q&A（隐藏在线模式）。出题按钮在本地模式下置灰并提示，规章解析不受影响。
- 本地服务探活失败时**严格禁用、不回落在线**，保证"数据主权可控"不是空话。
- 进度：**已完成**。`app/services/ai_mode.py`（读写 setup 表、按站室、ensure 补行、切换写 keyactionlog）；`settings.py` 参数设置页加分段控件；`etest.py` 练习解析本地模式强制只用本地模型、服务未启动则禁用且不回退；`demo.py` 知识库问答本地模式隐藏在线 Qwen；`questions.py` AI 出题本地模式停用；`ai_judge.py`/`project_rag.py` 底层兜底拦截在线调用。验证：AST 通过、模块导入正常。

**B. 登录人脸核验防替考**

- 现状漏洞：登录页人脸是可选的（`login.py:293-306` 可切密码），考生可用密码绕过。
- 方法：不新增考试中多次抓拍；在 `etest.py:1420` 的 `page_exam()` 入口插入一次**强制 1:1 人脸核验**，复用 `face_login_webrtc(..., only_user_name=当前考生)`，失败不得进入考试。体验上等同"开考前刷一次脸"。
- 进度：**已完成**。`state.py` 新增 `exam_face_verified`（按场次+考生缓存）；`login.py` 新增 `render_exam_face_gate()`（1:1 比对 `face_login_webrtc`，仅正式考试、按场次缓存、抓拍即删）；`etest.py:page_exam()` 在答题前插入门禁，练习不做。验证：AST 通过、lint 无错。
- 已知取舍：核验期间倒计时可能已开始（计时起点在题库生成时），核验通常几秒内完成；如需严格"核验通过才开始计时"留待后续。

**C. 合规文档**

- 产出：人脸单独同意告知书、PIA 报告模板，放 `Documents/`；单位全称/负责人/保存期限先用占位符，落地时填实。
- UI：录入人脸前展示告知并勾选同意，同意记录写 `keyactionlog`。
- 进度：**已完成**。新增 `Documents/人脸信息单独同意告知书.md`、`Documents/人脸信息个人信息保护影响评估报告.md`（占位符待落地填实）；`state.py` 加 `face_consent`；`login.py:get_users_portrait()` 录入前展示告知 + 勾选同意 + 写审计，未同意不得录入。
- 补充兜底：`project_rag.local_rag_answer()` 在本地模式直接返回停用提示，防止在线 Qwen 问答被绕过。
- 验证：9 个改动文件 AST 通过、lint 无错。三块工作本阶段全部完成；下一阶段按第 3 节做等保二级代码加固与 VPN 部署。

**D. 本地模式禁止解析自动入库**

- 决策：本地模型解析质量不稳，本地模式下生成的解析仅供展示，不自动写回题库（在线模式行为不变）。
- 实现：`etest.py` 的 `flagAIUpdate` 叠加 `and not is_local_mode()`（一处判断），解析区加灰字提示。改动 1 行 + 提示，无新文件、无数据迁移。
- 进度：**已完成**。

**E. 全删「测试模式」（代码统一）**

- 决策：删除测试模式开关及所有相关分支，不保留批量删题按钮。理由：测试模式仅剩调试打印与一个危险删题入口，生产无价值；调试开关与运维操作解耦。
- 实现：`settings.py` 删 updateSwitchOption 同步与开关 UI；`login.py`/`etest.py` 删 `K.debug` 初始化；`questions.py` 删 9 处调试分支与"错题集重置"死菜单；`etest.py` 删危险删题按钮与 `delQuestion` 函数；`state.py` 删 `K.debug` 声明。
- 进度：**已完成**。全项目 grep `K.debug|测试模式|delQuestion` 为 0，lint 无错。
- 说明：各站室 `setup_*` 表里的「测试模式」参数行可留存（无代码读取，不影响），未做数据清理。

**F. 本地模式禁止个人画像与审核解析**

- 决策：本地模型结果不够丰富准确，本地模式下禁止生成个人能力画像、禁止审核页的 A.I. 重新解析；在线模式不变。
- 实现：`study.py` 个人画像页本地模式禁用模型选择与生成按钮、已保存画像仍可查看；`regFunc.generate_reg_analysis` / `profFunc.generate_prof_analysis` 函数开头加本地模式拦截（直连在线客户端，不走底层兜底）。`auto_audit` 与职业鉴定预审走本地知识库+规则判定，不涉及在线 A.I.，未改。
- 进度：**已完成**。AST 通过、lint 无错。

### 3. 落地实施阶段待办（本阶段不做）

- 等保二级代码加固：口令策略与失败锁定、默认账户处理、管理页越权校验、审计覆盖与防篡改、会话空闲超时、HTTPS。
- 部署：优先走企业 VPN 接入内网；内网穿透不采用（等保测评高频扣分项、违规外联风险）。
- 上云若采用：注意云平台等级不得低于业务系统，租户侧应用/数据/审计责任不因上云免除。
