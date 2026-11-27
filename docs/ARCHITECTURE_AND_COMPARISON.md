# Herdr + Synapse v2 系统底层逻辑梳理与主流范式全景对比

> **对标对象**：`Orchestrator` · `Super Agent (SA)` · `GrokBot (xAI)` · `Dots (OpenAI)` · `Agent Swarm`  
> **核心目标**：从第一性原理彻底理清 `Herdr + Synapse v2` 为什么长成现在这个样子、每一层解决什么不可替代的矛盾，以及它在 2026 年多智能体生态中的精确生态位。

---

## 一、第一性原理：`Herdr + Synapse v2` 的完整系统逻辑

很多开发者做多智能体时容易陷入“为了多 Agent 而多 Agent”。`Herdr + Synapse v2` 的架构并不是凭空拼凑的，而是由 **ML/AI 科研场景的 4 个刚性物理与认知约束** 反向推导出来的：

1. **证伪优先而非“跑通就行”（三权分立约束）**  
   软件工程只需“功能通过单测”；但机器学习科研最致命的风险是**数据泄漏、指标口径漂移、隐性作弊、模型自圆其说**。让同一个模型“既写实验代码、又审自己有没有作弊、又写论文吹结果”存在天然的**同源盲区**。  
   -> 因此必须按**跨模型家族三权分立**：`@cat`（Gemini，意图编译与论文） · `@dragon`（GPT，红队挑刺与 Commit-SHA 审计） · `@fish`（DeepSeek，高吞吐编码与实验执行）。
2. **高认知阻抗（“人话”到“DS/DSH 硬契约”的编译鸿沟）**  
   人类 PI 的科研输入往往是发散直觉与方向调整；而高吞吐执行型 Harness（DSH + DeepSeek）在需求留白处极易偷懒抄近道。直接手写超长协议和 DSH 交互门槛极高。  
   -> 因此 `@cat` 的本质不是传话筒，而是 **Research Intent Compiler（四阶意图编译器）**，对上输出 `<=25` 行中文决策卡，对下编译出可机检的 **6 段式硬契约 Spec**。
3. **控制面稳定 vs. 算力面易变（本地主权与 AutoDL 热切换约束）**  
   科研工位机（如无卡 Windows 主机）承载大脑、代码版本、审计证据与论文；重 GPU 训练跑在按小时租用、随时可能换卡/换机的 AutoDL 远端服务器上。  
   -> 因此通过 **`dsh-remote` + 稳定本地镜像工作区 + `machine_profile.json` + `remote_epoch`**，把“物理算力在哪台机子上”从工作流逻辑中彻底剥离。
4. **长周期防漂移与证据链刚性（不可变审计约束）**  
   科研往往横跨数周、数十轮消融。若全靠聊天记录维持纪律，必然出现消息竞态、上下文滚雪球退化、引用未验证数据。  
   -> 因此用 **代码层强校验状态机（`core/fsm.py`）+ 常驻异步路由（`synapse_daemon.py`）+ Manifest 哈希证据链 + Milestone 上下文换页（`PROJECT_STATE.md`）**，把软规范变成硬护栏。

---

### 1.1 系统四平面全景架构图

```mermaid
flowchart TD
    subgraph P1["平面 1: 意图编译与人机决策面 (Cognitive & Compiler Plane)"]
        PI["User (人类 PI)<br/>直觉 / 方向 / 高杠杆 Gate 拍板"]
        CAT["@cat (Gemini + Agy)<br/>Research Intent Compiler<br/>INTAKE → Proposal IR → 6段Spec → 1页决策卡"]
        BRIDGE["外部独立对话 A<br/>(A+B 动态打通: CONTEXT_BRIDGE)"]
    end

    subgraph P2["平面 2: 代码态控制平面 (Synapse Control Plane — OS Kernel)"]
        CLI["synapse.py<br/>强类型信封 + 代码级 Gate 拦截 + 单写权裁决"]
        DAEMON["synapse_daemon.py (常驻守护)<br/>P0/P1/P2 优先级路由 · RateLimit 冷却延迟 · 租约回收"]
        FSM[("Evidence & State Store (.synapse/)<br/>BOARD.md · manifests/*.yaml · PROJECT_STATE.md")]
    end

    subgraph P3["平面 3: 异构 Harness 执行与审计面 (Herdr + Local Mirror)"]
        DRAGON["@dragon (GPT + Codex)<br/>audit/dragon-review worktree<br/>红队+钢人 / Commit-SHA 静态与产物审计"]
        FISH["@fish (fish_pane.py + DSH headless)<br/>稳定本地镜像工作区 (路径恒定)<br/>NDJSON 泡泡 + 远端心跳 Watchdog"]
        EXT["@ext_* (可选动态注册专家 Pane)<br/>register-agent 临时联邦扩展"]
    end

    subgraph P4["平面 4: 可切换物理算力面 (Switchable Compute Plane)"]
        AUTODL["AutoDL 远端 GPU 节点 (经由 dsh-remote)<br/>支持 switch-remote 热切换 & remote_epoch 递增"]
    end

    PI <-->|"口语需求 / 1页中文决策卡"| CAT
    BRIDGE -->|"5段式 Bridge Packet"| CLI
    CAT <--> CLI
    DRAGON <--> CLI
    FISH <--> CLI
    DRAGON -.->|"v2.3 直连支撑: T0/T1 证伪实验 & SURVEY_DISPATCH"| FISH
    EXT <--> CLI
    CLI <--> FSM
    FSM <--> DAEMON
    DAEMON -->|"idle-gated prompt"| CAT
    DAEMON -->|"idle-gated + cooldown"| DRAGON
    DAEMON -->|"dynamic peer routing"| EXT
    FISH <-->|"dsh-remote (.dsh-remote-meta.json)<br/>远程执行 + 轻产物同步回本地镜像"| AUTODL
```

