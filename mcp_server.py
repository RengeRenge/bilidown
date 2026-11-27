# coding:utf-8
"""bilidown 的 MCP 封装。

通过 stdio 暴露下载工具，stdout 只用于 MCP 协议，所有日志写入 stderr。
"""
import atexit
import contextlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
SCRIPT_PATH = BASE_DIR / 'bilidown.py'
REQUIREMENTS_PATH = BASE_DIR / 'requirements.txt'
DEPS_DIR = (
    BASE_DIR / '.mcp_deps'
    / f'py{sys.version_info.major}{sys.version_info.minor}'
)
_REQUIRED_MODULES = ('yt_dlp', 'requests', 'mcp')

if DEPS_DIR.is_dir():
    sys.path.insert(0, str(DEPS_DIR))


def _missing_modules():
    return [
        name for name in _REQUIRED_MODULES
        if importlib.util.find_spec(name) is None
    ]


def _install_hint():
    return (
        f'"{sys.executable}" -m pip install --target "{DEPS_DIR}" '
        f'-r "{REQUIREMENTS_PATH}"'
    )


def _bootstrap_dependencies(missing):
    if os.environ.get('BILIDOWN_BOOTSTRAPPED') == '1':
        raise SystemExit(
            f'依赖安装后仍无法导入: {", ".join(missing)}\n'
            f'当前解释器: {sys.executable}\n'
            f'请手动执行: {_install_hint()}'
        )

    command = [
        sys.executable, '-m', 'pip', 'install',
        '--target', str(DEPS_DIR),
        '--upgrade',
        '--no-cache-dir',
        '--disable-pip-version-check',
        '--progress-bar', 'off',
        '--timeout', '30',
        '--retries', '2',
    ]
    if REQUIREMENTS_PATH.exists():
        command += ['-r', str(REQUIREMENTS_PATH)]
    else:
        command += ['yt-dlp', 'requests', 'mcp']

    DEPS_DIR.mkdir(parents=True, exist_ok=True)
    print(
        f'bilidown MCP: 缺少依赖 {", ".join(missing)}，'
        f'正在安装到 {DEPS_DIR}...',
        file=sys.stderr,
    )
    env = os.environ.copy()
    env['BILIDOWN_BOOTSTRAPPED'] = '1'

    try:
        subprocess.check_call(command, stdout=sys.stderr, stderr=sys.stderr, env=env)
    except (OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(
            f'自动安装依赖失败: {error}\n'
            f'当前解释器: {sys.executable}\n'
            f'请手动执行: {_install_hint()}\n'
            f'如果 pip 不可用，请先执行: "{sys.executable}" -m ensurepip --upgrade'
        ) from error

    # 重新启动，让新安装的包生效
    sys.exit(subprocess.call(
        [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]],
        env=env,
    ))


if __name__ == '__main__':
    _missing = _missing_modules()
    if _missing:
        _bootstrap_dependencies(_missing)

try:
    import bilidown
except ModuleNotFoundError as error:
    missing = error.name or '未知依赖'
    raise SystemExit(
        f'缺少 Python 依赖: {missing}\n'
        f'当前解释器: {sys.executable}\n'
        f'请执行: {_install_hint()}'
    ) from error

try:
    # mcp 2.x
    from mcp.server.mcpserver import MCPServer

    mcp = MCPServer('bilidown', version='2.1')
except ImportError:
    # mcp 1.x
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as error:
        raise SystemExit(
            f'缺少 MCP SDK: {error}\n'
            f'当前解释器: {sys.executable}\n'
            f'请执行: {_install_hint()}'
        ) from error
    mcp = FastMCP('bilidown')

OUTPUT_ROOT = Path(
    os.environ.get('BILIDOWN_OUTPUT_ROOT', str(Path.home() / 'Downloads' / 'bilidown'))
).expanduser().resolve()
MAX_JOBS = max(1, int(os.environ.get('BILIDOWN_MAX_JOBS', '2')))

