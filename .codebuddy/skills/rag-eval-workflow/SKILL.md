---
name: rag-eval-workflow
description: ETest-MySQL 本地 RAG 知识库评测流程技能。当需要评测知识库命中率与 AI 解析答案一致性、抽题建评测集、复测同一批次、排查未命中题或撰写 RAG 评测报告时使用；规则为同批次固定 50 题、不同批次随机抽 50 题（只保留最新题集），复用现有 8765 服务且串行评测，只输出最新 Hit/答案一致性与按题型结果，MRR 仅作参考不作为优化目标。
---

# RAG Eval Workflow

## 何时使用

- 用户要求“评测 RAG”“测一下知识库命中率”“跑一次检索评测”“抽 50 题测一下”。
- 用户要求“同批次复测”“重跑刚才那批题”“换个问题再测一次”。
- 需要解读评测结果、未命中归因或写评测报告。

## 核心规则

1. **批次与题库**
   - 一个“评测批次”= 一次完整的评测任务（一次调参/索引变更/版本验证），**同批次固定同一份 50 题**，复测、补测都复用该文件。
   - **不同批次重新随机抽 50 题**：从对应站室题库纯随机抽题（不按题型分层，不限站室，北京站/天津站/总控室/武清站都可跑）；抽题写到 `Test/rag_evals/data/test_<站室>_50.jsonl`，**覆盖旧文件、只保留最新一份**。
   - `Test/rag_evals/data/test_北京站_固定50.jsonl` 是固定回归对比专用题库，**绝对不能覆盖或改写**；只有版本回归对比才用它。
   - `Test/rag_evals/data/test_北京站_30.jsonl` 等旧样本不是默认评测集，除非用户明确指定。
2. **权重**：评测权重一律取 `rag_config` 里该站室的练习权重（CLI 自动调用 `get_practice_weights`），不手动传权重、不改 `rag_config`；默认 `top_k=8`，除非用户明确要求才改。
3. **服务边界**：复用用户已启动的 `127.0.0.1:8765` 本地 RAG 服务，先检查健康；**不启动、不重启、不 reload、不 kill 服务**；服务不可用时停下并告知用户，由用户自行启动。
4. **串行执行**：检索不并发（XPU 环境并发会打挂服务）。50 题长评测优先走 CLI（进程内逐题串行，无 MCP 超时问题）；MCP 的 `rag_eval` 只用于临时小批量，必要时配合 `offset`/`limit` 分批串行。
5. **结果保存**：评测结果统一落盘到 `Test/rag_evals/results/`（CLI 自动写入带时间戳的 json）。做答案一致性评测时使用 `Test/rag_evals/eval_answer_consistency.py`，对**全部题（含未命中题）**做 AI 一致性判定，其 JSON 保存了每题 `ai_raw` 与 `references` 便于离线复盘。
6. **报告口径**：只输出**最新**评测结果，核心指标为 **Hit@8 + AI 解析答案一致性**（全题一致率、命中题一致率、命中/一致四格归因、按题型命中与一致）；**MRR@8 照常输出，但仅作参考、不作为优化目标**。不做新旧索引/重排模型/历史批次之间的对比表，除非用户明确要求。不同批次的随机 50 题难度不同，指标不具可比性。

## Workflow

### 1. 确认服务状态

先调用 MCP `rag_status`（或依赖 CLI 内置健康检查），确认本地服务健康、索引可用。不可用则报告并停止，不要自行重启 8765。

### 2. 判断新批次还是同批次

**新批次（重新随机抽 50 题）：**

```powershell
python local_rag/tools/rag_eval.py --test 北京站 50 --top-k 8
```

- `--test` 第一个参数为站室名（可带或不带 `SOP` 后缀）；第二个参数是抽题数，固定 50。
- **不要加 `--seed`**，保证不同批次的随机性；命令会覆盖生成新的 `Test/rag_evals/data/test_<站室>_50.jsonl`（只留最新）并立即评测。

