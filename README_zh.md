# Fresh Context

[English](README.md) | 中文

面向 **Claude Code**、**GitHub Copilot CLI** 与 **OpenAI Codex CLI** 的上下文重启与批判性自审查插件。

核心思想：**保留工作区成果与外部证据，清空 Agent 的对话上下文，通过两次相对独立的探索减少早期错误假设带来的干扰。**

---

## 评测效果（FAIBench）

在 [**FAIBench**](https://arxiv.org/abs/2609.10226)（DeepSeek Flash，A100 80GB）上的实测结果：

| 机制改进 | 题数 | 修改前 | 修改后 | 提升 |
| :--- | :---: | ---: | ---: | ---: |
| `compact` 改为 `clear`（保留工作区记录，清空上下文） | 4 | 63.78 | 66.16 | **+2.37** |
| `clear` 后引入批判性审查 Prompt | 8 | 69.28 | 72.65 | **+3.37** |

典型任务（SSD 算子优化）由 `compact` 切换为 `clear` 后，第二轮独立排查出残留的重复计算与 CPU 启动开销，加速比从 `377.5×` 提升至 `2587×`，最终得分从 **48.23** 提升至 **63.96（+15.73）**。

---

## 工作流程

长时间执行任务时，Agent 容易被早期的错误推断带着走，或者因为一次实验报错就过早放弃正确方向；即使触发上下文压缩，错误结论也可能保留在摘要里继续影响后续判断。

触发插件后，按固定两轮执行（全程仅重启一次上下文）：

```text
用户输入: /fresh <task>（Codex 中输入 $fresh <task>）
   │
   ▼
Round 1：正常探索与执行
  • 记录启动前的 Git 快照（不改动当前未提交代码）
  • 在项目根目录维护三份文件：
      - ./task.md  ：完整保存原始任务与约束
      - ./draft.md ：记录问题分析、候选假设、探索方向和预期方案
      - ./log.md   ：记录实际操作、实验结果、代码修改及排除候选方向的客观依据
   │
   ▼ Round 1 完成 → Stop Hook 自动关闭旧会话，以完整权限启动全新会话并重新提交原始任务
Round 2：全新上下文独立执行与批判性自审查
  • 在全新会话中默认以完整权限重新接收原始任务
  • 先只看 ./task.md 和源码/代码改动，独立理解问题（避免先看 draft.md 被带偏）
  • 再带批判性思维审视 ./log.md 和 ./draft.md，重跑验证，可继续完善、修复或推翻第一轮方案并重做
  • 完成后正常结束，自动将根目录三份文件移入 .fresh-archive/
```

---

## 安装与使用

### 环境要求
- macOS / Linux，Python `>= 3.9`（仅使用标准库）
- Claude Code（`claude`）、GitHub Copilot CLI（`copilot`）或 OpenAI Codex CLI（`codex`）

### 1. 安装插件

```bash
# Claude Code
claude plugin install fresh --marketplace Lum1104/fresh-context

# GitHub Copilot CLI
copilot plugin install Lum1104/fresh-context

# OpenAI Codex CLI（首次打开 codex 时按提示信任插件 Hook）
codex plugin marketplace add Lum1104/fresh-context
codex plugin add fresh@fresh-context
```

### 2. 日常使用

平时怎么启动 `claude`、`copilot` 或 `codex` 还怎么启动，进入会话后输入：

```text
# Claude Code / Copilot CLI
/fresh 排查并修复连接池在高并发超时下的连接泄漏问题

# Codex CLI
$fresh 排查并修复连接池在高并发超时下的连接泄漏问题
```

- **首次运行自动配置**：第一次触发时，若检测到终端尚未配置外层接力函数，Agent 会自动向 `~/.zshrc`（或 `~/.bashrc`）写入 `claude` / `copilot` / `codex` 包装函数，提示你重开一次终端生效。
- **后续无感运行**：之后每次直接运行 `claude`、`copilot` 或 `codex` 并触发任务，第一轮结束后会自动清空上下文并拉起第二轮审查。

### 3. 卸载

```bash
# Claude Code
claude plugin uninstall fresh

# GitHub Copilot CLI
copilot plugin uninstall fresh

# OpenAI Codex CLI
codex plugin remove fresh@fresh-context
codex plugin marketplace remove fresh-context
```

从所有 CLI 卸载插件后，`~/.zshrc`（或 `~/.bashrc`）中的包装函数与 `~/.fresh-context` 目录会自动一并清理。

---

## 文件与命令说明

### 根目录三文件

| 文件 | 作用 |
| :--- | :--- |
| `./task.md` | 保存用户原始任务及后续补充约束（只追加、不篡改原始描述） |
| `./draft.md` | 记录问题分析、候选假设、探索方向和预期解决方案 |
| `./log.md` | 记录执行命令、实验输出、代码修改，以及排除候选方向的具体实验依据 |

- 若项目根目录原本已有用户自己的 `task.md` / `draft.md` / `log.md`，启动前会自动备份，第二轮归档结束后自动恢复。
- `.fresh-archive/` 会自动加入 `.git/info/exclude`，不会污染 `git status` 或 `.gitignore`。

### 辅助命令

- `/fresh:clean`（Codex 中为 `$clean`）：随时中止当前流程，将根目录三份文件移入 `.fresh-archive/` 并重置状态。
- `python3 -B ~/.fresh-context/scripts/fresh_supervisor.py status`：查看当前目录的运行状态。

---

## 目录结构

```text
fresh-context/
├── .claude-plugin/             # 插件与市场清单（兼容 Claude / Copilot / Codex）
├── hooks/hooks.json            # UserPromptSubmit 与 Stop 钩子注册
├── scripts/
│   ├── fresh_supervisor.py     # 原生终端会话接力监督器
│   ├── fresh_engine.py         # 状态机、三文件校验、Git 基线对比/回滚与归档
│   └── shell_setup.py          # 终端包装函数检测、安装/卸载与插件发现
├── skills/
│   ├── fresh/                  # /fresh 与 $fresh 主协议及文件模板参考
│   └── clean/                  # /fresh:clean 与 $clean 清理归档技能
└── tests/                      # 状态机、Git 回滚、终端安装与跨进程接力测试
```

## 运行测试

```bash
python3 -B -m unittest discover -s tests -v
```

## 致谢

感谢 [Shiwei Liu](https://shiweiliuiiiiiii.github.io/)、[Wanqi Yang](https://superone77.github.io/) 和 [Mei Xie](https://github.com/xiemeimeiaaa)。
