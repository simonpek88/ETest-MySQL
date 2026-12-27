# 企业知识库问答、历史复用和缺口关联

## 入口与设置
- 页面 `app/ui/knowledge_qa.py::page_knowledge_qa`，由 `etest.py`「企业知识库」路由进入。模型为 Qwen、Hy4-Flash、DeepSeek 和本地大模型。旧「项目问答」、专用 JSON/向量及 `project_rag.rag_answer` 已移除，`Project_Overview` 的说明资料仍用于项目展示。
- `app/ui/knowledge_qa_settings.py` 供「A.I.设置」和问答页共用，通过 `app/services/ai_mode.py` 读写当前站室 `setup_*` 中 `paramName='知识库实时更新', paramType='others'`。0 优先复用、1 强制实时；两档未命中都实时回答。管理员/主管可切换，学员只读状态。新增/重置站室写入 0。与控制模型出网的「A.I.运行模式」独立，已停用的「测试模式」从各站室参数和模板复制路径清除。
- 推荐问题来自 `qa_log.recent_qa_questions`，取本站室可见的站室答案和通用答案，按最近成功回答时间去重取 6 道。所有模式沿用 Markdown 正文、来源及时间、折叠召回依据。

## 复用与实时检索
- `qa_log.py` 管理读写，`qa_evidence.py` 管理题目规范化、适用范围、引用与失效。题目仅做保守的空白、礼貌前缀和句末标点归一化，保留小数点、位号、参数和站名；旧 `normalized_question` 不作为复用键。唯一键 `(reuse_key, answer_scope)`，同题同范围实时成功后原位更新，失败/弃答/无可核对引用不覆盖旧答案。
- `answer_scope` 是通用或实际适用站室，与提问人登录站室分开。通用复用要求问题无本站语义、没有明确站名，并且可信引用只来自通用来源（公司体系、国家标准、调控中心等）；明确问某站按所问站室匹配。存站室规程的答案只在对应范围复用。
- 复用依据从 `references_json` 取原始证据 ID、章节、文件、文本及版本指纹。核对发布索引的切片哈希，与被引用切片、同主题及适用来源的内容指纹比对，重新发布无关内容不会全量失效。生成前后用 `/v1/index_count` 核对内存索引版本，版本一致且能逐条关联引用才写入可复用答案。旧记录缺完整引用时留待下次实时回答更新。
- 命中历史答案不调用模型。本地模式先判断复用，实时分支才检查本地模型服务。实时在线由 `project_rag.local_rag_answer` 编排自由检索；本地由 `local_model_rag_answer` 生成。Hy4-Flash 默认关闭思考，单次模型请求 60 秒，漏引时用同一上下文补答一次。模型空正文、超时、漏引和检索无命中分别处理。检索失败不登记知识缺口。
- `rag_client.search_qa_evidence` 返回原始召回，区分请求失败和正常空结果；单站滤芯检查表可随响应带 `checklist_context`。参数类查询规划、来源权重和父表扩展见 `mem:local_rag`。

## 数据关联和验证
- `qa_log` 同时记录题目、最近答复、检索词、追问、最近模型状态/耗时及缺口关联；`last_attempt_abandoned` 与旧答案有效性分开。
- `knowledge_gaps` 存缺口、人工补充和审核状态；`gap_questions(gap_id,qid)` 存多个来源关联。题库使用原题 ID，自由问答可能使用 `qa:<题干摘要>` 或旧候选登记的 `qa_log:<记录ID>`。`source_qids` 只是预览。删除和补充缺口时同步关联表及 `qa_log` 状态。
- 验证问答页时用 AppTest 或同等隔离层，替换模型、`log_qa` **以及** 自动登记缺口的 `registerGap`；单独用 MySQL 临时表验写入和迁移。模型调用路径约定见 `mem:local_llm`。