ALLOWED_HOSTS = ('bilibili.com', 'b23.tv', 'bili2233.cn')
SHORT_LINK_HOSTS = ('b23.tv', 'bili2233.cn')
Quality = Literal['8k', '1080', '720', '480', '360', 'best', 'worst']

_COOKIE_BUNDLE = None
_COOKIE_PATH = None
_COOKIE_SOURCE = ''
_COOKIE_ERROR = None
_COOKIE_COUNT = 0
_COOKIE_HAS_SESSDATA = False
_COOKIE_SESSDATA_VALID = False
_JOBS = {}
_JOBS_LOCK = threading.Lock()


@dataclass
class Job:
    id: str
    process: subprocess.Popen
    output_dir: str
    started_at: float = field(default_factory=time.time)
    finished_at: float = None
    state: str = 'running'
    result: dict = None
    error: str = None
    stdout_lines: list = field(default_factory=list)
    stderr_lines: list = field(default_factory=list)
    readers: tuple = None
    lock: threading.Lock = field(default_factory=threading.Lock)


def _host_matches(host, candidates):
    host = (host or '').lower()
    return any(host == item or host.endswith('.' + item) for item in candidates)


def _validate_url(value):
    value = (value or '').strip()
    if not value:
        raise ValueError('url 不能为空')

    if '://' in value:
        parsed = urlparse(value)
        if parsed.scheme not in ('http', 'https'):
            raise ValueError('只支持 http/https 链接')
        host = parsed.hostname or ''
        if not _host_matches(host, ALLOWED_HOSTS):
            raise ValueError(f'不支持的域名: {host}')
        if not _host_matches(host, SHORT_LINK_HOSTS) and bilidown.parse_target(value) is None:
            raise ValueError('链接中未找到 BV 号或 av 号')
    elif bilidown.parse_target(value) is None:
        raise ValueError('无法识别的 BV 号或 av 号')

    return value


def _resolve_output_dir(requested):
    root = OUTPUT_ROOT
    if requested:
        path = Path(requested).expanduser()
        if not path.is_absolute():
            path = root / path
        path = path.resolve()
    else:
        path = root

    root_key = os.path.normcase(str(root))
    path_key = os.path.normcase(str(path))
    try:
        common = os.path.commonpath([root_key, path_key])
    except ValueError:
        common = None
    if common != root_key:
        raise ValueError(f'output_dir 必须位于 {root} 下')
    return path


def _init_cookies(refresh_override=False):
    global _COOKIE_BUNDLE, _COOKIE_PATH, _COOKIE_SOURCE, _COOKIE_ERROR
    global _COOKIE_COUNT, _COOKIE_HAS_SESSDATA, _COOKIE_SESSDATA_VALID

    if _COOKIE_BUNDLE and _COOKIE_BUNDLE.tempfile_path:
        _COOKIE_BUNDLE.cleanup()
    _COOKIE_BUNDLE = None
    _COOKIE_PATH = None
    _COOKIE_SOURCE = ''
    _COOKIE_ERROR = None
    _COOKIE_COUNT = 0
    _COOKIE_HAS_SESSDATA = False
    _COOKIE_SESSDATA_VALID = False

    cookie_file = os.environ.get('BILIDOWN_COOKIES')
    browser = os.environ.get('BILIDOWN_COOKIES_FROM_BROWSER')
    cache_path = os.environ.get('BILIDOWN_COOKIE_CACHE')
    refresh = refresh_override

    try:
        with contextlib.redirect_stdout(sys.stderr):
            bundle = bilidown.resolve_cookies(
                cookie_file,
                browser,
                cache_path=cache_path,
                refresh=refresh,
                auto=True,
            )
    except Exception as error:
        _COOKIE_ERROR = str(error)
        print(f'[cookie] {error}', file=sys.stderr)
        return

    _COOKIE_BUNDLE = bundle
    _COOKIE_PATH = bundle.cookiefile
    _COOKIE_SOURCE = bundle.source
    _COOKIE_COUNT = bundle.cookie_count
    _COOKIE_HAS_SESSDATA = bundle.has_sessdata
    _COOKIE_SESSDATA_VALID = bundle.sessdata_valid
    if bundle.tempfile_path:
        atexit.register(bundle.cleanup)


