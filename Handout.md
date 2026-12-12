# Handout：答题流程改造交接（未完成任务 + 处理步骤）

> 面向新会话。前半部分是已完成的现状（避免重复排查），后半部分是待办。行号基于 2026-12-12 当前 `etest.py`，改动后请以函数名定位。

---

## 一、当前已完成（已实测通过，勿重复验证）

改动集中在 `etest.py`，核心函数：

| 位置 | 函数 | 改动 |
| :--- | :--- | :--- |
| 3399 | `updateAnswer` | 去掉 `@st.fragment`；`userAnswer` 写入改为 `%s` 参数化 |
| 3534 | `updateSingleAnswer` | 新增。单选改 `on_change`，只在选择变化时记录（第二轮起改为只记内存） |
| 3556 | `updateMOptionAnswer` | 按 `moption_{qid}_` 前缀收集，key 含题号 |
| 3699 | `exam` 填空分支 | 单空：`textAnswer_{qid}_0` + `on_change` 自动保存；**多空：`st.form(fibForm_{qid})` + `fibValue_{qid}_{i}` 一次性保存** |
| 3958 | `updateTA(qid)` | 按题目 ID 处理（原来用 `curQues`，第一题会写成 ID=0；第二轮起只记内存） |
| 3972/3979 | `clearAnswerWidgetState` / `cleanStaleAnswerKeys` | 重新出卷全清；渲染时只清非当前题的残留键（含 `fibValue_`） |
| 3621 | `exam` | 去掉 `@st.fragment`（否则主脚本不重跑，统计永远慢一拍） |
| 3998 | `quesGoto` | 下拉改用题目 ID，兼容旧字符串值；去掉 `@st.fragment` |
| 4012 | `displayTimeCountdown(answeredCount, unansweredCount)` | 统计由外部传入；去掉 `@st.fragment`（第二轮：iframe 内容恒定 + 统计走缓存） |
| 4151 | `buildSubmitPrompt()` | 新增，生成交卷提示文本（第二轮改为走缓存） |
| 4161 | `renderExamArea()` | **新增 `@st.fragment`**，整体包住「统计占位+上/下题/交卷按钮+答题卡占位+题目」 |
| 5770 附近 | 主脚本调用点 | 交卷改「打 `pendingSubmit` 标记 + `st.rerun(scope="app")`」，dialog 由 fragment 外的主脚本打开 |

**已修复并实测的现象**：

- 作答后统计即时更新；切题回显正确；多选不再跨题串答案；填空不点"确定"直接切题也不丢；反复切题不再重写答案/错题次数不再虚增；答题卡不再显示过期状态。
- **作答只重绘答题区**：实测点击选项后 `[data-stale="true"]` 元素全部落在答题区内，`staleInSidebar = 0`，侧边栏 iframe 标记（时钟/菜单）全部保留 → 侧边栏、天气、版本不再随作答重跑。
- **交卷全流程通过**（练习模式）：交卷 → 弹窗「你没有作答的题为…」→ 确定 → 成绩弹窗（算分/合格判定正确）→ 确定 → 回到「请先生成新的题库」；取消 → 回到答题区且输入内容保留。
- **多空填空**：form 内输入两个空不被打断，点「保存本题答案」写入 `1050;580`，回显正确。

### 第二轮：作答零写库（减少刷新感，2026-12-12）

目标：点击选项不再触发数据库写入与全表查询，作答只剩一次轻量 fragment 重绘。