### 1.2 一项 T2 科研任务的确定性闭环时序

```mermaid
sequenceDiagram
    actor PI as User (PI)
    participant Cat as @cat (Gemini/Agy)
    participant Syn as Synapse v2 Kernel (FSM + Daemon)
    participant Dra as @dragon (GPT/Codex)
    participant Fish as @fish (DS/DSH + dsh-remote)
    participant GPU as AutoDL GPU

    PI->>Cat: 提出模糊科研想法 / 方向调整
    Cat->>Syn: post(PROPOSAL_REVIEW, 5槽 Proposal IR)
    Syn->>Dra: 按优先级投递 (若限流则自动延迟)
    Dra->>Syn: post(REVIEW_RETURN, Red-Team + Steelman)
    Syn->>Cat: 投递评审结果
    Cat->>PI: 输出 <=25行 中文 PI 决策卡 (GATE_REQUEST)
    PI->>Syn: gate-approve (写入 DECISIONS.md & gate_approved=true)

    Cat->>Syn: post(SPEC_DISPATCH, 6段式硬契约 Spec)
    Note over Syn: 代码校验: 仅@cat可发 + gate=true + 6段齐全
    Syn->>Fish: 入队 fish.jsonl (按 exp+remote_epoch 隔离会话)
    Fish->>GPU: Phase A 假证伪 Smoke + 预热计时基准
    GPU-->>Fish: smoke.json (strict JSON)
    Fish->>GPU: Phase B 独占租约后台训练 (定期写 status.json)
    Note over Fish: 若心跳超时或 AutoDL 切换，Watchdog 立刻 P0 告警 @cat
    GPU-->>Fish: 同步 metrics.json/图表回本地镜像 + validator rc=0
    Fish->>Syn: manifest(metrics_sha256, validator_rc=0) + AUDIT_HANDOFF
    Note over Syn: 代码校验: commit + hash + validator_rc==0 才放行
    Syn->>Dra: 投递 Commit-SHA 审计单

    Dra->>Syn: post(AUDIT_VERDICT, to=cat, fyi=fish)
    Note over Syn: 强制单写权: @fish 仅只读 FYI，绝不抢跑撞车
    alt NEEDS_REVISION
        Cat->>Syn: 整合修订意见 → 发单一 rev+1 SPEC_DISPATCH 给 @fish
    else LGTM
        Cat->>Syn: 更新 paper/ 与 PROJECT_STATE.md → LOOP_C_CLOSE
        Cat->>PI: 汇报已验证结论（可安全换页开启下一里程碑）
    end
```

---

## 二、全景横向对比：与 Orchestrator / SA / GrokBot / Dots / Swarm 的区别与联系

在对比之前，先厘清这六个名字其实代表了 **“三类架构模式 + 两类云端产品平台 + 一套混合研究 OS”**：

* **三类经典架构模式**：
  1. **`Super Agent (SA)`**：早期指单模型挂载海量工具的“大单体”；2025–2026 演化为**对外统一、主动触发、对内 Router–Worker 解耦**的入口范式（如 DeepSeek 的 `dsh-superagent`）。
  2. **`Orchestrator`**：中心化层级编排模式（Supervisor/Router 拆解任务、分发 Worker、汇聚校验，如 LangGraph、Gas Town Mayor、`herdr-orch`）。
  3. **`Agent Swarm`**：去中心化 Peer-to-Peer 蜂群模式（各节点自主决定 Handoff 或通过共享看板/收件箱平等协作，如 OpenAI Swarm、Claude Code Agent Teams、Antigravity Swarm）。
