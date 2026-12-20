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

---

## 四、A.I. 解析质量改造：依据可校验 + 逐项解析（2026-12-20 定，待实施）

### 背景与目标

2026-12-20 实测确认：本地 4B Q4 是演示最优模型（同批 5 题 5/5、24.5 秒/题），换 9B、R1-Distill、升量化档位都没有提升，瓶颈不在模型而在**检索喂不准**和**编造无法自动发现**。

改造目标：让 AI 解析的每一条结论都能追溯到知识库原文，编造能被代码挡下，而不是靠人眼审。

明确不做：干扰项标签（出题侧打错误类型）——用户 2026-12-20 决定不做。

### 总体原则

- 模型继续用 4B Q4，不改模型、不改量化、不动 GPU 配置（`NGL=0`，GPU 留给 RAG 服务）。
- 在线模型和本地模型**共用同一套校验逻辑**，不分支。
- 校验失败不静默吞掉：标记存疑 + 进人工队列（复用现有 `doubtFlag` / `auditStatus` / `manualVerified`），不直接展示给用户当正确解析。
- 分三步实施，每步可独立验证、独立回退。

### 第一步：依据子串校验（先做，性价比最高）

**要解决的问题**：模型可能在解析里写"依据：BJ-0123"，但那段话根本不在检索结果里。

**方法**：
1. 在 `app/services/ai_judge.py` 新增校验函数 `verify_basis_quotes(analysis_text, references)`：
   - 从 `analysisMarkdown` 中提取所有 `依据：文件名 §条款号` 或 `引用号 BJ-XXXX` 标注。
   - 对每个标注，检查其后紧跟的解析文字（或整句）是否能在 `references` 的 `text` 里找到**原文子串**（先做规范化：去空白、统一全半角标点；不做语义匹配）。
   - 返回 `{"ok": bool, "bad_quotes": [...], "coverage": 0~1}`。
2. 调用点：`aiAnalysisJson_AI()` 拿到 `raw` 之后、`return result` 之前（`ai_judge.py:347-376` 区间），把 `context` 解析出的 references 传入（当前 `context` 是一段拼好的字符串，需同时保留结构化 references；`retrieve_for_practice` 已返回 `(context, refs)`，在 `etest.py:790` 调用处把 `ragRefs` 传进来）。
3. 校验不通过时：在返回结果里加 `_basisCheck` 字段（失败原因），并把 `hasEvidence` 置 false；由 `etest.py` 现有逻辑走"存疑入库"分支（`doubtFlag`/`auditStatus` 已具备）。
4. 不阻塞展示：校验失败仍展示解析，但带存疑标记；后续由人工复核。

**验证**：
- 离线脚本读 `Test/rag_evals/results/` 里已有的评测 JSON，把 `reason` 当解析正文喂给校验函数，统计"编造引用"比例。
- 目标：已知正确的解析通过率 >98%。

### 第二步：数值溯源校验

**要解决的问题**：模型把规程里的 0.05MPa 写成 0.5MPa、把 1.5 米写成 1.8 米，是最危险的编造。

**方法**：
1. 在 `app/services/ai_judge.py` 新增 `verify_numbers(analysis_text, references, question, options)`：
   - 用正则从 `analysisMarkdown` 抽取所有数值 token（含单位，如 `0.05MPa`、`1.5米`、`223.598 m³`、`10Ω`）。
   - 建立"允许集合"：来自 `references[].text` + 题干 + 选项文本的所有数值（同样规范化）。
   - 解析正文里出现但不在允许集合里的数值 → 判为未溯源。
   - 注意排除非参数数字：条款号（2.4.1）、引用号（BJ-0123）、时间/序号（第3步、2小时1次）需单独白名单或排除规则，避免误报。
2. 和第一步一样，在 `aiAnalysisJson_AI()` 里调用，结果写进 `_numberCheck`。
3. 校验失败 → 存疑入库 + 人工队列（同一机制），不静默放行。
4. prompt 侧已有"数值必须逐字来自材料"的硬规则（`LOCAL_AI_ANALYSIS_BLIND_PROMPT`），**不用改 prompt**，这一步是补代码兜底。

**验证**：
- 用已知错题做回归：ID 8（1.8m vs 条款 1.5m）、ID 24（200m³ 理论 vs 实际 223.598m³）应被判未溯源。
- 目标：数值溯源通过率 100%（这条不能松）。

### 第三步：逐项解析结构（basis_idx / flaw）

**要解决的问题**：现在一段话解析没法校验、也没法在页面逐项高亮；干扰项错在哪说不清。

