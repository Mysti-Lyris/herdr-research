# PI 决策卡 (`<exp_id>` — Gate 审批)

> 目标：<= 25 行中文，帮 Human PI 在 1 分钟内拍板。

- **做什么 & 为什么**：(<= 3 句话概括核心假设与目标)
- **算力与时间账单**：后端 `autodl_active`（`<GPU>`）｜预估耗时 `~<X> min`｜预估显存 `~<Y> GB`

## `@dragon` 红队抓出的 Top 风险与已修补方案
| 风险级别 | 脆弱点 / 漏洞 | 已写入 Spec 的硬修补 |
| :--- | :--- | :--- |
| P0 | ... | ... |
| P1 | ... | ... |

## 请拍板选项
- **Option A（推荐）**：批准当前完整 Spec，放行 `@fish` 执行 Phase A Smoke + Phase B。
- **Option B（精简版）**：先只跑核心对照组（省 `~<Z> min`），视结果再开第二阶段。
- **Option C（暂停调整）**：先修改假设/边界后再审。

> 批准后总管猫将执行：`synapse.py gate-approve --project "<Repo>" --exp "<exp_id>" --note "<所选方案>"`