* **两类 2026 云端常驻 Agent 产品平台**：
  4. **`GrokBot (xAI)`**：持久化云端虚拟计算机 + 命名 Bot 花名册（Chief of Staff 层级委派子 Bot）+ Routines/Skills + 底层 Grok 4.20 推理期内部多智能体委员会。
  5. **`Dots (OpenAI)`**：24/7 云端常驻个人异步 Agent（GPT-6 Astra/Terra + 独立云电脑与浏览器 + 4,000+ App 插件生态），核心面向跨应用后台工作流、信息监控与日常/办公自动化。
* **你的系统**：
  6. **`Herdr + Synapse v2`**：**本地主权 + 跨 Harness 异构混搭 + 代码强校验 FSM + 科研三权分立的“混合型研究操作系统（Hybrid Research OS）”**。

### 2.1 十维核心对比矩阵

| 对比维度 | **Super Agent (SA)** | **Orchestrator (经典编排器)** | **Agent Swarm (蜂群)** | **GrokBot (xAI)** | **Dots (OpenAI)** | **Herdr + Synapse v2 (你的系统)** |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **核心隐喻** | 一站式全能员工 / 主动门面 | 工厂总调度 + 流水线工位 | 自组织平等专家群 / 接力队 | 云端常驻 AI 团队花名册 | 24/7 个人云端异步分身 | **本地主权科研操作系统 (Research OS)** |
| **控制平面与拓扑** | 单脑循环（或轻 Router + Worker） | 中心化层级树 / DAG | 去中心化 Peer Handoff / 共享看板 | 云端主 Bot（Chief of Staff）委派子 Bot | 独立常驻个人 Dot（多 Dot 协同） | **混合拓扑**：核心主链走代码强校验 FSM，外围支持动态联邦与 A+B Bridge |
| **模型与 Harness 异构性** | 通常单厂商单 Harness | 多为单 SDK 异模型，难跨 CLI Harness | 多为同 Harness 内平等实例 | xAI 闭源全家桶（Grok 体系） | OpenAI 闭源全家桶（GPT-6 体系） | **极强跨家族异构**：Gemini (`agy`) + GPT (`codex`) + DeepSeek (`dsh`) 各自跑原生最强 Harness |
| **算力与运行环境** | 本地或单云容器 | 代码运行宿主 / 云 API | 共享工作区或隔离 Worktree | xAI 托管云端 VM（含浏览器/终端） | OpenAI 托管云电脑 + 4,000+ 插件 | **控制/算力分离**：本地稳定控制面与镜像 + `dsh-remote` 热切换 AutoDL 重卡 GPU |
| **防幻觉与审计机制** | 弱（自说自话，易工具过载） | 中（靠 Prompt 评审节点） | 弱~中（易互相捧臭脚或无限循环） | 推理期内部多智能体辩论（黑盒） | 后台监控 + 人类最终确认 | **极强（科研级白盒）**：跨家族红队 + Commit-SHA 不可变审计 + `metrics_sha256` + 只读 Validator |
| **纪律约束方式** | 软 Prompt | 图结构 + Prompt | 软 Prompt / 约定 | 平台内置 Routines & Guardrails | 平台内置权限 & App 审批 | **代码层强校验（Code-Enforced Gates）**：缺 Gate/Spec/Hash 直接在 CLI 拦截 |
| **上下文与长周期记忆** | 单上下文易膨胀退化 | 按节点隔离，汇总易失真 | 共享消息流易噪音爆炸 | 平台托管长期记忆与 Skills | 平台托管个人长期上下文 | **三层 OS 换页**：`@fish` 按 `(exp, epoch)` 隔离；`@cat/@dragon` 按 Loop C 刷新 `PROJECT_STATE.md` 换页 |
| **A+B 外部对话动态打通** | 难（需手动复制粘贴） | 难（早绑定静态图） | 中（支持动态加人，但易污染） | 封闭平台内共享，难接外部 CLI | 封闭平台内跨插件，难接本地仓库 | **原生支持**：5 段式 `CONTEXT_BRIDGE` 归约注入 + `register-agent` 动态挂载 |
| **运维与上手门槛** | 极低 | 中 | 低~中 | 极低（SaaS 开箱即用） | 极低（SaaS 开箱即用） | 中（需配置本地 Herdr + `dsh-remote`；但 v2 已通过 `machine_profile` 与脚本大幅降低） |
| **最擅长场景** | 线性小任务（<15 工具） | 结构化企业数据/研发流水线 | 开放式并行探索、多角度头脑风暴 | 24/7 社媒/信息流/云端通用自动化 | 跨 4,000+ App 办公、日程、后台调研 | **高严谨度、重 GPU、长周期、需发顶会论文的 ML/AI 算法科研** |