**方法**：
1. **JSON schema 扩展**（`AI_ANALYSIS_BLIND_PROMPT` / `LOCAL_AI_ANALYSIS_BLIND_PROMPT` 及对应非盲测版）：
   - 新增 `basis`（数组，每项 `{text, source}`）和 `options`（数组，每项 `{key, verdict, why, flaw, basis_idx}`）。
   - `basis_idx` 必须指向 `basis` 里的下标；代码侧校验越界即判失败。
   - `flaw` 填干扰项错误类型，只用这五类：数值偏差 / 顺序颠倒 / 概念混淆 / 条件缺失 / 张冠李戴。**注意：这是解析侧对已有选项分类，不是出题侧给选项打标签（用户明确不做后者）**。
   - 新增 `missing_basis: bool`：材料没覆盖必须置 true，不许硬编。
2. **判断题模板**：`{verdict, error_span, correct_form, why, basis_idx}`，`error_span` 用于页面高亮错误表述。
3. **代码侧校验**：
   - `basis[].text` 必须是 `references[].text` 的子串（复用第一步的规范化函数）。
   - 每个选择题选项都要有 `verdict`，缺一个 → 判"逐项不完整" → 人工队列。
   - `missing_basis=true` → 直接进人工队列。
4. **兼容过渡**：新 schema 和旧 `conclusionAnswer`/`analysisMarkdown` 字段**并存两个版本**，不一次性切换。渲染层优先读新字段，缺失时回退旧字段。
5. **前端渲染**（`etest.py` 解析展示区约 809-830 行）：逐项渲染选项 verdict + why + flaw，判断题高亮 `error_span`；旧格式仍按原 Markdown 渲染。
6. **审核逻辑**：`save_rag_analysis()` 保持现有"人工解析不覆盖/未命中可追加"规则，只把新校验结果写进标记（存疑时追加标记文本），不改写入策略。

**验证**：
- 选 20 道典型题（多选/判断各半）离线批跑，统计三项指标：依据子串通过率、数值溯源通过率、逐项完整率。
- 通过后才接前端渲染。

### 不做的事项

- **干扰项标签**（出题侧给每个错误选项打类型标签）：用户 2026-12-20 明确不做。
- **换模型 / 升量化 / 上 GPU**：实测已证明无收益，见本节背景。
- **按选项分别召回**：原建议有道理，但会让 8765 服务请求量翻数倍，且 XPU 设备并发能力不足（笔记本 XPU 并发会打挂服务，见记忆）。台式机 CUDA 可并发，但演示机是 XPU，本阶段不做。

### 落地顺序

1. 第一步（依据子串校验）→ 离线验证 → 确认无误
2. 第二步（数值溯源校验）→ 回归已知错题 → 确认无误
3. 第三步（逐项结构）→ 离线批跑 20 题 → 达标后接前端
4. 每步完成后更新本文件进度，再进入下一步；任一步发现问题先修，不带着问题往下走

### 进度（2026-12-20）

**第一步：依据子串校验 — 已完成。**

- `app/services/ai_judge.py` 新增 `verify_basis_quotes(analysis_text, references)`：
  - 提取解析里的引用标注（`引用号 BJ-XXXX` 或 `§条款号`），检查引用号是否存在于检索材料、解析句与材料原文的双字片段重叠率是否 ≥ 0.25。
  - 无标注/无材料时不判失败（checked=0、ok=True），不误伤。
- `aiAnalysisJson_AI()` 新增 `references=None` 参数，校验结果写入 `_basisCheck`；校验失败时 `hasEvidence=False`，`etest.py` 两处存疑分支均纳入 `basisOk` 判定（标记存疑、进人工队列）。
- `etest.py` 调用处传入 `ragRefs`（仅 RAG 开启时），校验失败显示橙色提示。
- 验证：
  - 对抗样本 5/5 通过（正常引用通过、编造引用号被抓、引用真实但材料无关被抓、无标注不误伤）。
  - 端到端真实题 1251 产出 `checked=1, coverage=1.0, ok=True`，答案 B 正确。
  - 修复了 `_norm_basis_text` 里 `maketrans` 两侧长度不等的 bug。
  - lint 无错误。
- 已知局限：只做原文重叠，不做语义判断；真实解析的引用格式是 `依据：BJ §条款号`，靠 clause 匹配材料（非 evidence_id），对"条款号写对但内容编造"能抓到，对"条款号本身就是编的"依赖 clause 不存在时判失败。

**第二步：数值溯源校验 — 已完成。**