| 函数 | 改动 |
| :--- | :--- |
| `recordAnswer(qid, text)` | 新增。作答只写 `st.session_state.examAnswers` 并标记 `dirtyAnswerQid` |
| `flushPendingAnswer()` | 新增。把待下库答案写回 `exam_final_*`，只在切题/跳转/交卷时调用 |
| `getExamRows(force=False)` | 新增。整卷缓存到 `st.session_state.examRowsCache`，fragment 重跑不再 `SELECT *` |
| `effectiveAnswer(row)` / `rowWithAnswer(row)` | 新增。内存答案优先于库内答案，回显/统计立即正确 |
| `invalidateExamPaper()` | 新增。换卷/重新生成时清空缓存、答案队列与倒计时 token |
| `updateSingleAnswer` / `updateMOptionAnswer` / `updateRadioAnswer` / `updateTA` / 多空填空 form | 全部改调 `recordAnswer`，不再写库 |
| `changeCurQues` / `quesGoto` | 切题前先 `flushPendingAnswer()` |
| `renderExamArea` | 统计、答题卡、题目定位、交卷提示全部走缓存 + 内存答案；交卷前 flush（第三轮进一步去掉 `st.empty` 回填） |
| `renderExamCountdownBar()` | 新增（第三轮）。倒计时条在主脚本渲染，fragment 重跑不碰它 |
| `displayTimeCountdown` | 只剩统计 3 指标 + 超时检查；倒计时 iframe 已移出 |
| `exam` 判断题分支 | 单 key `radioChosen_{qid}` + `index` 控制选中，不再在 `_0`/`_1` 之间换 key |
| `exam` 学习痕迹 | `updateStudyInfo` 改为每题只写一次（`lastStudyQid`） |
| `buildSubmitPrompt` | 用缓存列出未作答题号，不查库 |

实测（练习模式，朱红曼/总控室，269 题）：

- 单选/多选/判断各答 1 题：统计即时 1→2→3，控件选中态保持，无重建闪烁
- 作答后查库确认 `userAnswer` 仍为空；点「下题」后立即变为 `1` / `0` / `1`
- 交卷弹窗正确列出第 2–269 题（内容来自缓存）

代价（按“考试禁止刷新页面”这一前提接受）：答案保存在 `session_state`，浏览器会话丢失会丢掉最后一次未 flush 的答案；写库集中在切题与交卷瞬间。

### 第三轮：闪烁定位（结论：两个真凶都不在“重绘内容”）

现象：作答时答题区像整块刷新；把页面滚到底部时只有上半屏刷、答题区反而不闪。

1. **倒计时 iframe 被重挂**：`displayTimeCountdown` 原本在 fragment 内，每次作答都重新 `st.iframe`，iframe 重新加载 → `Countdown-Circle.txt` 里的 JS 从注入值重新倒数，表现就是“改个选项，考试时间被重置”。修法：新增 `renderExamCountdownBar()` 放在主脚本（fragment 外）渲染，只有主脚本重跑时才用“当下剩余秒数”重建一次；`displayTimeCountdown` 只保留统计与超时检查。
2. **`st.empty()` 占位回填**：统计与答题卡原来在函数结尾才回填到顶部/中间的占位符，fragment 重跑时前端先收到空占位，顶部高度塌陷后再展开 —— 肉眼就是“上半屏刷一下”。修法：把 `getExamRows()` 与 `effectiveAnswer()` 的统计数据提前算好，统计、按钮、答题卡、题目全部按固定顺序就地渲染，彻底不用占位回填。

顺带把作答路径上的 SQL 与文件 IO 归零：`cachedParam()`（显示考试时间/考试时间/AI 解析开关/千问与 DeepSeek 模式）、`getExamAIOptions()`（练习模式大模型列表）、收藏状态按题缓存、倒计时 HTML 模板进程内缓存；`invalidateExamPaper()` 统一清这些缓存。

验收：同一题反复改选项，只有统计数字变化，顶部不塌陷、计时器连续递减、答题卡顺序不动。

#### 缓存带来的两个连带修复（0.48.505）

- **AI 解析「保存后切题又变回旧内容」**：`examRowsCache` 里的 `row[5]`（qAnalysis）不会随库更新。修法：新增 `updateCachedAnalysis(qid, text)`，在 `save_question_analysis` 成功后与 `delAnalysis` 后各调一次；缓存行容器必须是 `list`（`execute_sql` 返回元组，直接赋值会报 `TypeError: 'tuple' object does not support item assignment`）。
- **AI 模型选择闪烁**：`sac.segmented` 是 iframe 自定义组件，每次 fragment 重跑都会重挂。改用原生 `st.segmented_control` + 预置 `session_state`（不传 `default`）；子模型默认写死为千问 `Max`、DeepSeek `Flash`，各厂商用独立 key 在会话内记忆，Kimi 单模式不渲染「模式」列。

`commFunc.py` 的 `git diff` 里另有约 50 行改动**不是本轮产物**，是其原有未提交修改，勿回滚。

