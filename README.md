# iterm-agents

**简体中文** · [English](README.en.md)

在 iTerm2 侧栏里查看哪些编程智能体还在工作、哪些刚完成一轮任务。点击会话就能跳到对应窗格。保存窗口布局后，下次可以只打开需要的分组。

[快速开始](#快速开始) · [使用面板](#使用面板) · [保存与恢复布局](#保存与恢复布局) · [常见问题](#常见问题)

![iTerm2 窗口左侧有四个终端窗格，右侧的 Agents 面板按仓库列出各会话的状态](docs/iterm-window.png)

## 快速开始

需要 macOS、[iTerm2](https://iterm2.com/) 和 Git。请先安装并登录至少一款支持的命令行工具。

**支持的命令行工具** · Claude Code、Codex、Cursor Agent、Devin CLI、Kimi Code、Qoder CN CLI 和 Antigravity CLI

### 1. 配置 iTerm2

- 按 `Cmd+,` 打开设置，在 **General → Magic** 中勾选 **Enable Python API**。
- 选择 **iTerm2 → Install Shell Integration**，按提示完成安装。按 `Cmd+T` 新开一个标签页，方便面板读取仓库和分支信息。

### 2. 运行安装脚本

在新标签页中执行以下命令。

```bash
curl -fsSL https://raw.githubusercontent.com/faithk7/iterm-agents/main/install.sh | bash
```

[安装脚本](install.sh) 会自动配置 uv、Python 和依赖，将程序装到 `~/.local/share/iterm-agents`，并设置随 iTerm2 启动。安装过程无需 Homebrew 或 `sudo`。

### 3. 查看第一个会话

按 `Cmd+Q` 退出 iTerm2，再重新打开。每个窗口右侧都会出现 **Agents** 面板。如果面板隐藏了，选择 **View → Show Toolbelt**。

进入项目目录，运行 `codex` 或 `claude` 等命令，发送一条提示。观察会话状态从 **running** 变为 **done**。点击卡片即可跳到对应窗格，同时清除完成标记。

## 使用面板

每个面板只列出当前窗口所有标签页中的窗格。搜索、状态统计、分组操作和全部标为已读都只针对当前窗口。把标签页移到另一个窗口后，会话卡片会在下次扫描时跟着移过去。

| 状态 | 含义 |
| --- | --- |
| `running` | 智能体正在处理当前任务。 |
| `done` | 本轮已结束。请到窗格中查看输出，确认任务是否成功。 |
| `idle` | 监控程序当前未检测到任务在运行。 |

右键点击卡片，选择 **Label…** 添加临时标签。想留在当前窗格时，选择 **Mark as read** 即可清除完成标记。

### 查找会话

按 `Cmd+Shift+M` 打开当前窗口的面板并聚焦搜索框。可以输入会话名、仓库名、分支、路径、分组名或智能体名称。

| 快捷键 | 操作 |
| --- | --- |
| `↑` / `↓` | 在搜索结果中选择会话 |
| `Enter` | 跳到选中的窗格 |
| `Shift+F10` | 打开选中会话或当前分组标题的菜单 |
| 按住 `Cmd`、`Ctrl` 或 `Shift` 点击 | 多选卡片，批量操作 |
| `Esc` | 关闭菜单，或清除选择并返回搜索框 |

### 按仓库整理会话

同一仓库的 Git worktree 会归到主仓库下。右键点击一张卡片，选择 **Add to group… → New group…**，给分组取名。把同一仓库的其他卡片拖到分组标题中央，即可加入该组。

- 拖动卡片或分组标题可**调整侧栏顺序**，也可以在右键菜单里选择 **Move up** 或 **Move down**。
- 要**移动终端窗格**，按住 `Option`，将卡片拖到组内某个会话上。窗格会移到该会话所在的标签页。也可以右键选择 **Move to grouped tab…**。
- 多选后，右键点击任一选中的卡片即可**批量操作**。可以把同一仓库的会话加入分组，也可以批量移出分组或关闭会话。
- 点击组名可**折叠分组**，右键可改名或换颜色。选择 **Ungroup sessions…** 可解散分组并保留窗格。选择 **Close group…** 并确认后，会关闭组内的终端会话。

重启监控程序后，仍在运行的会话会保留分组和排列顺序。临时标签会在会话结束或监控程序重启时清除。

## 保存与恢复布局

### 保存一个或多个窗口

点击 **Save Layout** 可保存各窗口的标签页、分屏、工作目录、分组和当前选中的标签页与窗格。只有一个 iTerm2 窗口时，不显示窗口选择器。打开多个窗口时，默认只勾选当前窗口。可以勾选其他窗口或点击 **Select all windows**，将它们保存为一份布局。布局名称可选。

| 保存方式 | 恢复时会打开什么 |
| --- | --- |
| **Save layout only** | 在原工作目录打开终端。 |
| **Choose conversations** | 根据自动识别或手动粘贴的命令恢复选中的 Codex、agy、Claude Code 或 Devin 对话。 |
| **Exit & Save…** | 恢复布局和选中的空闲 Codex、agy 退出时保存的对话。 |

选择 **Exit & Save…** 后，先确认要退出的智能体。面板先保存布局。如果从前台 Codex 进程打开的文件名中识别到唯一的会话 ID，面板会在退出前保存它。面板只向输入框为空且可识别的空闲智能体逐个发送一次 `/exit`，必要时从退出输出中提取恢复命令或 Codex 的 `Session ID: <uuid>`。对于 Codex，面板会先确认前台进程未变且输入框中只有 `/exit`，再发送回车。如果上次尝试留下了 `/exit`，请先清空输入框再重试。终端窗格保持打开。面板会分别显示对话是否已保存、退出是否已确认。

如果缺少 ID，可以粘贴恢复命令，也可以将部分或全部输入框留空，然后点击 **Save layout**。留空的窗格会在保存的工作目录中打开普通终端。请安装 iTerm2 Shell Integration，以便自动启动对话并准确识别命令输出范围。

### 恢复整个布局、分组或单个窗格

1. 点击 **Resume** 选择布局，默认选中最近保存的一份。
2. 用 **Select all panes**、分组或单个窗格的复选框决定打开哪些窗格。展开分组即可查看对话。
3. 默认勾选 **Resume all**。取消某个窗格的 **Resume** 可只打开该终端，取消 **Resume all** 则只恢复布局。
4. 点击带对话数量的 **Resume** 按钮或 **Restore layout only**。

单窗口布局会在当前窗口的新标签页中打开。多窗口布局支持按窗口勾选，只要窗口内有选中的窗格，就会为它新建一个窗口。原有窗口和标签页会保留。默认恢复保存时的窗口大小和位置。如果显示器已断开，窗口会调整到可用屏幕内。取消勾选 **Restore window positions** 可使用 iTerm2 的默认布局。

点击 **Resume** 的面板会控制所有窗口的启动队列，按保存时的窗格顺序逐个启动对话。对于 Codex 和 agy，面板会核对恢复命令，等待智能体就绪。即使终端提示符被隐藏，也可以通过前台进程核对命令。点击 **Show** 查看当前窗格，**Pause** 在下一次启动前暂停，**Stop** 让剩余窗格保持在终端。若无法确认启动状态，检查窗格后可选 **Skip** 继续。面板不会自动重发命令，暂停五分钟后队列会停止。

## 常见问题

| 遇到的问题 | 处理方法 |
| --- | --- |
| 安装时提示找不到 Git | 运行 `xcode-select --install`，完成安装后重新运行安装脚本。 |
| 找不到面板 | 按 `Cmd+Shift+M`，检查是否已启用 Python API，再尝试[手动启动](#手动启动)。 |
| 面板空白或卡住 | 在**终端窗格内**右键点击，选择 **Reload Agents Panel**。 |
| 显示 **Updates paused** | 面板暂时显示上次获取的状态。如果监控程序持续无响应，请尝试[手动启动](#手动启动)。如提示 `already running`，请重新加载面板。 |
| 看不到仓库或分支 | 安装 [Shell Integration](https://iterm2.com/documentation-shell-integration.html)，新开标签页并进入 Git 仓库。 |
| 找不到智能体或状态有误 | 查看[支持的进程和检测方式](#检测原理)。 |
| 提示 `already running` | 监控程序已启动，按 `Cmd+Shift+M` 打开面板。 |

<details>
<summary>从终端重新加载面板</summary>

监控程序运行时，可以执行以下命令。从源码启动的用户可在仓库目录中运行 `uv run iterm-agents --reload-panel`。

```bash
"$HOME/.local/share/iterm-agents/venv/bin/iterm-agents" --reload-panel
```

当前可见的面板卡住超过一分钟时，监控程序会再次检查，确认后自动重建面板。重新加载会保留会话、分组、标签和完成标记，并恢复各窗口最近同步的搜索内容和折叠状态。关闭窗口或重启监控程序后，搜索内容和折叠状态会清除。

</details>

## 检测原理

监控程序在 Mac 上读取本地进程、Git 仓库信息和终端可见文本。面板服务只监听 `127.0.0.1`。检测范围限于本地 iTerm2 会话，暂不支持通过 SSH 运行的远程智能体或桌面应用。

如果 iTerm2 报告的前台进程是当前智能体，且[会话状态](https://iterm2.com/3.7/documentation-session-status.html)为 `working`，即使窗格太窄、活动提示显示不全，面板也能显示 **running**。监控程序还会检查子进程、系统电源断言和终端里的英文提示。命令行工具升级后，提示文字可能发生变化。

<details>
<summary>支持的进程和检测细节</summary>

| 智能体 | 可识别的进程 |
| --- | --- |
| Claude Code | `claude`、`claude/versions/<version>` 下的原生程序，或通过 Node 运行的 `@anthropic-ai/claude-code/cli.js` |
| Codex | `codex` |
| Cursor Agent | `cursor-agent`，或通过 `node` / `agent` 运行的 Cursor Agent `index.js` |
| Devin CLI | `devin` |
| Kimi Code | `kimi` 或 `kimi-code` |
| Qoder CN CLI | `qodercn`、`qoderclicn` 或带版本号的 `qoderclicn` 可执行文件 |
| Antigravity CLI | `agy` 或 `antigravity` |

对于 Claude Code，监控程序通过 `caffeinate` 子进程或匹配的前台 `working` 状态识别新任务。此后，如果界面仍显示加载动画，并带有计时器或中断提示，面板会继续显示 **running**。如果两个启动信号都没有出现，任务可能会漏检。

详见[进程检测](src/iterm_agents/detector.py)、[屏幕信号](src/iterm_agents/screen_signals.py)和[监控诊断](docs/architecture.md#measuring-changes)。

</details>

### 本地数据

监控程序在 `~/Library/Application Support/iterm-agents/` 中保存两个文件。

- `layout.json` 记录最近 30 份手动保存的布局，以及你选中的对话标识。
- `sidebar.json` 保存当前会话的自定义分组、组内成员和卡片顺序。

## 更新、启动与卸载

更新时，重新运行[安装脚本](#2-运行安装脚本)，然后退出并重新打开 iTerm2。自动启动脚本会按安装时记录的绝对路径查找程序。iTerm2 运行期间，如果监控程序意外退出，自动启动脚本会依次等待 1、3、10 秒，最多重试三次。重启会清除临时标签和完成标记，不会重放失败的点击操作。

### 手动启动

```bash
"$HOME/.local/share/iterm-agents/venv/bin/iterm-agents"
```

监控程序运行期间请保持此标签页打开，按 `Ctrl+C` 可停止。默认自动选择空闲端口，如需指定端口，在命令后加上 `--port 50123`。

<details>
<summary>关闭自动启动或卸载</summary>

要关闭自动启动，删除启动脚本后重启 iTerm2。

```bash
rm "$HOME/Library/Application Support/iTerm2/Scripts/AutoLaunch/iterm-agents.py"
```

要卸载默认安装的程序，还需停止监控程序并删除安装目录。如果安装时指定了 `--install-dir`，请将下面的路径替换为实际安装目录。

```bash
pkill -f 'bin/iterm-agents$'
rm -rf "$HOME/.local/share/iterm-agents"
```

以上操作会保留[本地数据](#本地数据)。

</details>

## 开发

配置好 iTerm2 后，安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，在 iTerm2 标签页中运行以下命令。

```bash
git clone https://github.com/faithk7/iterm-agents.git
cd iterm-agents
uv sync
uv run iterm-agents
```

修改 `src/` 后，重启监控程序即可加载新代码。同一时间只能运行一个实例。

<details>
<summary>从本地仓库安装并配置自动启动</summary>

- `bash install.sh --source .` 会从当前仓库安装一份副本，修改代码后需要重新安装。加上 `--no-autolaunch` 可跳过自动启动配置，`--force-autolaunch` 可替换现有启动脚本。运行 `bash install.sh --help` 查看全部选项。
- `uv run iterm-agents --install-autolaunch` 会让 iTerm2 直接从当前仓库启动程序。请保留仓库和 `.venv`。移动仓库后，重新创建虚拟环境，再运行 `uv run iterm-agents --install-autolaunch --force`。

</details>

### 运行检查

```bash
uv run pytest -q
uv run ruff check src/
uv run mypy src/
```

模块职责、数据流和性能检查方法见 [Python 架构说明](docs/architecture.md)。

---

本项目衍生自 [@mkusaka](https://github.com/mkusaka) 的 [it2ag](https://github.com/mkusaka/it2ag)。
[GPL-2.0 许可证](LICENSE) · [版权声明](NOTICE)