---

## 三、深度架构对照：v2 从各方“吸收了什么”，又“刻意拒绝了什么”？

### 1. 对比 `Super Agent (SA)`
* **吸收了**：SA 最迷人的交互体验——**对人类只有“一个统一入口”（总管猫 `@cat`）**，屏蔽掉底层 DS/DSH 的语法、配置与工程噪音。
* **拒绝了**：单体 SA“一个大脑同时管工具、写代码、做评判”的结构缺陷——当工具和上下文膨胀时，单体模型极易产生隐性作弊；v2 强制把执行器（`@fish`）与审计官（`@dragon`）物理切开。

### 2. 对比 `Orchestrator`
* **吸收了**：层级控制平面的**确定性、可追溯性与单指令源（Single Command Authority）**，并把它进一步硬化为 `synapse.py` + `synapse_daemon.py` 的代码级状态机与配额调度器。
* **拒绝了**：传统编排框架强行要求所有 Agent 都在同一套 Python SDK 里调 API 的做法——v2 选择以 **Herdr（PTY 底座）+ 文件信封总线** 作为元编排层（Meta-Harness），保留 `agy`、`codex`、`dsh` 各自原生 Harness 的全部能力。

### 3. 对比 `GrokBot` 与 `OpenAI Dots`
* **承认它们的降维优势**：GrokBot 和 Dots 都是 2026 年的**云端常驻个人劳动力平台**。对于“帮我每天盯 arXiv/Twitter、整理 Slack/邮件、跑轻量网页调研”这类跨 SaaS 的 24/7 后台任务，它们免部署、免操心，远胜任何本地脚本。
* **看清你的核心护城河（为什么 Dots / GrokBot 替代不了 v2）**：
  1. **重 GPU 算力经济学与可控性**：ML 科研需要随时把代码甩到便宜、高显存的 AutoDL 甚至实验室集群上跑数小时确定性训练，而 Dots/GrokBot 的自带云电脑并非面向重 CUDA 科研；
  2. **跨厂商模型防盲区**：Dots 锁定 OpenAI，GrokBot 锁定 xAI；而你的 v2 可以让 **Gemini 构思与写作 + GPT 红队审计 + DeepSeek 高吞吐写代码跑实验**；
  3. **学术可复现主权（White-box Provenance）**：顶会投稿需要 Git Commit SHA、环境锁、逐字节对账的 `metrics_sha256` 和完全留在本地磁盘上的论文与数据主权。

### 4. 对比 `Agent Swarm`
* **吸收了**：Swarm 的**动态联邦弹性**——v2 提供了 `synapse.py register-agent`（随时挂入第 4/5 个专家 Pane）与 `synapse.py bridge`（随时把外部独立探索的对话 A 归约并入对话 B）。
* **刻意拒绝了**：纯 Swarm 在主实验链上的“自由去中心化 Handoff”——科研实验试错昂贵，主链必须用 FSM 强门禁锁死，**只把 Swarm 式的自由探索留给外围，成果经 `CONTEXT_BRIDGE` 归约后再进入严肃主链**。

---

## 四、选型决策指南：什么时候该用哪一种？

| 你此刻面对的科研子任务 | 最优范式 / 工具 | 理由 |
| :--- | :--- | :--- |
| **每天自动跟踪 arXiv 新论文、刷 X/GitHub 动态、收发邮件与日程提醒** | **OpenAI Dots / GrokBot** | 24/7 云端常驻 + 4,000+ 插件/社媒原生集成，零本地运维 |
| **发散期：同时从 5 个不同学科角度查文献、头脑风暴多个无关 Idea** | **Agent Swarm**（或独立开多个对话 A1/A2，最后用 `CONTEXT_BRIDGE` 并入） | 并行无依赖、低风险，不需要重 FSM 审批 |
| **一次性小脚本、改个画图配色、查一段报错** | **单一 Super Agent / `T0` 快通道** | 10 分钟内闭环，强上三智能体评审反而增加延迟 |
| **核心算法研究闭环（Idea 证伪 → AutoDL 重实验 → 独立防作弊审计 → 顶会论文写作）** | **`Herdr + Synapse v2`** | 唯一同时满足**跨家族对抗审计 + AutoDL 可切换重算力 + 代码级证据链 + 本地主权**的架构 |