---

## 二、环境与复现

- 生产实例：**8501**（用户自己起的，不要随意 kill）。
- 测试实例：**8502**（本轮使用，已停止）。启动命令：

```powershell
cd 'd:\Simon\Codes\ETest-MySQL'
Start-Process -FilePath python -ArgumentList '-m','streamlit','run','etest.py','--server.port','8502','--server.headless','true' `
  -WorkingDirectory 'd:\Simon\Codes\ETest-MySQL' `
  -RedirectStandardOutput 'd:\Simon\Codes\ETest-MySQL\.codebuddy\s8502.out.log' `
  -RedirectStandardError  'd:\Simon\Codes\ETest-MySQL\.codebuddy\s8502.err.log' -WindowStyle Hidden
```

**stdout 会落到 `s8502.out.log`，这是本项目最有效的调试手段**（见第四节探针法）。

- 数据库：`etest-mysql`（MySQL 端口 3001，走 mysql MCP）。
- 测试账号：`userName=11255`（朱红曼，总控室，普通 user，密码 1234）。
- 出卷后表名：`exam_final_总控室_11255_练习题库`（`exam_final_{站点CN}_{userName}_练习题库`）。
  - 该带 `userName` 的写法只适用于**练习模式**（恒 `examRandom = True`）；考试模式若 `考试题库每次随机生成 = 0`，表名退化为 `exam_final_{站点CN}_{场次}`，同场次考生共用一张卷面表。
- 平台管理员：`1`（刘斌/北京站）、`11213`（张力/总控室）。

复现答题流程：

1. 打开 `http://localhost:8502` → 站点「总控室」→ 用户「朱红曼」→ 密码 `1234` → 登录
2. 侧边栏 iframe 菜单：功能 → 生成题库 → 点按钮「生成题库」→ 等提示「题库生成完毕」
3. 功能 → 题库练习
4. 答题卡跳转：点下拉 input → `pressSequentially('第95题')` → `Enter`

---

## 三、未完成任务（按优先级）

### P0-1 其余 SQL 字符串拼接仍有崩溃风险

**现象**：题干/选项/答案里出现英文单引号 `'` 时，`execute_sql` 抛 SQL 语法错误（答题直接报错）。

**位置**：`updateAnswer`(3399) 除已改的第一条外，后面对 `Question`/`qType`/`qOption` 的 SELECT/UPDATE/INSERT 仍是 f-string；`calcScore`(3457) 的 `morepractise` INSERT/UPDATE 同样；`addFavQues`/`delFavQues`(约 3606-3620) 也是。

**步骤**：

1. 逐个把变量部分替换为 `%s`，调用签名 `execute_sql(cur, sql, (a, b))` / `execute_sql_and_commit(conn, cur, sql, (a, b))`
2. 注意 `execute_sql_and_commit` 是否支持 params 参数；不支持就补一个透传（在 `commFunc.py` 里改，先确认调用点不多）

**验收**：在 `questions` 表插一条题干含 `'` 的题，出卷后作答，无异常且 `userAnswer` 正确。

### P0-2 `updateStudyInfo` 每次 rerun 都执行

**位置**：`updateStudyInfo`(3579)，调用点在 `exam` 内（`if st.session_state.examType != "exam": updateStudyInfo(row)`）。`exam` 已不是 fragment，所以现在**每次点击任何控件都会跑 2 次 SELECT**，并可能反复更新 `studyinfo`。

**步骤**：

1. 在 `exam` 里改成"每题每次出卷只写一次"：

   ```python
   key = f"studied_{st.session_state.examFinalTable}_{row[0]}"
   if st.session_state.examType != "exam" and not st.session_state.get(key):
       updateStudyInfo(row)
       st.session_state[key] = True
   ```

2. `clearAnswerWidgetState()` 里顺手清掉 `studied_` 前缀键，避免长会话键膨胀

**验收**：同一题反复点选项/切题回来，`studyinfo` 表对应行不再被重复写。

### P0-3 判断题 radio 的 key 随作答状态变化（已修复）

**位置**：`exam` 内判断题分支，原来是 `key=f"radioChosen_{row[0]}_0"`（已作答）与 `_1`（未作答）两套。