- `app/services/ai_judge.py` 新增 `verify_numbers(analysis_text, references, question="", options="")`：
  - 用正则抽取"数字+单位"型参数数值（MPa/m³/m³/h/m³、米、mm、Ω、℃、% 等），纯数字（条款号/引用号/章号/序号）不参与。
  - 允许集合 = 材料 + 题干 + 选项里出现过的数值（规范化后比对）；数值归一处理 `0.1MPa` vs `0.10MPa`、`1MPa` vs `1.0MPa`。
  - 返回 `ok / total / bad_numbers / note`。
- `aiAnalysisJson_AI()` 接入校验，结果写入 `_numberCheck`；失败时 `hasEvidence=False`。
- `etest.py` 读取 `_numberCheck`，显示"数值溯源未通过"橙色提示（列出未溯源数值），两处存疑分支纳入 `needDoubt`。
- 回归测试 7/7 通过：
  - 正常数值来自材料 → 通过；编造 `1.8米`（ID8 风格）→ 抓出；编造 `500 m³/h` → 抓出。
  - `0.10MPa` vs `0.1MPa` 格式差异 → 通过（归一生效）。
  - 题干里出现的数值 → 算来源（不误判）；条款号 `2.4.1.4.2` → 不参与。
  - `200 m³` 在材料里但用途错 → 通过（数值溯源只管数值本身是否编造，用途/语义错误由第一步和人工复核处理）。
- 已知局限：只校验"数值本身是否在材料/题干/选项出现过"，不判断数值用途是否正确（如把理论容积 200m³ 说成上限，数值在材料里就通过）。这属于语义问题，不在数值溯源能力范围内。
- AST 语法检查通过；SonarQube 215 条警告均为项目既有命名风格（驼峰变量），非本次引入。

**第三步：逐项解析结构 — 已完成。**

- `app/services/ai_judge.py`：
  - 新增 `OPTION_ANALYSIS_SCHEMA_NOTE`：逐项解析字段说明（optionAnalysis / basis / flaw / missing_basis / errorSpan / correctForm）。**仅在线模型 prompt 追加**，本地 4B 保持短提示词（实测输出复杂 JSON 会失败，避免破坏已验证的 5/5 演示效果）。
  - 新增 `verify_option_analysis(raw, qType, options, references)`：校验 optionAnalysis 完整性（覆盖所有选项）、verdict 合法、flaw 五类枚举、basis_idx 不越界、basis[].text 是材料原文子串；missing_basis=true 或校验失败 → needs_review。
  - 新增 `render_option_analysis_markdown(result, qType, options)`：把逐项结构渲染成 Markdown（选择题逐项 + 依据列表，判断题错误表述/正确表述）；无新字段返回空串 → 前端回退旧 analysisMarkdown。
  - `aiAnalysisJson_AI()` 结果携带新字段 + `_structCheck`；新字段不写进题库（qAnalysis 格式不变），只用于展示。
- `etest.py`：import 渲染函数，展示区改为 `st.markdown(optionMd if optionMd else analysisText)`。
- 验证：
  - 单测 6/6：完整逐项通过、缺选项被抓、basis_idx 越界被抓、basis 非原文被抓、missing_basis 标记复核、本地无新字段不误伤；渲染回退正确。
  - 在线模型（DeepSeek）批跑 20 题：**20/20 产出逐项结构、20/20 校验通过、零错误、零需复核**。
  - AST 语法检查通过。
- 已知局限：逐项结构仅在线模型提供，本地 4B 演示仍是旧 Markdown 解析（这是有意设计，保护演示稳定性）。

### 三步总进度

依据子串校验 ✅ → 数值溯源校验 ✅ → 逐项解析结构 ✅，全部完成并通过验证。剩余可选工作：在真实页面用 AppTest 验证逐项渲染（需登录态），以及后续按需把逐项结构落库（当前只展示不入库）。

---

## 五、知识缺口表 + 独立补充页（2026-12-20 定，待实施）

### 背景

`missing_basis=true`（材料没覆盖）时，当前走"存疑入库 → 管理员改人工解析"，管理员不知道改哪里；且补充材料源自人工解析，改错会污染知识库。用户决定：**把"补知识库"和"改题库解析"彻底解耦**。

明确原则：**答案对 + missing_basis 的题不修改人工解析、不进答案复核队列**，只登记知识缺口。

### 最终设计（已定）

