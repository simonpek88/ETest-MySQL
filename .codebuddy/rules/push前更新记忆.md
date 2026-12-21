---
alwaysApply: true
enabled: true
---

# push 前更新项目记忆

- 每次 `git push` 前，先核对并更新 Serena 的本项目结构与记忆（`.serena/memories/` 下的 `project-overview.md`、`core.md`、`conventions.md`、`local_rag.md` 等），确保与本次改动一致并随提交一起推送。
- 同时更新 CodeBuddy 的本项目永久记忆并清除过时记忆。
- CodeBuddy 永久记忆仅存本机用户目录、不随 Git 同步；跨机项目事实以 `.serena/memories/` 为准，CodeBuddy 记忆只记本机偏好与各机口径，两台电脑各自维护。