**问题**：作答瞬间 key 变化 → widget 整体重建，出现二次闪烁；也是"选完答案跳动"的来源之一。

**已改**：统一 `key=f"radioChosen_{row[0]}"`，用 `index=(int(row[6]) ^ 1) if row[6] not in ("", None) else None` 控制选中；`ANSWER_WIDGET_PREFIXES` 已包含 `radioChosen_`，切题时会清理非当前题残留。

**验收**：判断题选完，DOM 只更新选中态，不出现组件重建闪烁（实测通过）。

### P0-4 考试模式的次数限制未验证（其余已验证）

**已验证**（朱红曼/总控室，考试模式，场次「年终绩效考试」100 题）：

- 登录页选「考试」→ 菜单出现「选择考试/开始考试」
- 选择场次 → 开始考试 → 生成 100 题 → 答题区正常、统计 0/100
- **倒计时归零强制交卷**：把 `setup_总控室.考试时间` 临时改为 1（分钟），超时后任意一次交互 → 出现「⚠️ 考试时间已到, 系统已强制交卷」→ 成绩弹窗正常弹出 → 确定后回到「请先选择考试场次并点击开始考试」
- `examresult` 正确落库：`userName=11255, examScore=0, examPass=0, examName='年终绩效考试'`

**仍未验证**：

- 同场考试次数限制（`examLimit` + HAVING Count 查询），需要连考 3 场

**已确认的既有缺陷**：`score_dialog` 里 `if examType == "exam" and calcScore:` 判空 —— `calcScore` 在 3447 行已被置 False，导致 **考试模式交卷后不会 `logout()`**（实测确定后仍停留在登录态）。属于历史遗留，改不改取决于产品预期（自动登出 or 保留在登录页）。

**测试注意**：测考试模式需要临时放开场次 `examidd.validDate`（总控室现有场次均已过期）与调小 `考试时间`，测完必须恢复，见第六节。

### P1-1 成绩口径与文案不符（新发现）

`calcScore()` 用 `SELECT ... FROM examFinalTable where userName = {userName}` 取行，**未作答的题 `userName` 仍是 0，不参与统计**。两次实测都印证：

- 练习卷 269 题只答 2 题 → 弹窗「答对 2 题　答错 0 题（含未作答）」
- 考试卷 100 题只答 1 题 → 弹窗「答对 0 题　答错 1 题（含未作答）」

也就是说「含未作答」这个括注是错的，未作答的题根本没进分母/分子。

**步骤**：`wrongCount` 单独按 `userAnswer = ''` 统计未作答数，或把文案改成「已作答 N 题中答错 M 题」，由产品口径决定。

**验收**：弹窗里三个数字自洽（答对 + 答错 + 未作答 = 总题数）。

### P1-2 倒计时 iframe 每次作答重建（已修复）

`displayTimeCountdown` 用 `st.iframe` 渲染 JS 倒计时，原来内容里嵌了「剩余秒数」，所以每轮 fragment 重跑都会重建 iframe，倒计时视觉跳动、甚至被重置。**已彻底修好**：倒计时移到 `renderExamCountdownBar()`，由主脚本（fragment 外）渲染，作答时完全不参与重绘；主脚本重跑时用「当下剩余秒数」重建一次。详见第一节“第三轮”的定位记录。

### P1-3 侧边栏 / 首页重复渲染

`gd_weather.py`、`hf_weather.py`、`getVerInfo()`、访问计数器在每次 rerun 都被重新调用（外部 HTTP + SQL）。加 `@st.cache_data(ttl=600)` 或 fragment 化，可明显降低每轮 run 的固定开销。

### P1-4 答题卡在 269 题时的体验

- 下拉是虚拟滚动 + 文本搜索，题量大时定位依赖手输"第N题"；可考虑按题型分组或提供题号输入框
- 选项按"未作答在前、已作答在后"重排，作答后整表顺序变化（已用 ID 做 value 规避了失配，但用户视觉上会看到列表重排）
- 决策点：是否放弃"未答题前置排序"，改为固定题号顺序 + 状态图标

### P1-5 作答提示文案换行错位