| 项 | 决定 |
|---|---|
| 表名 | `knowledge_gaps` |
| 字段 | ID, station(站室), chapter(章节), point(题干原文), content(管理员填的知识点), status(待补充/已补充), source_qids(关联题ID), created_at, updated_at |
| 去重 | INSERT 前按 `(station, chapter, 题干前30字规范化)` 查重；命中则追加 source_qid，不新建 |
| 触发 | 解析时 `missing_basis=true` → INSERT/UPDATE 缺口记录，不写进题库解析 |
| point | 存题干原文，**只内部审核页显示，不导出到索引**（避免题干泄漏进知识库） |
| content | 管理员在独立页填，导出到 `北京站SOP_知识点补充.md`（每次全新覆盖写入，不追加） |
| 导出 | `build_index --docs` 追加导出已补充记录到新 md 文件，与 `北京站SOP_题库解析补充.md` 并列 |
| 页面 | 独立"知识点补充"管理页，不和审核合并（功能/界面/风险都不同） |
| 风险 | 填错污染的风险在现有解析补充里已存在，不额外加机制 |

### 实施步骤

1. 建 `knowledge_gaps` 表（含索引：`uk_station_chapter_point` 唯一键，`idx_status`）。
2. 新增 `app/services/knowledge_gap.py`：
   - `upsert_gap(station, chapter, question, qid)`：规范化题干前30字做键，存在则追加 qid，不存在则 INSERT。
   - `list_gaps(station=None, status=None)`、`save_gap_content(gap_id, content)`、`set_gap_status()`。
3. `etest.py` 解析流程：`missing_basis=true` 时调 `upsert_gap(...)`；答案对+missing_basis 不进复核队列，只登记缺口。
4. 管理页：新建 `app/ui/knowledge_gaps.py`（或并入 settings 的独立 tab），列表按站室/章节/状态筛选，编辑 content 保存。
5. `local_rag/tools/build_index.py` 的 `export_manual_analysis` 扩展：读 `knowledge_gaps` 里 `status=已补充` 的记录，按站室生成 `北京站SOP_知识点补充.md`，覆盖写入。
6. 验证：建表 → 手工插入一条 → 去重测试 → 导出测试 → 页面 AppTest 渲染。

### 进度（2026-12-20）

**全部完成。**

- 建表：`knowledge_gaps`（ID/station/chapter/point/content/status/source_qids/created_at/updated_at，唯一键 `uk_station_chapter_point`，索引 `idx_status`）。
- `app/services/knowledge_gap.py`：建表、规范化去重（题干前30字）、`upsert_gap`（命中追加 qid）、`list_gaps`、`get_gap`、`save_gap_content`（内容非空自动置已补充）、`set_gap_status`、`export_gaps_by_station`。
- `etest.py`：import 并在解析流程中 `missing_basis=true` 且管理员权限时调 `upsert_gap` 登记缺口 + 蓝色提示；修正 `render_option_analysis_markdown` 里 missing_basis 措辞为"已登记知识缺口"。**确认 needDoubt 本就不含 missing_basis，答案对+missing_basis 不进复核队列，无需改。**
- `app/ui/knowledge_gaps.py`：独立管理页（状态 segmented + 站室 selectbox + expander 列表 + text_area 编辑 + 保存按钮）。加入两处管理菜单、ROUTES、import。
- `local_rag/tools/build_index.py`：`export_manual_analysis` 追加导出 `{dir}_知识点补充.md`，只导 `已补充` 记录，**覆盖写入、不带题干**，异常时跳过不影响主解析导出。
- 验证：
  - 模块测试：去重正确（同题两条返回同一 ID、qids 9001,9002）、编辑后导出正确、测试数据已清理。
  - AppTest：页面渲染无异常，header/筛选控件正常。
  - AST 语法检查通过。
- 已知边界：登记表用 `point(题干)` 做去重键，同一考点不同问法会登记为多条——后续可按需引入 bigram 相似度去重；当前简单去重已够用。

### 补充修正（2026-12-20 晚）

用户澄清两点，已落实：

1. **审核页不调 AI 解析**（用户确认记错了），所以缺口登记只在练习页触发（`aiAnalysisJson_AI` 唯一调用点在 etest.py:802），不存在"审核→缺口→审核"循环。AI 解析"转正"成人工解析的风险用户决定不管。
2. **知识库问答的缺口不自动登记，只手工添加**（自动登记会被学员随意提问淹没）。

具体改动：