def _parse_json_output(text):
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith('{') and line.endswith('}'):
            try:
                return json.loads(line)
            except ValueError:
                continue
    try:
        return json.loads(text)
    except ValueError:
        return None


def _read_lines(pipe, target, job):
    try:
        for line in iter(pipe.readline, ''):
            with job.lock:
                target.append(line.rstrip())
                if len(target) > 800:
                    del target[:200]
    finally:
        try:
            pipe.close()
        except OSError:
            pass


def _prune_jobs():
    with _JOBS_LOCK:
        finished = [
            job for job in _JOBS.values()
            if job.state not in ('running', 'cancelling')
        ]
        finished.sort(key=lambda job: job.finished_at or 0)
        for job in finished[:-20]:
            _JOBS.pop(job.id, None)


def _wait_job(job):
    code = job.process.wait()
    for reader in job.readers or ():
        reader.join(timeout=5)

    try:
        with job.lock:
            job.finished_at = time.time()
            if job.state in ('cancelling', 'cancelled'):
                job.state = 'cancelled'
                return

            result = _parse_json_output('\n'.join(job.stdout_lines))
            if result is None:
                job.state = 'failed'
                job.error = f'子进程退出码 {code}，未得到 JSON 输出'
                return

            job.result = result
            if code == 0 and result.get('success'):
                job.state = 'completed'
            else:
                job.state = 'failed'
                job.error = job.error or '下载未全部成功'
    finally:
        _prune_jobs()


def _running_jobs():
    with _JOBS_LOCK:
        return sum(
            1 for job in _JOBS.values()
            if job.state in ('running', 'cancelling')
        )


def _collect_files(result):
    files = []
    if not result:
        return files

    for item in result.get('results', []):
        for key in ('video', 'danmaku'):
            value = item.get(key)
            if isinstance(value, list):
                files.extend(path for path in value if path)
            elif value and not value.endswith('.<ext>'):
                files.append(value)
    return files


def _job_status(job):
    with job.lock:
        state = job.state
        result = job.result
        error = job.error
        stderr_tail = list(job.stderr_lines[-10:])
        started_at = job.started_at
        finished_at = job.finished_at

        percent = None
        for line in job.stderr_lines:
            match = re.search(r'\[download\]\s+(\d+(?:\.\d+)?)%', line)
            if match:
                percent = float(match.group(1))
        danmaku_done = sum('finished xml' in line for line in job.stderr_lines)

    errors = []
    if result:
        for item in result.get('results', []):
            errors.extend(item.get('errors') or [])
    if error:
        errors.insert(0, error)

    return {
        'ok': True,
        'job_id': job.id,
        'state': state,
        'percent': percent,
        'danmaku_done': danmaku_done,
        'files': _collect_files(result),
        'errors': errors,
        'output_dir': job.output_dir,
        'elapsed': round((finished_at or time.time()) - started_at, 1),
        'log_tail': stderr_tail,
    }