`renderExamArea` 内 `iCol1.caption(f"...(第{unansweredText}题), 可以在👉右侧下拉列表中跳转")`，长文本在窄列里断行位置难看（实测出现 `第6题)，可以在...` 单独成行）。改成 `st.markdown` 或用更短的句子。

### P2-1 未覆盖的测试点

- ~~多空填空题~~：已覆盖（form 方案，实测 2 空写入 `1050;580`）。3 空（如 223）与 4 空（如 221）尚未逐个实测，逻辑同源风险低
- **部分填空**：只填前一个空就保存，是否产生 `值;` 这种尾部空值，未验证判分表现
- **填空 AI 判分**：`flagUseAIBIF` 现在代码里被强制 `False`，`tongyi_AI_fib` 分支是死代码，若将来启用需重新验证
- **列宽/小屏**：只在 1000×420 下做过一次滚动验证（`main[data-testid="stMain"]` 是滚动容器，`window.scrollY` 恒为 0，别用 window 判断滚动）

---

## 四、调试与验证工具箱

### 1. 探针法（定位"为什么 UI 不刷新"）

在回调里加 `print(..., flush=True)`，在渲染处加另一条，然后看 `.codebuddy/s8502.out.log`：

```text
[PROBE-CB]     write qid=1 answer=3      <- 回调执行（写库）
[PROBE-SCRIPT] read pending=269 done=0   <- 主脚本重跑（读库）
```

- 只有 `CB` 没有 `SCRIPT` → 说明交互控件位于某个 `@st.fragment` 内，主脚本根本没跑。**本轮所有"慢一拍/不刷新"问题都是这条线索查出来的。**
- 两条的顺序必须是 `CB` 在 `SCRIPT` 之前，否则统计必然滞后。

### 2. Playwright 操作要点（踩过的坑）

| 场景 | 正确写法 |
| --- | --- |
| 点单选/判断题选项 | `label:has-text('A. 正确')` |
| 点复选框 | `[data-testid="stCheckbox"] label >> nth=N`（`label.click()` / evaluate 里 `.click()` **无效**，必须真实鼠标） |
| 答题卡下拉 | `click [data-testid="stSelectbox"] input` → `browser_type`（pressSequentially）→ `browser_press_key Enter` |
| 取选项文本 | `[data-testid="stRadio"] label` 的第一个是隐藏 widget label，需 `.filter(l=>l.innerText.trim())` |
| 判断是否整页 reload | `window.__reloadMarker` + `performance.getEntriesByType('navigation').length` |
| 判断灰化程度 | `document.querySelectorAll('[data-stale="true"]').length` |
| 滚动 | 容器是 `main[data-testid="stMain"]`，不是 window |

Playwright MCP 曾报 `EPERM mkdir C:\Users\simon`：`.mcp.json` 的 `--output-dir` 已修正为 `C:/Users/SimonX/.playwright-mcp`，若复现先查这里。

### 3. 数据侧验收 SQL

```sql
-- 逐题答案
SELECT ID, qType, qAnswer, userAnswer FROM `exam_final_总控室_11255_练习题库` ORDER BY ID;
-- 错题集（反复切题不应让 WrongTime 变化）
SELECT ID, WrongTime, userAnswer FROM morepractise WHERE userName=11255;
```

判定标准：点一次选项只应让目标题的 `userAnswer` 变一次、`morepractise.WrongTime` 只在"对↔错"翻转时变化。

### 4. 验证"只重绘答题区"

```js
const sidebar = document.querySelector('[data-testid="stSidebar"]');
// 先给所有 iframe 打标记
[...document.querySelectorAll('iframe')].forEach((f,i)=>{ try{ f.contentDocument.body.setAttribute('data-probe','p'+i); }catch(e){} });
// 点一次选项后再采样
[...document.querySelectorAll('[data-stale="true"]')].filter(e => sidebar.contains(e)).length
[...document.querySelectorAll('iframe')].map(f => { try{ return f.contentDocument.body.getAttribute('data-probe'); }catch(e){ return 'X'; } })
```

判定：侧边栏灰化数必须为 0，侧边栏 iframe（时钟/菜单）的 `data-probe` 必须全部保留。只有答题区内的倒计时 iframe 允许标记丢失（内容含剩余秒数会被重建）。

---

## 五、必须守住的约束（回归时逐条自检）

