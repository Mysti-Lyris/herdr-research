# Survey Brief: `<topic_slug>` (`SURVEY_DISPATCH` — Direct Literature & Codebase Support)

> **分工原则（零中转）**：`@cat` 或 `@dragon` 提出调研/核验问题并给出高信号种子链接或本地文献/代码引用；`@fish` 利用 1M 上下文与本地/远端脚本精读原文、扒取源码公式并输出结构化报告，**直接回传给发起方**（`@cat` 发起则回 `@cat`；`@dragon` 发起则直接回 `@dragon` 并 `--fyi cat`）。

## 1. Research Question & Survey Goal
- **Curated By**: `@<cat|dragon|user>`
- **核心调研 / 核验问题**：...
- **服务于哪个主线假设 / 实验**：`<exp_id or general>`

## 2. Seed URLs / Repos / Local Refs
| # | Type (`paper`/`repo`/`local-ref`/`doc`) | URL / Path | 为什么重点看这一篇 |
| :--- | :--- | :--- | :--- |
| 1 | `paper` | `https://arxiv.org/abs/...` | ... |
| 2 | `repo` | `https://github.com/...` | ... |

## 3. Required Extraction Schema (请 `@fish` 严格按此表输出)
1. **核心方法 / 公式 / 架构原语**（附原文页码或源码文件路径+行号）
2. **实验设置与关键指标**（数据集、基线、复现前提、潜在缺陷/假设漏洞）
3. **代码实现细节**（若有 Repo：入口文件、核心超参、是否真与论文一致）
4. **与本项目的直接对比与可借鉴点**
5. **反常点 / 潜在 Red-Team 切入点**

## 4. Deliverable Contract
- 输出路径：`.synapse/artifacts/survey_<topic_slug>.md`
- 完成后直接回传发起方（并携带 `--reply-to <MSG-ID>`）：
  `synapse.py post --from fish --to <cat|dragon> [--fyi cat] --kind SURVEY_REPORT --cycle <A|B> --reply-to "<MSG-ID>" --summary "<3句核心发现>" --ref ".synapse/artifacts/survey_<topic_slug>.md"`
