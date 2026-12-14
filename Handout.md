# 交接说明：本地知识库多来源改造

## 一、修改目的

把 `本地知识库服务` 从"北京站 SOP 单库检索"升级为**多站室 + 多文献体系的知识库**,服务于考试之外的**培训场景**。

起因:知识库 Q&A Demo 和练习解析共用同一个本地检索服务,原先只能检索北京站 11 份 SOP。现要推广到"3 站 1 室"(北京站、天津站、武清站、总控室),并纳入调控中心体系文件、国家标准、公司体系文件。核心判断是:知识库不应只服务考试,更要服务培训,因此检索要能按来源区分和排序,而不是只按站室隔离。

## 二、重要上下文

### 1. 架构分工(已确认)

```
文献(QuesRefer/各来源目录/)
   → 本地知识库服务 本地解析/切片/索引(全程离线,数据不出本机)
   → /v1/search 返回相关条款
   → ETest 的 project_rag.local_rag_answer() 组 prompt
   → DashScope qwen-max 生成带引用答案
   → 界面展示(仅生成环节出网)
```

本地服务只做检索,不调在线模型;送条款给 qwen-max 的是 ETest 侧。

### 2. 来源代码表(全部大写)

| 代码 | 含义 | 类型 |
|---|---|---|
| BJ | 北京站 | 考试站室 |
| TJ | 天津站 | 考试站室 |
| WQ | 武清站 | 考试站室 |
| ZKS | 总控室 | 考试站室 |
| DKZX | 调控中心 | 管理机构(不考试,有自己的规章体系) |
| GJBZ | 国家标准 | 全局通用(原 GJTX 已改) |
| GSTX | 公司体系 | 全局通用 |

TG(塘沽站)、BF(北方站)留作代码表备用,暂不建目录。

### 3. 目录映射(平级目录,由用户自行建立)

```
QuesRefer/北京站SOP
QuesRefer/天津站SOP
QuesRefer/武清站SOP
QuesRefer/总控室SOP
QuesRefer/调控中心体系
QuesRefer/国家标准
QuesRefer/公司体系
```

DKZX 与 GSTX 必须分开:公司体系和调控中心各有自己的一套规章规范。

### 4. 过滤与排序规则(已确认)

- **练习解析不过滤来源**:存在公共题库,不能按站室过滤掉其他来源。
- **解析引用的优先顺序**:本站 > 调控中心体系 > 公司体系 > 国家标准。这是**展示/引用优先级**,不是法律效力排序;培训解析不是合规审查。公开题库题目无"本站"概念,跳过本站,按 `DKZX > GSTX > GJBZ` 走。
- **Demo 模式**:`source` 不传则检索全部来源。
- 实现方式:`source` 参数在 RRF 融合后按来源加权排序(mode=rank),不是硬过滤(mode=filter)。`/v1/search` 增加 `source` 与 `mode` 字段。

### 5. 索引规则(已确认)

- chunk id 按来源独立编号:`BJ-0001`、`TJ-0001` 各自从 1 开始。
- 版本号:文件名含"修订版X.X"的照旧提取;无版本号的文件允许入库,内容变更时自动生成递增版本 `v1 → v2 → v3` 并 supersede 旧版,不再抛异常拒绝。
- 去重:`(source, 正文前200字)` 作为去重键,同一来源内去重,跨来源保留(避免公司体系引用国标条款时被误删)。去重在 `search.py` 检索阶段做。

### 6. 重排(暂不启用,已实测)

CUDA 环境下 CrossEncoder 重排 20 条候选实测 8.8~9.0 秒,不重排检索 0.1 秒。效果无标注集验证,继续 `use_reranker:false`。

### 7. 项目边界

本次改动在 `本地知识库服务`(独立部署)内部,不在 ETest 项目内。涉及 `config/settings.yaml`、`app/ingest.py`、`app/search.py`、`app/main.py`、`data/manifest.yaml`。ETest 侧 `project_rag.local_rag_answer()` 的命名与 prompt 已通用化,无需再改。

## 三、实施清单(待完成)

- [x] `settings.yaml`:新增 `sources` 代码表、`docs_dirs` 目录映射、`source_rank` 优先顺序
- [x] `ingest.py`:按来源独立编号 chunk id;manifest 打 `source`/`dir` 字段;无版本号文件支持 `v1→v2` 递增与 supersede;docx 内嵌图片 CRC 损坏时容错(只读正文)
- [x] `search.py`:去重键改为 `(source, 正文前200字)`;增加 `filter`/`rank` 两种模式,`rank` 按来源加权(权重 `1/(1+pos*0.5)`)
- [x] `main.py`:`/v1/search` 请求模型增加 `source`、`mode` 字段;服务标题改为「本地知识库 RAG 检索服务」
- [x] 重建索引:当前 3559 条(BJ 2187 / GSTX 1216 / GJBZ 156),TJ/WQ/ZKS 目录建成后需再重建一次;已验证 id 前缀、跨来源去重、加权排序
- [x] ETest 侧:练习解析传当前站室 `source` + `mode=rank`,公共题库(`sourceTable=commquestions`)传空走默认 `DKZX>GSTX>GJBZ`;Demo 模式不传参数全开放

### 索引维护方式（最终版）

- **唯一对应表**:`config/settings.yaml` 的 `source_catalog`,每行含 `dir/code/name/type/rank`。新增或移除文献目录只改这里。`RegWord` 是规章上传备份源,故意不列入。
- `config.py::_derive_views()` 从主表派生 `docs_dirs`(扫描映射)、`sources`(代码表)、`source_rank`(排序优先级),不再手工维护三处。
- **版本号与 supersede 已取消**:`ingest.py` 不再从文件名提取版本号,内容变更就地更新 sha256。更新流程改为清除该来源索引后重建。
- **CLI**(`本地知识库服务/build_index.py`),带分批进度输出(每 160 条打一次):
  - `python build_index.py` — 全量重建
  - `python build_index.py --status` — 查看来源分布
  - `python build_index.py --rebuild 北京站SOP`(或 `BJ`) — 清除该来源旧索引并重建,合并回现有索引
  - `python build_index.py 北京站SOP 总控室SOP` — 只刷新指定目录(不清旧,合并)
- `build_index.py --reset` 清空全部索引和 manifest。

### 演示前待办

- [x] 用户要求清空全部索引及备份,`data/` 目录已清空,从干净状态开始
- [ ] 手工执行 `python build_index.py` 或按目录分批重建,等文件补齐
- [ ] 重建后启动服务:`python -m uvicorn app.main:app --host 127.0.0.1 --port 8765`
- [ ] `天津站操作规程.docx` 内嵌图片 CRC 损坏,已做容错解析;建议用户重新保存该文档彻底修复