1. 回调函数**不能**加 `@st.fragment`（会延后到主脚本之后执行）。
2. 统计必须和作答控件处于**同一 fragment 层级或同一 fragment 内**：`exam` 单独做 fragment 会让外层统计永不刷新；现在的做法是整个答题区一个 `renderExamArea`。
3. widget `key` 必须含题号（或题目唯一 ID），否则前端会跨题复用状态 —— `moption_`/`textAnswer_` 的旧写法就是这么串答案的。
4. 只删 `st.session_state` 里的 key **不足以**重置前端 widget 状态，必须换 key。
5. 统计/答题卡要用 `st.empty()` 占位后回填，保证读库发生在写库之后。
6. `fragment` 内**不要**直接打开 `st.dialog`：改成打 `session_state` 标记 + `st.rerun(scope="app")`，由主脚本在 fragment 外调用 dialog（本轮交卷就是这么改的）。
7. `fragment` 内需要影响主脚本状态时，`st.rerun()` 必须显式 `scope="app"`，默认只会重跑 fragment。
8. **多字段输入用 `st.form`**：多个 `text_input` 各自 `on_change` 会在切换焦点时触发 rerun 重建控件，把正在输入的内容冲掉（多空填空题踩过）。
9. `fragment` 内不要再调用其他 `@st.fragment` 函数（会被内联，语义丢失且易混淆）。
10. 改动后用 `python -c "import ast; ast.parse(open('etest.py',encoding='utf-8').read())"` 先过语法，再重启实例验证。
11. **`etest.py` 全文件是 CRLF**。用脚本批量改文件时记得 `open(..., newline="")` 并保留 `\r\n`，否则整个文件行尾被改成 LF，git diff 会炸成几万行。

---

## 六、复测考试模式的临时改动（当前均已恢复）

总控室现有考试场次全部过期，直接进「选择考试」会看到下拉 disabled、placeholder 为 `No options to select`。要复测需临时放开：

```sql
-- 场次有效期（原值 1769875199，即已过期）
UPDATE examidd SET validDate = 1893455999 WHERE ID = 3;            -- 年终绩效考试/总控室

-- 考试时间（setup 表 param 列是 int，最小只能设 1 分钟）
UPDATE `setup_总控室` SET param = 1 WHERE paramName = '考试时间';   -- 原值 90

-- 测完恢复
UPDATE examidd SET validDate = 1769875199 WHERE ID = 3;
UPDATE `setup_总控室` SET param = 90 WHERE paramName = '考试时间';
-- 清掉测试成绩（按需）
DELETE FROM examresult WHERE userName = 11255 AND examName = '年终绩效考试' AND examScore = 0;
```

操作要点：

- 登录页的「练习 / 考试」是 iframe 内的 Mantine `SegmentedControl`，要点 `label` 文本（`[...frame.contentDocument.querySelectorAll('label')].find(l => l.innerText.trim() === '考试').click()`），点 `<div>` 无效
- 选「考试」后菜单才会出现「选择考试 / 开始考试」
- 倒计时渲染在 JS iframe 里，拿不到文本；验证超时要先等过点，再做**任意一次交互**（点选项/切题）触发答题区 fragment 重跑

---

## 七、组卷机制（章节权重 → 章节配额，本轮改造）

### 改造前的问题

旧实现给每道题一个 `randomID = randint(1000-100R, 1100-100R)`，最终 `ORDER BY randomID LIMIT N`。因为区间互不重叠，是**硬分档**：高权重档题量 ≥ 配额时，低权重档整章一道题都进不来（总控室单选 94 题抽 50，权重 5 的 UPS/EPS 30 道题必被饿死）。权重也无法表达“某章占 X%”。

### 改造后的规则（`commFunc.allocateChapterQuota`）

按题型逐个分配名额：

1. **阶段一（保底抽满）**：只对“权重高于最低档”的章节生效。若该章的名义份额（`剩余名额 × 该章权重 / 同级权重和`）超过它的题库量，就把该章抽满，避免重要的小章节被稀释。
2. **阶段二（按比例分配）**：剩余名额按 `权重 × 剩余题量` 分配，用最大余数法保证不丢名额；某章触顶时溢出份额自动流入其他章节（注水法）。
3. **权重 0** 的章节不参与常规分配，只在其他章节都抽满时兜底（保留旧语义）。
4. 章节内仍按 `ORDER BY randomID` 取题，同档内公平随机。

