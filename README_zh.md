# Fresh Context

[English](README.md) | 中文

> 给 Coding Agent 一次全新的上下文，去重新审视假设、验证已有工作并改进方案。
>
> 第一轮执行完成后，Fresh Context 会基于原始需求和当前工作区自动启动一个干净的新会话。Agent 先独立形成自己的理解，再核查前序结果，并可以在此基础上修正实现或直接更换方案。

支持 **Claude Code**（`claude`）、**GitHub Copilot CLI**（`copilot`）与 **OpenAI Codex CLI**（`codex`）。

在 [**FAIBench**](https://arxiv.org/abs/2609.10226) 实测中，清空上下文并引入第二轮独立审视使任务平均得分提升 **+3.37**，并在 SSD 算子优化任务上将加速比从 `377.5×` 推高至 **`2587×`**（得分 **+15.73**）—— [查看评测详情](#评测结果)。

---

## 为什么需要全新上下文

在复杂长任务中，Agent 很容易围绕最初的判断不断打补丁，或者因为一次实验报错就过早放弃原本可行的方向。CLI 自带的上下文压缩（`compact`）解决不了这个问题：早期的错误结论会留在摘要里，继续左右后续修改。

Fresh Context 在第一轮任务完成后安排一次重新思考的机会：代码改动与实验记录保留在磁盘上，对话上下文则彻底清空，让已有假设和实验结论在全新视角下接受再次检验。

---

## 工作流程

每次触发 `/fresh`（Codex 中为 `$fresh`）都按固定的**两轮执行、一次上下文重启**运行：

```text
/fresh <task>  （Codex 中输入 $fresh <task>）
   │
   ▼
1. 执行任务（Session 1）
   │  完成实现，记录无侵入的启动前 Git 快照，
   │  并将假设、执行命令与实验结果落盘记录。
   ▼
2. 重启上下文
   │  Stop Hook 关闭旧会话；终端监督器保留代码与记录，
   │  启动干净的 Session 2 并重新提交原始任务。
   ▼
3. 重新判断并继续执行（Session 2）
      先独立阅读需求与代码形成判断，再核查已有证据，
      修正实现细节或推翻原方案重做，最后完成验证。
```

- **执行任务**：第一轮正常解决问题，同时在工作区记录完整原始需求、候选假设、实际操作和实验输出。
- **重启上下文**：第一轮结束时自动关闭旧会话并启动全新会话，重新提交原始任务，保留当前代码改动与实验记录。
- **重新判断并继续执行**：第二轮会先看原始需求和源码/代码改动，形成独立判断后再去审视第一轮的分析记录。第二轮不只是做静态审查，而是**拥有重新决定解决方案并实际落地的空间**——它会亲自重跑验证，既可以顺着修补漏洞，也可以一键回滚到启动前基线并换用更好的方案。

---

## 快速开始

### 环境要求
- macOS / Linux，使用 Bash 或 Zsh，Python `>= 3.9`（仅依赖标准库）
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

### 2. 运行任务

按你平时的习惯启动 `claude`、`copilot` 或 `codex`，在任务前加上 `/fresh` 或 `$fresh`：

```text
# Claude Code / Copilot CLI
/fresh 排查并修复连接池在高并发超时下的连接泄漏问题

# Codex CLI
$fresh 排查并修复连接池在高并发超时下的连接泄漏问题
```

输入命令后会自动发生什么：
- **首次运行自动配置与重开终端**：第一次触发时，若当前终端尚未加载外层接力函数，插件会自动向 Shell 配置文件写入轻量的 `claude` / `copilot` / `codex` 包装函数，并提示你重新打开终端后再次执行命令。Zsh 设置了 `ZDOTDIR` 时使用 `$ZDOTDIR/.zshrc`，其余情况使用 `~/.zshrc`。Bash 使用 `~/.bashrc`；在 macOS 上，如果该文件不存在且已有 `~/.bash_profile`，则使用后者。
- **自动拉起第二轮与权限行为**：在已加载包装函数的终端中，第一轮完全沿用你启动 CLI 时的常规参数与审批交互；第一轮结束后，监督器会默认以完整执行权限（`--dangerously-skip-permissions` / `--allow-all` / `--dangerously-bypass-approvals-and-sandbox`）自动拉起第二轮新会话，确保第二轮能顺畅重跑测试、修改代码或回滚重做而无需中途卡在权限弹窗上，完成后自动归档记录文件。

---

## 评测结果

### 重新思考发现了什么（SSD 算子优化案例）

在典型的 GPU 算子优化任务（SSD）中，使用常规上下文压缩（`compact`）时，Agent 默认沿用了早期的实现边界，加速比停留在 **`377.5×`**（得分 **48.23**）。

切换为 Fresh Context（`clear` 清空上下文 + 第二轮独立审视）后，新会话在不被第一轮思路预设的前提下重新检查内核代码与性能证据，抓出了残留的**重复计算**与 **CPU 启动开销**并继续改进实现，将加速比推高至 **`2587×`**，最终得分从 **48.23** 提升至 **63.96（+15.73）**。

### FAIBench 评测数据

在 [**FAIBench**](https://arxiv.org/abs/2609.10226)（DeepSeek Flash，A100 80GB）上的对比结果：

| 机制改进 | 题数 | 修改前 | 修改后 | 提升 |
| :--- | :---: | ---: | ---: | ---: |
| `compact` 改为 `clear`（保留工作区记录，清空上下文） | 4 | 63.78 | 66.16 | **+2.37** |
| `clear` 后引入批判性重审 Prompt | 8 | 69.28 | 72.65 | **+3.37** |

**适用范围**：适合多步排障、性能优化及容易被早期试错带偏的复杂工程任务；日常简单的小改动直接正常对话即可，无需开启 `/fresh`。

---

## 工作区记录与控制命令

在 `/fresh` 运行期间，插件会在项目根目录维护三份文件，让客观证据跨会话保留，同时切断对话上下文里的主观惯性：

| 文件 | 用途 |
| :--- | :--- |
| `./task.md` | 完整保存用户原始需求及后续补充约束（只追加、不覆盖原始描述） |
| `./draft.md` | 记录问题分析、候选假设、探索计划与预期方案 |
| `./log.md` | 记录执行命令、实验输出、代码修改，以及排除某个方向的具体实验依据 |

### 归档、备份与 Git 安全

- **自动归档**：第二轮正常完成（或手动清理）后，根目录三份文件会自动移入 `.fresh-archive/`；该目录会自动写入 `.git/info/exclude`，不污染 `git status` 或 `.gitignore`。
- **已有文件保护**：若项目根目录原本就存在用户自己的 `task.md`、`draft.md` 或 `log.md`，启动前会自动备份，归档结束后自动原样恢复。
- **无侵入 Git 快照**：启动前记录 Git 基线快照而不改动你未提交的代码，方便第二轮精准对比本轮改动（`diff-baseline`）或仅将本轮改动回滚至基线（`restore-baseline --confirm`）。

### 控制命令

- `/fresh:clean`（Codex 中为 `$clean`）：随时中止当前流程，将根目录三份文件归档至 `.fresh-archive/` 并重置状态。
- `python3 -B ~/.fresh-context/scripts/fresh_supervisor.py status`：查看当前工作目录的 Fresh Context 运行状态。

---

## 卸载

```bash
# Claude Code
claude plugin uninstall fresh

# GitHub Copilot CLI
copilot plugin uninstall fresh

# OpenAI Codex CLI
codex plugin remove fresh@fresh-context
codex plugin marketplace remove fresh-context
```

从所有 CLI 卸载插件后，Shell 配置文件中的包装函数与 `~/.fresh-context` 目录会自动清理干净。

---

## 开发者说明

### 目录结构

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

### 运行测试

```bash
python3 -B -m unittest discover -s tests -v
```

## 致谢

感谢 [Shiwei Liu](https://shiweiliuiiiiiii.github.io/)、[Wanqi Yang](https://superone77.github.io/) 和 [Mei Xie](https://github.com/xiemeimeiaaa)。
