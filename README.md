# bilidown
批量下载哔哩哔哩视频和弹幕的工具

## 安装依赖

- 需要有 python 环境
- 如果没有安装 pip，自行搜索各个平台的安装方法

### 安装 yt-dlp

脚本依赖 yt-dlp 下载视频

```bash
pip install yt-dlp
```

### 安装 ffmpeg

yt-dlp 依赖 ffmpeg 将下载的视频和音频合并在一起

#### Linux/Ubuntu
```bash
sudo apt install ffmpeg
```
注意系统自带的 apt 源安装的 ffmpeg 版本可能过旧，对于某些视频可能没法处理。比如音频流是 FLAC 编码的视频。所以需要自己安装最新版本。

```bash
# 下载最新静态构建版本（访问 https://johnvansickle.com/ffmpeg/ 确认最新版本）
wget https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz

# 解压并进入目录
tar xvf ffmpeg-release-amd64-static.tar.xz
cd ffmpeg-*-static

# 将二进制文件复制到系统路径（覆盖旧版前建议备份）
sudo cp ffmpeg ffprobe /usr/local/bin/

# 验证版本
ffmpeg -version
```
#### Windows

[ffmpeg.exe 可执行文件下载地址](https://ffmpeg.org/download.html#build-windows)

将 ffmpeg.exe 添加进系统的环境变量 path 里

## 参数

```text
usage: bilidown [-h] [--version] [-o DIR] [-n PREFIX]
                [--all-parts | --parts SPEC] [-P N] [--no-video]
                [--no-danmaku] [--no-thumbnail]
                [-f FORMAT | -q {1080,360,480,720,8k,best,worst} | --audio-only]
                [--output-template TEMPLATE] [--dry-run]
                [-c FILE | --cookies-from-browser BROWSER[:PROFILE]]
                [--cookie-cache FILE] [--refresh-cookies] [--no-auto-cookies]
                URL|BV|AV [URL|BV|AV ...]
```

- `URL|BV|AV` 视频地址、BV 号或 av 号，可以一次传多个，也支持 `b23.tv` 短链
- `-o, --output` 指定下载的路径，如果不指定，则下载到当前 cd 的目录，支持 `~`
- `-n, --name-prefix` 下载的视频名字添加前缀
- `--all-parts` 下载全部分 P
- `--parts SPEC` 指定分 P，例如 `1-5,8`；优先于 URL 中的 `?p=` 和 `-P`
- `-P, --part` 单个分 P 序号，默认 1；如果地址中带有 `?p=2`，以地址中的为准
- `--no-video` 不下载视频，默认下载
- `--no-danmaku` 不下载弹幕，默认下载
- `--no-thumbnail` 不下载和嵌入视频封面，默认嵌入
- `-f, --format` yt-dlp 的格式选择，默认 `bestvideo+bestaudio/best`
- `-q, --quality` 画质快捷选项：`8k` `1080` `720` `480` `360` `best` `worst`
- `--audio-only` 只下载音频流
- `--output-template TEMPLATE` 自定义输出路径，默认 `{name}`
- `--dry-run, --list` 只列出将要下载的内容，不实际下载
- `-c, --cookies` 指定 cookie 文件；`auto` 使用上次路径/缓存，`cache` 只使用缓存
- `--cookies-from-browser` 从浏览器读取 cookie，例如 `chrome`、`edge`、`firefox`，成功后自动缓存
- `--cookie-cache FILE` cookie 缓存路径，默认 `~/.bilidown/cookies.txt`
- `--refresh-cookies` 重新读取浏览器、上次路径或缓存，并更新缓存
- `--no-auto-cookies` 不自动使用上次路径或缓存
- `-h, --help` 查看帮助
- `--version` 查看版本

### 输出模板字段

`--output-template` 默认是 `{name}`，也就是保持原来的文件名格式。可用字段：

- `{name}` 默认完整文件名（含前缀和分 P 后缀）
- `{title}` 视频标题（含前缀）
- `{prefix}` 文件名前缀
- `{uploader}` UP 主名字
- `{bvid}` BV 号
- `{aid}` av 号
- `{page}` 分 P 序号，例如 `2`
- `{p2}` 两位分 P 序号，例如 `02`
- `{part}` 分 P 标题

例如 `--output-template "{uploader}/{p2}-{part}"` 会按 UP 主建目录。

### Cookie 获取与缓存

推荐用法：

1. 第一次明确指定一次来源：
   - `-c /path/cookies.txt`
   - 或 `--cookies-from-browser firefox`
   - 或用扩展导出后通过 `-c` 指定一次
2. `-c` 指定的文件路径会记录到 `~/.bilidown/state.json`（只记录路径，不记录 cookie 内容）；浏览器读取成功后会缓存到 `~/.bilidown/cookies.txt`
3. 后续直接运行，会优先使用上次路径，其次使用缓存；两者都没有时按未配置处理，不扫描其他目录
4. 重新导出到同一路径后，运行 `--refresh-cookies` 即可更新缓存
5. 指定浏览器时，`--refresh-cookies` 会强制重新读取浏览器
6. 不会自动扫描 Downloads、桌面等目录；新文件需要用 `-c` 指定一次

常用命令：

```bash
# 第一次指定文件，脚本会记住这个路径
python3 bilidown.py BV14zyGzgEPd -c ~/Downloads/cookies.txt

# 重新导出到同一路径后，刷新缓存（不需要浏览器）
python3 bilidown.py BV14zyGzgEPd --refresh-cookies

# 第一次从浏览器读取并缓存
python3 bilidown.py BV14zyGzgEPd --cookies-from-browser firefox

# 强制刷新浏览器 cookie
python3 bilidown.py BV14zyGzgEPd --cookies-from-browser firefox --refresh-cookies

# 只使用缓存
python3 bilidown.py BV14zyGzgEPd -c cache

# 自动：上次路径 → 缓存（不扫描目录）
python3 bilidown.py BV14zyGzgEPd -c auto
```

脚本不会自动扫描 Downloads、桌面或其他目录。需要切换文件时，用 `-c` 指定一次，之后会自动记住。

指定 `--cookies-from-browser` 时只读取浏览器，不会静默回退到缓存；读取失败会直接报错。日常下载不带该参数，会使用上次路径或缓存。

脚本会检查 `SESSDATA` 是否过期。过期的导出文件仍可用于公开内容，但不会写入缓存，并会提示重新导出或刷新浏览器 cookie。

如果用浏览器扩展导出 cookie：

- 安装 [Get cookies.txt LOCALLY](https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc)
- 打开 [bilibili](https://www.bilibili.com/) 并确认已登录
- 点击扩展导出，保存到 `Downloads` 即可
- 第一次用 `-c` 指定导出文件，脚本会记住这个路径；之后直接运行即可

Chrome/Edge 在 Windows 上运行时通常会锁定 Cookie 数据库，首次读取需要关闭浏览器一次；Firefox 一般可以边开边读。一次成功读取后会立即缓存，后续下载时浏览器可以一直开着，不需要再关闭。

如果不想关闭 Chrome/Edge，可以用扩展导出一次 `cookies.txt`（导出时浏览器不需要关闭）。第一次用 `-c` 指定，脚本会记住这个路径，后续不再需要重新指定。

浏览器读取失败时，错误信息会区分“数据库被占用”和“无法解密”，并给出对应建议。

安全提示：`~/.bilidown/state.json` 只保存上次路径，`~/.bilidown/cookies.txt` 保存 cookie 内容。两者都请勿提交到 Git 或分享；日志中只显示来源和 cookie 数量，不输出 cookie 内容。

### 弹幕获取说明

默认使用官方 `list.so` 接口；当返回条数达到上限或请求失败时，会自动改用分段接口 `seg.so` 获取并补齐弹幕。


## 用例

#### 用例1

- 单个视频下载
- 下载完成后添加前缀 20200704
- 保存到路径 ~/desktop/video
- 指定 cookie 的路径 ~/download/cookies.txt
- 不下载弹幕

```bash
python3 bilidown.py av1830060 -n 20200704 -o ~/desktop/video -c ~/download/cookies.txt --no-danmaku
```

#### 用例2

- 多个视频下载 `av号` `网页地址` `bv号`
  - av170001
  - https://www.bilibili.com/video/BV1Es411j7AE
  - BV15x411N7tu

- 其他参数对所有视频生效

```bash
python3 bilidown.py av170001 https://www.bilibili.com/video/BV1Es411j7AE BV15x411N7tu -n 20200704 -o ~/desktop/video
```

#### 用例3

- 下载分 P 视频的第二 P
- 也可以用 `-P 2` 指定分 P，或直接在地址中带上 `?p=2`

```bash
python3 bilidown.py "https://www.bilibili.com/video/BV17x411w7KC/?p=2"
python3 bilidown.py av170001 -P 2
```

#### 用例4

- 批量下载全部分 P，或只下载指定分 P

```bash
python3 bilidown.py av170001 --all-parts
python3 bilidown.py av170001 --parts 1-3,5
```

#### 用例5

- 指定画质、只下载音频、不下载封面

```bash
python3 bilidown.py BV14zyGzgEPd -q 720
python3 bilidown.py BV14zyGzgEPd --audio-only
python3 bilidown.py BV14zyGzgEPd --no-thumbnail
```

#### 用例6

- 按 UP 主建目录，文件名用「分 P 序号-分 P 标题」

```bash
python3 bilidown.py av170001 --all-parts --output-template "{uploader}/{p2}-{part}" -o ~/desktop/video
```

#### 用例7

- 只预览将要下载的内容，不实际下载

```bash
python3 bilidown.py av170001 --all-parts --dry-run
```

#### 用例8

- 第一次从浏览器读取 cookie，并自动缓存
- 后续直接使用缓存
- 需要更新时强制刷新

```bash
python3 bilidown.py BV14zyGzgEPd --cookies-from-browser chrome
python3 bilidown.py BV14zyGzgEPd
python3 bilidown.py BV14zyGzgEPd --cookies-from-browser chrome --refresh-cookies
python3 bilidown.py BV14zyGzgEPd --cookies-from-browser "firefox:default"
```

## MCP 对接（AI Agent）

`mcp_server.py` 通过 MCP stdio 把下载能力暴露给 AI Agent，支持查询信息、后台下载、进度查询和取消。

### 安装依赖

项目根目录的 `requirements.txt` 包含 `yt-dlp`、`requests` 和 `mcp`。首次启动 MCP 时，`mcp_server.py` 会自动检查当前解释器：

- 依赖齐全：直接启动
- 缺少依赖：自动执行 `python -m pip install --target .mcp_deps/py311 -r requirements.txt`，然后重启自身
- 安装过程只写入 stderr，不会污染 MCP 协议
- 依赖安装在项目内的 `.mcp_deps/py<版本>`，例如 Python 3.11 是 `.mcp_deps/py311`，按 Python 版本隔离，不会修改全局环境

`.mcp_deps` 已加入 `.gitignore`，删除后下次启动会重新安装。因此通常不需要手动处理依赖，第一次启动会比后续慢。

如果 MCP 客户端启动超时，或想提前准备环境，可以手动执行（把 `py311` 换成你的 Python 版本）：

```bash
python -m pip install --target .mcp_deps/py311 -r requirements.txt
```

国内网络可以使用镜像：

```bash
python -m pip install --target .mcp_deps/py311 -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

`ffmpeg` 不是 Python 包，仍需按前面的系统安装步骤准备。

### 接入步骤

所有 MCP 客户端都按同一方式接入：让客户端以 stdio 启动本项目的 `mcp_server.py`，不需要手动运行。

1. 获取 Python 的完整路径：

```bash
python -c "import sys; print(sys.executable)"
```

2. 在客户端新建一个本地 MCP 服务，填写以下值：

表中的 `<项目目录>`、`<Python 路径>`、`<下载根目录>` 替换成你的实际值：`<项目目录>` 是本 README 所在目录，`<Python 路径>` 用第一步的输出，`<下载根目录>` 是希望保存视频的目录。

| 配置项 | 填写内容 |
|---|---|
| 服务名称 | `bilidown`（名称可自定义） |
| 类型 / 传输 | `stdio`、`local` 或 `command`，叫法不同，本质相同 |
| 命令 | `<Python 路径>`，即上一步输出的完整路径 |
| 参数 | `<项目目录>/mcp_server.py` |
| 环境变量 | 至少建议设置 `BILIDOWN_OUTPUT_ROOT=<下载根目录>`，完整列表见“环境变量” |
| 工作目录 | `<项目目录>`（可选，服务本身使用绝对路径） |

3. 保存并重启客户端，确认工具列表出现 `get_video_info`、`download_start`、`download_status` 等。

4. 如果客户端有审批机制，第一次调用会请求网络和写文件权限。

客户端可能把上述值映射成 `command`、`args`、`env`、`environment` 或命令数组，字段名按客户端要求填写即可，值保持不变。

等价于直接执行：

```text
"<Python 路径>" "<项目目录>/mcp_server.py"
```

### 环境变量

| 变量 | 说明 | 默认值 |
|---|---|---|
| `BILIDOWN_OUTPUT_ROOT` | 允许写入的下载根目录，所有 `output_dir` 必须位于其下 | `~/Downloads/bilidown` |
| `BILIDOWN_MAX_JOBS` | 同时运行的最大下载任务数 | `2` |
| `BILIDOWN_COOKIES` | cookie 文件路径，或 `auto`（上次路径/缓存）/ `cache`；指定文件会被记住 | 空 |
| `BILIDOWN_COOKIES_FROM_BROWSER` | 从浏览器读取 cookie，如 `chrome`、`firefox`；与 `BILIDOWN_COOKIES` 二选一 | 空 |
| `BILIDOWN_COOKIE_CACHE` | cookie 缓存路径 | `~/.bilidown/cookies.txt` |

例如首次从 Firefox 读取并缓存：

```text
BILIDOWN_COOKIES_FROM_BROWSER=firefox
```

后续即使不设置该变量，也会自动使用 `~/.bilidown/cookies.txt`。运行中需要刷新时调用 `refresh_cookies` 工具。

### 启动时报 ModuleNotFoundError

正常情况下会自动安装依赖。如果仍然出现该错误，通常是以下原因：

- 自动安装失败（网络、权限或 pip 不可用）
- 手动安装依赖时用错了 Python 解释器

先确认 MCP 实际使用的解释器：

```bash
python -c "import sys; print(sys.executable)"
```

然后用这个解释器安装到项目的 `.mcp_deps/py<版本>`（例如 Python 3.11 是 `py311`）：

```bash
"<Python 路径>" -m pip install --target "<项目目录>/.mcp_deps/py311" -r "<项目目录>/requirements.txt"
```

验证依赖可以导入：

```bash
"<Python 路径>" -c "import sys; sys.path.insert(0, r'<项目目录>/.mcp_deps/py311'); import yt_dlp, requests, mcp; print('ok')"
```

把 MCP 配置里的“命令”改成这个完整路径。自动安装会使用启动 `mcp_server.py` 的解释器，并把依赖装进 `.mcp_deps`。

### 可用工具

| 工具 | 作用 |
|---|---|
| `get_video_info(url)` | 获取标题、UP 主、BV 号、全部分 P |
| `list_parts(url)` | 只返回分 P 列表 |
| `cookie_status()` | 查看 cookie 来源、数量和 SESSDATA 状态，不返回 cookie 内容 |
| `refresh_cookies()` | 重新读取上次路径或缓存，并更新状态 |
| `download_start(...)` | 启动后台下载，立即返回 `job_id` |
| `download_status(job_id, wait_seconds=0)` | 查询状态、进度、文件路径和错误 |
| `download_cancel(job_id)` | 取消正在运行的任务 |
| `download_danmaku(url, parts=None)` | 同步下载弹幕并返回文件路径 |

典型调用流程：

```text
download_start(url="BV14zyGzgEPd", parts="1-3", quality="1080")
-> {"ok": true, "job_id": "a1b2c3d4e5f6", "state": "running"}

download_status(job_id="a1b2c3d4e5f6", wait_seconds=30)
-> {"ok": true, "state": "completed", "files": ["...mp4", "...xml"], "errors": []}
```

`download_start` 支持 `parts`、`quality`、`audio_only`、`video`、`danmaku`、`thumbnail`、`output_dir`、`output_template` 和 `name_prefix`，语义与命令行参数一致。

### 安全限制

- 只接受 `bilibili.com`、`b23.tv`、`bili2233.cn` 域名，避免 SSRF。
- `output_dir` 必须位于 `BILIDOWN_OUTPUT_ROOT` 下，防止任意路径写入。
- cookie 内容不会出现在工具参数或返回结果中；MCP 通过环境变量或本地缓存读取。
- 缓存文件位于用户目录，包含登录凭证，请勿分享或提交到 Git。
- 后台任务有并发上限，完成的任务只保留最近 20 个。

### JSON 模式

MCP 封装底层调用的是：

```bash
python3 bilidown.py BV14zyGzgEPd --json
```

stdout 只输出一行 JSON，日志全部写入 stderr，其他 Agent 框架也可以直接复用这个模式。

## 配置快捷命令（可选）

如果经常下载，可以把常用参数封装成命令，省去每次输入 cookie 路径和输出目录。

### Linux / macOS

把下面内容追加到 `~/.bashrc`（Bash）或 `~/.zshrc`（macOS 默认 Zsh）：

```bash
bilidown() {
    python3 "/path/to/bilidown.py" -c "$HOME/download/cookies.txt" "$@"
}

bilidown_default() {
    python3 "/path/to/bilidown.py" \
        -o "$HOME/Desktop/bilidown" \
        -c "$HOME/download/cookies.txt" \
        "$@"
}
```

- 将 `/path/to/bilidown.py` 替换为实际脚本路径
- 不需要 cookie 时删掉 `-c "$HOME/download/cookies.txt"`
- 使用 `"$@"` 而不是 `$*`，可以保留参数中的空格和引号

保存后重新加载配置：

```bash
source ~/.bashrc   # 或 source ~/.zshrc
```

使用示例：

```bash
bilidown av1830060 -n 安达可爱
bilidown_default av1830060 -n 岛村可爱
bilidown_default av170001 --all-parts -q 720
```

### Windows（PowerShell）

在 `$PROFILE` 中加入：

```powershell
function bilidown {
    python "D:\pro\bilidown\bilidown.py" -c "$HOME\download\cookies.txt" @args
}

function bilidown_default {
    python "D:\pro\bilidown\bilidown.py" -o "$HOME\Desktop\bilidown" -c "$HOME\download\cookies.txt" @args
}
```

保存后重新加载：

```powershell
. $PROFILE
```

然后同样可以使用 `bilidown av1830060 -n 安达可爱`。

如果不想用 PowerShell 函数，也可以把命令写成 `.bat` 文件并加入 `PATH`。

### Windows 使用 WSL（可选）

也可以在 WSL（Windows Subsystem for Linux，常装 Ubuntu）里运行脚本。WSL 中的 Windows 盘符位于 `/mnt/` 下，例如 D 盘是 `/mnt/d`：

```bash
python3 /mnt/d/pro/bilidown/bilidown.py BV14zyGzgEPd -o /mnt/d/downloads/bilidown
```

注意事项：

- WSL 使用自己的 Python 环境，需要在 WSL 内安装 `yt-dlp`、`requests` 和 `ffmpeg`，不能直接复用 Windows 的 Python 包。
- `~` 指向 WSL 的用户目录，不是 Windows 用户目录。Windows 下的 cookie 文件需要通过 `/mnt/c/Users/<用户名>/...` 访问。
- `--cookies-from-browser` 在 WSL 中通常读不到 Windows 浏览器的 cookie，建议使用导出的 cookie 文件，或直接在 Windows 原生环境运行。
- 输出到 `/mnt/d` 这类跨文件系统路径会比 Windows 原生环境慢，属于正常现象。
- 如果还没安装，可在 PowerShell 中执行 `wsl --install -d Ubuntu`，安装完成后重启。

### 下载结果

默认会生成两个文件：

- 视频：`<标题>.mp4`，已嵌入封面和元数据
- 弹幕：`<标题>.xml`

使用 `--audio-only` 时只生成音频文件；使用 `--no-danmaku` 可以关闭弹幕下载。