---

## 五、系统吞吐规律：Research Roofline、v2.2 人机共探与卸载机制

整个系统的真实效率瓶颈可以用一条升级后的 **Research Roofline + Co-Exploration 方程** 概括：

$$T_{\mathrm{HERDR}} \approx \min\left(T_{\mathrm{GPT}},\; T_{\mathrm{Gemini}},\; T_{\mathrm{Idea}}\right), \qquad T_{\mathrm{Idea}} = f\left(T_{\mathrm{Human}},\; T_{\mathrm{Cat}},\; \mathrm{Cov}(H, A)\right)$$

其中 v2.2 最关键的跃迁在于：**不再把 $T_{\mathrm{Idea}}$ 视作人类单打独斗的孤立瓶颈**，而是把 `User + @cat` 共同构建为核心开放式探索单元，通过**降低过早共识锁定、提升人机搜索方向正交度**来遵循最高原则：
$$\boxed{\text{Maximize Search-Space Coverage Before Optimizing Solution Quality}}$$

围绕这条规律，v2.1/v2.2 落地了 **三类核心调度与认知机制**：

1. **Loop-0 连续探索空间（软认知护栏，零量化硬门禁）vs. 龙鱼严谨边界（硬门禁）**：
   - **拒绝量化探索空间**：硬门槛本质上是对连续搜索空间的粗暴量化。因此 Loop-0 的延迟收敛、5 类搜索视角切换与建设性分歧保留全部作为 **`User + @cat` 的自然对话习惯与可选影子地图（只发非阻断 `advisories`，永不拦截）**；
   - **严谨性由 `@dragon` + `@fish` 把关**：`@fish` 通过三层 `OBSERVATION_FEED`（`[OBSERVATION]`/`[INTERPRETATION]`/`[OPEN QUESTIONS]`）提供未加工素材；`synapse.py verify`（零仪式感一键命令）把原始 Idea、保留分歧、原始证据与同族等价性检查集无锚定直发 `@dragon`（`INDEPENDENT_VERIFY`），由龙小姐独立重建推导与识别“表面不同、实质等价”，进入 Loop B/C 后再由代码硬门禁锁死 Commit-SHA、哈希证据链与 GPU 租约。
2. **检索–精读与支撑实验直连解耦（`SURVEY_DISPATCH` / `probe` — 抬高 $T_{\mathrm{Gemini}}$ 并消除中转）**：
   - **`@cat`（Gemini）与 `@dragon`（GPT）均可直派 `@fish`**：`@cat` 做 L1 检索并派发 `SURVEY_DISPATCH`，`@dragon` 在 Loop A/B 审查遇到文献核对、源码实测或 `T0/T1` 证伪/审计复现需求时，亦直接通过 `synapse.py survey` / `synapse.py probe` 直派 `@fish`（`--fyi cat` 只记账不中转）；
   - **`@fish`（DeepSeek + DSH）直回原发起方**：利用高吞吐配额 + 1M 上下文 + AutoDL GPU 跑完后携带 `--reply-to <MSG-ID>` 直接回传 `@cat` 或 `@dragon`，彻底消除 `@cat` 传话筒开销，同时守住 `T2` 论文实验的 PI 门禁与 `@dragon` 独立签发权。
3. **投机科研探索（`SPECULATIVE` Backfill — 用过剩 $T_{\mathrm{Fish}}$ 反哺 $T_{\mathrm{Idea}}$）**：
   - 借鉴 SLURM Backfill 与 CPU 分支预测思想：仅当 `@fish` 主线队列与 GPU 租约全空闲时，`synapse_daemon` 自动弹出 1 个只读探针喂给 `@fish`（代码层屏蔽 `@dragon`），产出 4 段式 `IDEA_CATALYST` 卡片自动回流给 `User + @cat`。

---

### 一句话定义 `Herdr + Synapse v2`
> **`Herdr + Synapse v2` 是一套面向可复现机器学习科研的“混合型研究操作系统（Hybrid Research OS）”**：对上具备 **Super Agent** 的单一意图编译入口（总管猫），中层以代码强校验 **Orchestrator FSM** 保障科研证据链与单写权，底层通过 **Herdr + `dsh-remote`** 统合跨家族异构 Harness（Gemini + GPT + DeepSeek）并解耦可切换 AutoDL 算力，同时以 **`CONTEXT_BRIDGE` + 动态注册表** 保留 **Swarm** 式的非线性探索弹性。