**同批次复测（复用上一次抽出的 50 题，不重新抽题）：**

```powershell
python local_rag/tools/rag_eval.py --test 北京站 50 --top-k 8 --questions-file Test/rag_evals/data/test_北京站_50.jsonl
```

- `--questions-file` 指定已有 jsonl 后跳过抽题，只评测该文件；相对路径以项目根目录为基准。
- 同一批次内重跑、补测都走这条命令，保证同一批题的结果可比。

**固定 50 题回归对比（用户明确要求版本回归对比时才用）：**

```powershell
python local_rag/tools/rag_eval.py --test 北京站 50 --top-k 8 --questions-file Test/rag_evals/data/test_北京站_固定50.jsonl
```

**单题检索/诊断：** 用 MCP `rag_search(question, top_k=8)` 或 `rag_diagnose(question)`；批量临时评测可用 MCP `rag_eval(questions_path=..., top_k=8)`，长任务改走 CLI。

### 3. 答案一致性评测（核心指标）

对同一批题跑答案一致性评测（DeepSeek 依据 Top8 条款独立推导答案，再与题库答案比对，全题判定）：

```powershell
python Test/rag_evals/eval_answer_consistency.py --questions Test/rag_evals/data/test_北京站_50.jsonl --checkpoint 10
```

- 结果写 `Test/rag_evals/results/<题集名>_consistency.json` 与 `.md`；`summary` 含 `hit_rate`、`mrr8`（仅参考）、`consistent_rate`（全题）、`consistent_on_hit_rate`（命中题）、`grid`（四格归因）与 `by_type`（按题型命中/一致）。
- 旧口径结果（只判命中题）可用 `--resume` 补判未判定题，不必重跑全部。

### 4. 读取结果并写报告

CLI 运行时会把完整结果写入 `Test/rag_evals/results/eval_<站室>_sop<题数>_<时间戳>.json`，包含 `summary`（总/分题型 Hit 与 MRR）、`attribution`（未命中归因）、`missed_ids`、`details`。按以下格式报告（MRR 仅参考，不作优化目标）：

```markdown
## RAG 评测结果（<站室>，随机 50 题）

- Hit@8：xx/50（xx.x%）
- MRR@8：0.xxx（仅参考，不作为优化目标）
- 全题答案一致率：xx/50（xx.x%）；命中题一致率：xx/xx（xx.x%）
- 四格归因：命中且一致 x、命中但不一致/证据不足 x、未命中但一致 x、未命中且不一致/证据不足 x
- 按题型：单选题 x/y（一致 z）、多选题 x/y（一致 z）、判断题 x/y（一致 z）、填空题 x/y（一致 z）
- 未命中：N 题（ID：...）
- 归因：知识缺失 x、解析漏抽 y、证据分散 z、判题口径 w（如提供）
```

- 只给本次最新结果，不做对照表/历史对比；MRR 可输出但不作为优化目标。
- 未命中归因直接取自 `attribution`，不要凭空猜测；需要单题排查时再用 `rag_diagnose`。
- 四格归因处理方向：命中但不一致/证据不足 → 证据分散、条款不全或题库答案存疑，复核或补资料；未命中但一致 → 规则判题盲区（如否定式），不动索引；未命中且不一致/证据不足 → 真检索或知识缺口，补材料/改切片。

## 禁忌清单

- 不覆盖 `test_北京站_固定50.jsonl`。
- 不修改 `rag_config` 权重、不手动传 `weights`、不改默认 `top_k=8`。
- 不并发请求 8765，不重启/reload/kill 服务。
- 新批次不要带 `--seed`，不同批次之间不做指标对比。
- 不在报告里堆砌旧结果或新旧模型/索引对比表。
- 不把 MRR 作为优化目标（可输出作参考）；一致性评测不只对命中题，必须覆盖全部题。