因此：

| 场景 | 结果 |
| --- | --- |
| 权重全相同 | 退化为**按题量比例随机**（与旧机制统计一致，实测 50 题分布 22/16/7/2/1/1/1 对应题量 42/30/14/3/2/2/1） |
| 某章权重高于其他 | 该章优先抽满，即使题库量很小（实测消防 3 题、权重 10 → 抽满 3） |
| 权重 0 + 其他章节足够 | 该章 0 题（实测公共题库为 0） |
| 想让某章**必进** | 把它的权重调到高于其他章节；同权重时只按题量比例，不保底（实测等权下消防 3 题只有 ~2 题入卷） |

### 生效前提（实测修正过，勿沿用旧说法）

- `exam_final_{...}` **每次生成都 DROP 重建**，章节配额按**当前权重**重新计算 → **改完权重重新点「开始考试」立即生效，不需要删表**
- `exam_{...}`（题池）在 `examRandom = 0` 且表已存在时复用、不重新灌题 → 它只影响“题库新增/重新审核的题会不会进入这一场次”，与权重是否生效无关
- 池子复用期间、权重不变时，两次生成结果**完全一致**（同场次同卷：实测池签名 `(163 行, SUM(randomID), MAX(ID))` 两次完全相同，卷面分布也完全相同。注意 `SUM(randomID)` 每次删表重建都会变，只能用来判断“本轮有没有重新灌题”，不要当固定常量）
- 反过来说：**同一场次中途改权重，会让之后开考的考生拿到不同的卷**，考试开始后不要再动权重
- `examRandom = 0` 时两张表名都**不含 userName**（`exam_{站点}_{场次}` / `exam_final_{站点}_{场次}`）→ 同站点同场次的所有考生**共用同一套题池和卷面表**，任何一次「生成/开始考试」都会 DROP 重建这份共享卷面（见 `commFunc.CreateExamTable` 1510 行）；练习模式恒为 `examRandom = True`（表名含 userName），不存在共享问题

### 实现位置

- `commFunc._safeChapterRatio` / `allocateChapterQuota`：分配算法（纯函数，无 DB 依赖）
- `commFunc.GenerExam` 抽题段：先按题型统计各章节池子（`CASE e.SourceTable ...` 把错题集/关注题集/公共题库映射成虚拟章节），再逐章节 `INSERT ... SELECT ... LIMIT`
- 题池来源用 `LEFT JOIN questions q ON q.ID = e.SourceID AND e.SourceTable = 'questions'`，不需要给 `exam_` 表加列，旧表复用也能正常工作

### 两个容易误判的现象

1. **同一道题入卷会按 `Question` 去重**：一道题若同时属于站点章节和错题集/关注题集，只会保留先入库的那条。所以错题集实际可抽题量常小于 `morepractise` 里的条数（实测 10 条 → 池子只剩 5），断言必须用去重后的池子。
2. `only_full_group_by` 开启时不能用字段别名分组，统计章节必须 `GROUP BY <完整 CASE 表达式>`。

### 测试脚本（`Test/` 下，已纳入 git）

```powershell
python -X utf8 Test\_test_alloc.py    # 分配算法单测 12 场景 + 300 次随机压测
python -X utf8 Test\_test_gener.py    # 集成: 差异化权重(消防10/UPS3) -> 高权重小章节抽满
python -X utf8 Test\_test_gener2.py   # 集成: 全等权 -> 按题量比例
python -X utf8 Test\_test_gener3.py   # 集成: 练习模式虚拟章节 + 端到端一致性(卷面 == 分配函数结果)
python -X utf8 Test\_test_gener4.py   # 集成: examRandom=0 的池复用/同卷确定性/改权重即时生效
```

五个脚本都会自己备份/恢复 `questionaff` 权重并 `DROP` 测试表，可反复运行。若脚本被删，按本节规则重写即可（核心断言：总题数、各章 = `allocateChapterQuota` 输出、高权重小池抽满、权重不变时两次生成完全一致）。