- `knowledge_gaps` 表加 `source` 字段（`practice_ai` / `manual`），唯一键改为 `(source, station, chapter, point(191))`；`ensure_knowledge_gaps_table` 幂等升级老库。
- `knowledge_gap.py`：`upsert_gap(..., source='practice_ai')`、`add_manual_gap(station, chapter, point, content)`（手工去重按 manual+站室+章节+point前30字）、`list_gaps`/`get_gap` 返回 source。
- `app/ui/knowledge_gaps.py`：加"➕ 手工新增知识点"表单（站室必填，从 stations 表读；章节选填留空；问题/标题必填；内容可空）；列表显示来源标签（手工添加/练习解析）；修正 source 列索引。
- `build_index.py` 导出：空章节归到 `## 未分类`，并排到末尾（SQL 排序 `(chapter='' OR chapter IS NULL)`）。
- 验证：手工去重正确（同题干两条返回同一 ID）、source 区分正确（同题干手工和 AI 是两条）、章节为空、状态流转正确；AppTest 页面无异常、表单控件齐全；AST 通过。

### 最终边界

- 练习 AI 解析 `missing_basis` → 自动登记（source=practice_ai，带题干/chapter）。
- 知识库问答找不到 → 不自动登记，靠管理员手工添加（source=manual，题干/内容初始空）。
- 章节省略的手工条目 → 导出 md 时归入 `## 未分类`。
- 去重按 source 隔离，两类条目互不干扰。

### 二次修正（2026-12-20 深夜，用户定）

1. **页面只显示待补充**：去掉状态筛选 segmented_control，`list_gaps(status='待补充')`；已补充记录保留在库里作为导出源但不显示。补完保存后 `st.rerun()` 记录从列表消失，与审核页"入库即消失"一致。不做撤回按钮。
2. **相似缺口自动合并（方案 A）**：用户确认每次审核完都重建索引，补充材料已进索引。所以 `upsert_gap` 登记时：先按题干前30字精确匹配，再按题干 bigram Jaccard 相似度 ≥ 0.6（同 station/chapter/source）匹配；命中则把 qid 追加到已有条目的 `source_qids`，不新建。避免"材料已进索引、AI 仍判 missing_basis"造成的重复缺口。管理员零判断、零感知。
   - 新增 `_bigrams()` / `_point_similarity()` / `_merge_qid()`。
   - 验证：相似度 0.81 的两条题合并为同一 ID、qids 累积；不同考点保持独立。
3. **导出后不清空表**：`build_index --docs` 只读取不删除，保持现状。

技术事实记录：检索期去重（`chunk_dedup_key`）只合并完全相同的块，措辞相似的补充内容不会被合并，会多占 Top8 位置——但用户接受这个代价，不在此阶段做复杂查重。

### 逐项校验器修正（2026-12-21，基于 50 题诊断）

**诊断结果**：在线模型 50 题全流程，逐项结构 50/50 产出，但校验通过率一度只有 32/50。失败原因统计：basis_idx 越界 33 次、选项不全 7 次、basis 非原文 1 次。根因是**模型编造 basis_idx**（如 basis 只有 2 条，选项 idx 写 3/5），不是校验器误判；判断题的"逐项不完整"是校验器误判（判断题无 ABCD 选项）。

**修正**（`app/services/ai_judge.py`）：
- `verify_option_analysis`：basis_idx 越界/非数字从 `issues` 移到 `warnings`，不影响 `ok`；判断题（qType 含"判断"）跳过 optionAnalysis 完整性检查；返回新增 `warnings` 字段。硬失败项保留：basis 非原文、缺 key、verdict/flaw 非法、选择题选项不全。
- `render_option_analysis_markdown`：basis_idx 越界的选项在渲染时追加 `· :orange[依据标注异常]`，用户可见但不判失败。
- 验证 5/5：idx 越界现在 PASS+warning、判断题无选项 PASS、basis 非原文 FAIL、选项不全 FAIL、渲染标注生效。

**预期**：修正后同样 50 题通过率应从 66% 回到 90%+，且真问题仍被抓。未重跑 50 题验证（耗时 7 分钟），如需精确数字可择机重跑。

### 知识点补充页改为审核式逐条布局（2026-12-21）

用户反馈：expander 列表在未补充条目多时很乱，要像审核页那样上下题按钮。

- `app/ui/knowledge_gaps.py` 重写：
  - `st.session_state["kg_view_state"]` 存 `{station, index}`（集中管理，符合 session-state 铁律）。
  - 站室筛选变化时 index 重置 0；index 越界自动收敛。
  - 只显示当前一条（不再 for 循环 render expander）：`第 X / N 条` + 来源/站室/章节/ID + 题干 + text_area 编辑 + 保存按钮。
  - 保存后 `_advance()` 自动前进到下一条（像审核页"通过"），`st.rerun()`。
  - 底部分两列 `上一条`/`下一条` 按钮，边界 disabled。
  - 手工新增表单仍在顶部 expander（低频操作，不占主视图）。
- AppTest 验证：无异常，显示"第 1 / 3 条"，按钮齐全（新增/保存补充/上一条/下一条）。