def _kill_process(process):
    if process.poll() is not None:
        return
    if os.name == 'nt':
        subprocess.run(
            ['taskkill', '/F', '/T', '/PID', str(process.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        process.terminate()


def _video_info(url):
    value = _validate_url(url)
    with contextlib.redirect_stdout(sys.stderr):
        resolved = bilidown.resolve_short_link(value)
        parsed = bilidown.parse_target(resolved)
        if parsed is None:
            raise ValueError('无法识别的视频地址或 ID')
        aid, url_part = parsed
        info = bilidown.get_av_info(aid)

    if info is None:
        raise ValueError(f'获取视频信息失败 av{aid}')

    return {
        'ok': True,
        'aid': aid,
        'bvid': info['bvid'],
        'title': info['title'],
        'uploader': info['uploader'],
        'videos': info['videos'],
        'url_part': url_part,
        'pages': [
            {
                'page': page['page'],
                'part': page['part'],
                'duration': page.get('duration', 0),
                'cid': page['cid'],
            }
            for page in info['pages']
        ],
    }


def _start_download(value, parts, quality, audio_only, video, danmaku,
                    thumbnail, output_dir, output_template, name_prefix):
    if parts is not None:
        bilidown.parse_parts(parts)
    if quality not in bilidown.QUALITY_FORMATS:
        raise ValueError(
            f'quality 可选: {", ".join(sorted(bilidown.QUALITY_FORMATS))}'
        )
    if audio_only and not video:
        raise ValueError('audio_only 与 video=false 不能同时使用')
    if not video and not danmaku:
        raise ValueError('video 和 danmaku 不能同时为 false')

    if _running_jobs() >= MAX_JOBS:
        raise ValueError(f'同时运行的任务已达上限 {MAX_JOBS}')

    outdir = _resolve_output_dir(output_dir)
    outdir.mkdir(parents=True, exist_ok=True)

    args = ['--json', '-o', str(outdir)]
    if parts:
        args += ['--parts', parts]
    if audio_only:
        args.append('--audio-only')
    elif quality != 'best':
        args += ['-q', quality]
    if not video:
        args.append('--no-video')
    if not danmaku:
        args.append('--no-danmaku')
    if not thumbnail:
        args.append('--no-thumbnail')
    if output_template:
        args += ['--output-template', output_template]
    if name_prefix:
        args += ['-n', name_prefix]
    if _COOKIE_PATH:
        args += ['-c', _COOKIE_PATH]

    command = [sys.executable, str(SCRIPT_PATH), value] + args
    child_env = os.environ.copy()
    if DEPS_DIR.is_dir():
        pythonpath = child_env.get('PYTHONPATH')
        child_env['PYTHONPATH'] = str(DEPS_DIR) + (
            os.pathsep + pythonpath if pythonpath else ''
        )
    creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
    process = subprocess.Popen(
        command,
        cwd=str(BASE_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding='utf-8',
        errors='replace',
        creationflags=creationflags,
        env=child_env,
    )

    job = Job(
        id=uuid.uuid4().hex[:12],
        process=process,
        output_dir=str(outdir),
    )
    job.readers = (
        threading.Thread(target=_read_lines, args=(process.stdout, job.stdout_lines, job), daemon=True),
        threading.Thread(target=_read_lines, args=(process.stderr, job.stderr_lines, job), daemon=True),
    )
    for reader in job.readers:
        reader.start()
    threading.Thread(target=_wait_job, args=(job,), daemon=True).start()

    with _JOBS_LOCK:
        _JOBS[job.id] = job
    return job


def _status(job_id, wait_seconds):
    deadline = time.time() + min(max(wait_seconds, 0), 60)

    while True:
        with _JOBS_LOCK:
            job = _JOBS.get(job_id)
        if job is None:
            return {'ok': False, 'error': f'任务不存在: {job_id}'}

        status = _job_status(job)
        if status['state'] not in ('running', 'cancelling'):
            return status
        if wait_seconds <= 0 or time.time() >= deadline:
            return status
        time.sleep(0.5)


def _cancel(job_id):
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
    if job is None:
        return {'ok': False, 'error': f'任务不存在: {job_id}'}

    with job.lock:
        if job.state not in ('running', 'cancelling'):
            return {'ok': True, 'job_id': job.id, 'state': job.state}
        job.state = 'cancelling'

    _kill_process(job.process)
    return {'ok': True, 'job_id': job.id, 'state': 'cancelling'}


@mcp.tool()
def get_video_info(url: str) -> dict:
    """获取视频标题、UP 主和分 P 信息，不下载任何文件。"""
    try:
        return _video_info(url)
    except Exception as error:
        return {'ok': False, 'error': str(error)}


@mcp.tool()
def list_parts(url: str) -> dict:
    """列出视频的全部分 P 信息。"""
    try:
        info = _video_info(url)
        return {
            'ok': True,
            'aid': info['aid'],
            'bvid': info['bvid'],
            'title': info['title'],
            'pages': info['pages'],
        }
    except Exception as error:
        return {'ok': False, 'error': str(error)}


@mcp.tool()
def cookie_status() -> dict:
    """查看当前 cookie 来源和登录状态，不返回 cookie 内容。"""
    return {
        'ok': _COOKIE_ERROR is None,
        'enabled': bool(_COOKIE_PATH),
        'source': _COOKIE_SOURCE,
        'cookie_file': _COOKIE_PATH,
        'bilibili_cookies': _COOKIE_COUNT,
        'has_sessdata': _COOKIE_HAS_SESSDATA,
        'sessdata_valid': _COOKIE_SESSDATA_VALID,
        'cache': bilidown.cookie_cache_path(),
        'error': _COOKIE_ERROR,
    }


@mcp.tool()
def refresh_cookies() -> dict:
    """重新读取上次路径或缓存；如果配置了浏览器/文件，则重新读取该来源。"""
    _init_cookies(refresh_override=True)
    return cookie_status()


@mcp.tool()
def download_start(url: str, parts: str | None = None, quality: Quality = 'best',
                   audio_only: bool = False, video: bool = True,
                   danmaku: bool = True, thumbnail: bool = True,
                   output_dir: str | None = None,
                   output_template: str | None = None,
                   name_prefix: str = '') -> dict:
    """启动后台下载任务并立即返回 job_id。

    parts 形如 "1-5,8"；quality 可选 8k/1080/720/480/360/best/worst；
    output_dir 相对于 BILIDOWN_OUTPUT_ROOT。
    """
    try:
        value = _validate_url(url)
        job = _start_download(
            value=value,
            parts=parts,
            quality=quality,
            audio_only=audio_only,
            video=video,
            danmaku=danmaku,
            thumbnail=thumbnail,
            output_dir=output_dir,
            output_template=output_template,
            name_prefix=name_prefix,
        )
        return {
            'ok': True,
            'job_id': job.id,
            'state': job.state,
            'output_dir': job.output_dir,
        }
    except Exception as error:
        return {'ok': False, 'error': str(error)}


@mcp.tool()
def download_status(job_id: str, wait_seconds: float = 0) -> dict:
    """查询任务状态、进度、产物路径和错误信息。

    wait_seconds 大于 0 时最多等待指定秒数再返回（上限 60 秒）。
    """
    return _status(job_id, wait_seconds)


@mcp.tool()
def download_cancel(job_id: str) -> dict:
    """取消正在运行的下载任务。"""
    return _cancel(job_id)


@mcp.tool()
def download_danmaku(url: str, parts: str | None = None,
                     output_dir: str | None = None,
                     name_prefix: str = '') -> dict:
    """同步下载弹幕（不下载视频），完成后返回文件路径。"""
    started = download_start(
        url=url,
        parts=parts,
        video=False,
        danmaku=True,
        thumbnail=False,
        output_dir=output_dir,
        name_prefix=name_prefix,
    )
    if not started.get('ok'):
        return started

    job_id = started['job_id']
    deadline = time.time() + 300
    while time.time() < deadline:
        status = _status(job_id, wait_seconds=1)
        if status.get('state') not in ('running', 'cancelling'):
            return status

    result = _cancel(job_id)
    result['ok'] = False
    result['error'] = '弹幕下载超时'
    return result


def main():
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    _init_cookies()
    mcp.run()


if __name__ == '__main__':
    main()
