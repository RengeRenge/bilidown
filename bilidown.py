# coding:utf-8
import argparse
import contextlib
import glob
import json as jsonlib
import math
import os
import re
import string
import sys
import tempfile
import time
from dataclasses import dataclass
from http.cookiejar import MozillaCookieJar
from json import JSONDecodeError
from xml.sax.saxutils import escape

# MCP 首次启动时会把依赖安装到项目的 .mcp_deps，命令行也复用这份依赖
_deps_root = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.mcp_deps')
_deps_candidates = [
    os.path.join(_deps_root, f'py{sys.version_info.major}{sys.version_info.minor}'),
    _deps_root,
]
for _deps_dir in reversed([p for p in _deps_candidates if p and os.path.isdir(p)]):
    if _deps_dir not in sys.path:
        sys.path.insert(0, _deps_dir)

import requests
import yt_dlp

api_bilibili_view = 'https://api.bilibili.com/x/web-interface/view'
api_bilibili_danmaku = 'https://api.bilibili.com/x/v1/dm/list.so'
api_bilibili_danmaku_seg = 'https://api.bilibili.com/x/v2/dm/web/seg.so'

REQUEST_TIMEOUT = 20
REQUEST_RETRIES = 3
RETRYABLE_STATUS = {412, 429, 500, 502, 503, 504}
DANMAKU_LIST_LIMIT = 3600

api_headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://www.bilibili.com/"
}

video_base_url = 'https://www.bilibili.com/video/av'
default_format = 'bestvideo+bestaudio/best'
DEFAULT_OUTPUT_TEMPLATE = '{name}'

TEMPLATE_FIELDS = {
    'name', 'title', 'prefix', 'uploader', 'bvid', 'aid', 'page', 'part', 'p2',
}

QUALITY_FORMATS = {
    '8k': 'bestvideo[height<=4320]+bestaudio/best',
    '1080': 'bestvideo[height<=1080]+bestaudio/best',
    '720': 'bestvideo[height<=720]+bestaudio/best',
    '480': 'bestvideo[height<=480]+bestaudio/best',
    '360': 'bestvideo[height<=360]+bestaudio/best',
    'best': default_format,
    'worst': 'worst',
}

BROWSER_SPEC_RE = re.compile(r'''(?x)
    (?P<name>[^+:]+)
    (?:\s*\+\s*(?P<keyring>[^:]+))?
    (?:\s*:\s*(?!:)(?P<profile>.+?))?
    (?:\s*::\s*(?P<container>.+))?
''')

http = requests.Session()
http.headers.update(api_headers)


def request_get(url, **kwargs):
    """带重试的 GET 请求，网络错误和可重试状态码会自动重试。"""
    kwargs.setdefault('timeout', REQUEST_TIMEOUT)
    last_error = None

    for attempt in range(REQUEST_RETRIES):
        try:
            response = http.get(url, **kwargs)
        except requests.RequestException as error:
            last_error = error
        else:
            if response.status_code not in RETRYABLE_STATUS:
                response.raise_for_status()
                return response
            last_error = requests.HTTPError(
                f"{response.status_code} {response.reason}", response=response)

        if attempt + 1 < REQUEST_RETRIES:
            time.sleep(min(2 ** attempt, 5))

    raise last_error


def get_video_url(aid, p):
    return f"{video_base_url}{aid}?p={p}"


# @refer https://github.com/SocialSisterYi/bilibili-API-collect/blob/master/docs/misc/bvid_desc.md
class BilibiliCodec:
    XOR_CODE = 23442827791579
    MASK_CODE = 2251799813685247
    MAX_AID = 1 << 51
    ALPHABET = "FcwAPNKTMug3GV5Lj7EJnHpWsx4tb8haYeviqBz6rkCy12mUSDQX9RdoZf"
    ENCODE_MAP = 8, 7, 0, 5, 1, 3, 2, 4, 6
    DECODE_MAP = tuple(reversed(ENCODE_MAP))

    BASE = len(ALPHABET)
    PREFIX = "BV1"
    PREFIX_LEN = len(PREFIX)
    CODE_LEN = len(ENCODE_MAP)

    @classmethod
    def av2bv(cls, aid: int) -> str:
        bvid = [""] * 9
        tmp = (cls.MAX_AID | aid) ^ cls.XOR_CODE
        for i in range(cls.CODE_LEN):
            bvid[cls.ENCODE_MAP[i]] = cls.ALPHABET[tmp % cls.BASE]
            tmp //= cls.BASE
        return cls.PREFIX + "".join(bvid)

    @classmethod
    def bv2av(cls, bvid: str) -> int:
        assert bvid[:3] == cls.PREFIX

        bvid = bvid[3:]
        tmp = 0
        for i in range(cls.CODE_LEN):
            idx = cls.ALPHABET.index(bvid[cls.DECODE_MAP[i]])
            tmp = tmp * cls.BASE + idx
        return (tmp & cls.MASK_CODE) ^ cls.XOR_CODE


class ytdlp:
    def __init__(self, url: str, path: str, cookiePath: str,
                 format_selector: str = default_format, thumbnail: bool = True):
        self.urls = [url]
        self.ydl_opts = {
            "format": format_selector,  # 格式选择，默认最佳质量
            'outtmpl': f'{path}.%(ext)s',
            "merge_output_format": "mp4",  # 合并格式（需ffmpeg）
            'keepvideo': False,  # 合并后保留原始文件
            # "progress_hooks": [self.my_hook],  # 进度回调（需自定义函数）
            "noplaylist": True,  # 启用播放列表下载
        }
        postprocessors = [{'key': 'FFmpegMetadata'}]  # 添加元数据
        if thumbnail:
            self.ydl_opts['writethumbnail'] = True
            postprocessors.insert(0, {'key': 'EmbedThumbnail'})  # 嵌入封面到视频文件
        self.ydl_opts['postprocessors'] = postprocessors
        if cookiePath is not None:
            self.ydl_opts['cookiefile'] = cookiePath

    # def my_hook(self, d):
    #     if d['status'] == 'downloading':
    #         print(f"downloading: {d['_percent_str']}\n")

    def download(self):
        try:
            with yt_dlp.YoutubeDL(self.ydl_opts) as ydl:
                ydl.download(self.urls)
            return True
        except yt_dlp.utils.DownloadError as e:
            print(f"yt-dlp download error: {e}")
            return False


@dataclass
class Options:
    output_path: str = None
    name_prefix: str = ''
    format_selector: str = default_format
    output_template: str = DEFAULT_OUTPUT_TEMPLATE
    thumbnail: bool = True
    damu: bool = True
    video: bool = True
    parts: list = None
    all_parts: bool = False
    default_part: int = 1
    dry_run: bool = False
    cookie_path: str = None


class PageInfo:
    def __init__(self, aid, page, part, title, cid, duration, dmlink, context):
        self.aid = aid
        self.page = page
        self.part = part
        self.title = title
        self.cid = cid
        self.duration = duration
        self.dmlink = dmlink
        self.context = context
        self.videoUrl = get_video_url(aid, page)


class CookieBundle:
    def __init__(self, cookiefile=None, tempfile_path=None, source='',
                 cookie_count=0, has_sessdata=False, sessdata_valid=False):
        self.cookiefile = cookiefile
        self.tempfile_path = tempfile_path
        self.source = source
        self.cookie_count = cookie_count
        self.has_sessdata = has_sessdata
        self.sessdata_valid = sessdata_valid

    def cleanup(self):
        if self.tempfile_path and os.path.exists(self.tempfile_path):
            try:
                os.remove(self.tempfile_path)
            except OSError:
                pass


def validate_filename(name):
    r_str = r"[\/\\\:\*\?\"\<\>\|]"  # '/ \ : * ? " < > |'
    new_name = re.sub(r_str, " ", name)  # 替换为下划线
    return new_name


def get_av_info(aid):
    url = f"{api_bilibili_view}?aid={aid}"

    json = {}
    try:
        response = request_get(url)
        json = response.json()
    except requests.exceptions.HTTPError as http_err:
        status = http_err.response.status_code if http_err.response is not None else '?'
        print(f"HTTP Error: ({status}): {http_err}")
        return None
    except requests.exceptions.RequestException as req_err:
        print(f"Request Error: {req_err}")
        return None
    except JSONDecodeError as e:
        print(f"JSON Error: {e}")
        print("Response Content:", response.text[:200])
        return None
    except Exception as unexpected_err:  # 捕获其他所有异常
        print(f"Error: {unexpected_err.__class__.__name__} - {unexpected_err}")
        return None

    if json.get('code') != 0:
        print(f"API Error: ({json.get('code')}): {json.get('message')}")
        return None

    data = json['data']
    owner = data.get('owner') or {}
    return {
        'title': validate_filename(data['title']),
        'pages': data.get('pages') or [],
        'videos': data.get('videos', 1),
        'bvid': data.get('bvid', ''),
        'uploader': validate_filename(owner.get('name', '')),
    }


def select_pages(aid, pages, url_part, default_part, parts, all_parts):
    if all_parts:
        return list(pages)

    if parts is not None:
        wanted = set(parts)
        selected = [page for page in pages if page['page'] in wanted]
        missing = sorted(wanted - {page['page'] for page in pages})
        if missing:
            print(f"Warning: av{aid} 不存在分 P: {','.join(map(str, missing))}")
        return selected

    part = url_part if url_part is not None else default_part
    return [page for page in pages if page['page'] == part]


def build_page_info(aid, info, page, name_prefix):
    title = info['title']
    if name_prefix:
        title = f"{name_prefix} {title}"

    part = page['part']
    default_name = title
    if len(info['pages']) > 1:
        width = max(2, len(str(info['videos'])))
        default_name = f"{title} [P{page['page']:0{width}d}][{part}]"

    context = {
        'name': default_name,
        'title': title,
        'prefix': name_prefix,
        'uploader': info['uploader'],
        'bvid': info['bvid'],
        'aid': aid,
        'page': page['page'],
        'part': part,
        'p2': f"{page['page']:02d}",
    }
    return PageInfo(
        aid=aid,
        page=page['page'],
        part=part,
        title=default_name,
        cid=page['cid'],
        duration=page.get('duration', 0),
        dmlink=f"{api_bilibili_danmaku}?oid={page['cid']}",
        context=context,
    )


def read_varint(data, position):
    result = 0
    shift = 0
    while position < len(data):
        byte = data[position]
        position += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, position
        shift += 7
        if shift >= 64:
            break
    raise ValueError('invalid varint')


def parse_danmaku_element(data):
    values = {}
    position = 0

    while position < len(data):
        key, position = read_varint(data, position)
        field, wire = key >> 3, key & 7

        if wire == 0:
            value, position = read_varint(data, position)
        elif wire == 2:
            length, position = read_varint(data, position)
            if position + length > len(data):
                raise ValueError('invalid length-delimited field')
            value = data[position:position + length]
            position += length
        elif wire == 5:
            if position + 4 > len(data):
                raise ValueError('invalid 32-bit field')
            value = data[position:position + 4]
            position += 4
        elif wire == 1:
            if position + 8 > len(data):
                raise ValueError('invalid 64-bit field')
            value = data[position:position + 8]
            position += 8
        else:
            raise ValueError(f'unsupported wire type: {wire}')

        values[field] = value

    def decode(field):
        value = values.get(field, b'')
        return value.decode('utf-8', 'replace') if isinstance(value, bytes) else str(value)

    dmid = decode(12) or str(values.get(1, 0))
    return {
        'progress': values.get(2, 0),
        'mode': values.get(3, 1),
        'fontsize': values.get(4, 25),
        'color': values.get(5, 16777215),
        'mid_hash': decode(6),
        'content': decode(7),
        'ctime': values.get(8, 0),
        'pool': values.get(11, 0),
        'id': dmid,
    }


def parse_danmaku_segment(data):
    elems = []
    position = 0

    while position < len(data):
        key, position = read_varint(data, position)
        field, wire = key >> 3, key & 7

        if wire == 2:
            length, position = read_varint(data, position)
            if position + length > len(data):
                raise ValueError('invalid segment length')
            payload = data[position:position + length]
            position += length
            if field == 1:
                elems.append(parse_danmaku_element(payload))
        elif wire == 0:
            _, position = read_varint(data, position)
        elif wire == 5:
            position += 4
        elif wire == 1:
            position += 8
        else:
            raise ValueError(f'unsupported wire type: {wire}')

    return elems


def build_danmaku_element(elem):
    p = (
        f"{elem['progress'] / 1000:.5f},{elem['mode']},{elem['fontsize']},"
        f"{elem['color']},{elem['ctime']},{elem['pool']},"
        f"{elem['mid_hash']},{elem['id']}"
    )
    return f'<d p="{p}">{escape(elem["content"])}</d>'


def build_danmaku_xml(cid, elems):
    body = ''.join(build_danmaku_element(elem) for elem in elems)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?><i>'
        '<chatserver>chat.bilibili.com</chatserver>'
        f'<chatid>{cid}</chatid><mission>0</mission>'
        '<maxlimit>1500</maxlimit><state>0</state><real_name>0</real_name><source>k-v</source>'
        + body + '</i>'
    )
    return xml.encode('utf-8')


def merge_danmaku_xml(list_content, seg_elems):
    """list.so 达到上限时，把分段接口中缺失的弹幕补充进去。"""
    text = list_content.decode('utf-8', 'replace')
    existing = set()
    for match in re.finditer(r'<d p="([^"]*)"', text):
        parts = match.group(1).split(',')
        if len(parts) >= 8:
            existing.add(parts[7])

    additions = [
        build_danmaku_element(elem)
        for elem in seg_elems
        if elem['id'] not in existing
    ]
    if not additions:
        return list_content

    index = text.rfind('</i>')
    if index == -1:
        return list_content
    return (text[:index] + ''.join(additions) + text[index:]).encode('utf-8')


def get_danmaku_segment_elems(aid, cid, duration):
    total_segments = max(1, math.ceil((duration or 0) / 360))
    print(f"Info: 从分段接口获取弹幕，共 {total_segments} 段 av{aid}")

    elems = []
    parsed_segments = 0
    for index in range(1, total_segments + 1):
        url = (
            f"{api_bilibili_danmaku_seg}?type=1&oid={cid}"
            f"&pid={aid}&segment_index={index}"
        )
        try:
            response = request_get(url, timeout=30)
        except requests.RequestException as error:
            print(f"Warning: 弹幕分段 {index}/{total_segments} 获取失败: {error}")
            continue

        if not response.content:
            continue
        try:
            segment = parse_danmaku_segment(response.content)
        except ValueError as error:
            print(f"Warning: 弹幕分段 {index}/{total_segments} 解析失败: {error}")
            continue

        parsed_segments += 1
        elems.extend(segment)

    if parsed_segments == 0:
        return None

    print(f"Info: 分段接口获取到 {len(elems)} 条弹幕 av{aid}")
    return elems


def get_danmaku_xml(aid, cid, duration):
    list_url = f"{api_bilibili_danmaku}?oid={cid}"
    list_content = None

    try:
        response = request_get(list_url)
        content = response.content
        if content.lstrip().startswith(b'<?xml'):
            if content.count(b'<d p=') < DANMAKU_LIST_LIMIT:
                return content
            print(f"Info: list.so 弹幕条数达到上限，改用分段接口补齐 av{aid}")
            list_content = content
        else:
            print(f"Info: list.so 返回异常，改用分段接口 av{aid}")
    except requests.RequestException as error:
        print(f"Warning: list.so 获取失败: {error}，改用分段接口 av{aid}")

    elems = get_danmaku_segment_elems(aid=aid, cid=cid, duration=duration)
    if elems is None:
        return list_content
    if list_content is not None:
        return merge_danmaku_xml(list_content, elems)
    return build_danmaku_xml(cid, elems)


def render_output_path(base_path, template, context):
    rendered = template.format_map(context)
    components = []

    for raw in re.split(r'[\\/]+', rendered):
        if not raw.strip():
            continue
        component = validate_filename(raw).strip().rstrip('.')
        if component in ('', '.', '..'):
            component = component.replace('.', '_') or '_'
        if len(component) > 120:
            component = component[:120].rstrip()
        components.append(component)

    if not components:
        components = ['untitled']
    return os.path.join(base_path, *components)


def collect_output_files(base_path):
    files = []
    for path in glob.glob(glob.escape(base_path) + '.*'):
        if path.endswith(('.part', '.ytdl', '.xml', '.jpg', '.jpeg', '.png', '.webp')):
            continue
        if os.path.isfile(path):
            files.append(path)
    return files[0] if len(files) == 1 else files


def process_page(info, options):
    result = {
        'aid': info.aid,
        'page': info.page,
        'part': info.part,
        'title': info.title,
        'video': None,
        'danmaku': None,
        'errors': [],
    }

    try:
        base_path = render_output_path(options.output_path, options.output_template, info.context)
    except (KeyError, ValueError) as error:
        result['errors'].append(f'生成输出路径失败: {error}')
        result['success'] = False
        return result

    if options.damu:
        print(f"Downloading danmuku xml av{info.aid} P{info.page}")
        try:
            content = get_danmaku_xml(info.aid, info.cid, info.duration)
            if content is None:
                result['errors'].append(f'获取弹幕失败 av{info.aid} P{info.page}')
            else:
                file_path = base_path + '.xml'
                os.makedirs(os.path.dirname(file_path), exist_ok=True)
                with open(file_path, "wb") as f:
                    f.write(content)
                result['danmaku'] = file_path
                print(f"finished xml av{info.aid} P{info.page}")
        except Exception as error:
            result['errors'].append(f'弹幕下载失败: {error}')

    if options.video:
        try:
            os.makedirs(os.path.dirname(base_path), exist_ok=True)
            downer = ytdlp(
                info.videoUrl,
                base_path,
                options.cookie_path,
                options.format_selector,
                options.thumbnail,
            )
            if not downer.download():
                result['errors'].append('yt-dlp 下载失败')
            else:
                result['video'] = collect_output_files(base_path)
        except Exception as error:
            result['errors'].append(f'视频下载失败: {error}')

    result['success'] = not result['errors']
    return result


def print_dry_run(info, options):
    result = {
        'aid': info.aid,
        'page': info.page,
        'part': info.part,
        'title': info.title,
        'video': None,
        'danmaku': None,
        'errors': [],
        'planned': True,
    }

    try:
        base_path = render_output_path(options.output_path, options.output_template, info.context)
    except (KeyError, ValueError) as error:
        result['errors'].append(f'生成输出路径失败: {error}')
        result['success'] = False
        return result

    print(f"av{info.aid} P{info.page} [{info.part}]")
    print(f"  标题: {info.title}")
    if options.video:
        result['video'] = f'{base_path}.<ext>'
        print(f"  视频: {result['video']}")
    if options.damu:
        result['danmaku'] = f'{base_path}.xml'
        print(f"  弹幕: {result['danmaku']}")
    result['success'] = True
    return result


def do_get_danmu_video(targets, options):
    results = []
    success_count = 0
    fail_count = 0

    for aid, url_part in targets:
        print(f"--------------------------------")
        info = get_av_info(aid=aid)
        if info is None:
            fail_count += 1
            results.append({
                'aid': aid,
                'page': None,
                'part': None,
                'title': None,
                'video': None,
                'danmaku': None,
                'errors': ['获取视频信息失败'],
                'success': False,
            })
            continue

        pages = select_pages(
            aid=aid,
            pages=info['pages'],
            url_part=url_part,
            default_part=options.default_part,
            parts=options.parts,
            all_parts=options.all_parts,
        )
        if not pages:
            print(f"Error: av{aid} 没有可下载的分 P")
            fail_count += 1
            results.append({
                'aid': aid,
                'page': None,
                'part': None,
                'title': info['title'],
                'video': None,
                'danmaku': None,
                'errors': [f'av{aid} 没有可下载的分 P'],
                'success': False,
            })
            continue

        for page in pages:
            page_info = build_page_info(aid, info, page, options.name_prefix)
            if options.dry_run:
                result = print_dry_run(page_info, options)
            else:
                result = process_page(page_info, options)
            results.append(result)
            if result['success']:
                success_count += 1
            else:
                fail_count += 1

    if options.dry_run:
        print(f"共 {len(results)} 个待下载，失败 {fail_count} 个（--dry-run 未实际下载）")
    else:
        print(f"总计: 成功 {success_count} 个，失败 {fail_count} 个")

    return {
        'success': fail_count == 0,
        'total': len(results),
        'succeeded': success_count,
        'failed': fail_count,
        'dry_run': options.dry_run,
        'results': results,
    }


def get_danmu_video(targets, options):
    if options.output_path is None:
        options.output_path = os.getcwd()
    elif not options.dry_run:
        os.makedirs(options.output_path, exist_ok=True)

    try:
        return do_get_danmu_video(targets, options)
    except Exception as error:
        print(f"Download error: {error}\n")
        return {
            'success': False,
            'total': 0,
            'succeeded': 0,
            'failed': 1,
            'dry_run': options.dry_run,
            'results': [],
            'error': str(error),
        }


def parse_target(value):
    raw = value.strip()

    part = None
    part_match = re.search(r'[?&]p=(\d+)', raw)
    if part_match:
        part = int(part_match.group(1))

    code_match = re.search(r'BV1[0-9A-Za-z]{9}|av\d+', raw, re.IGNORECASE)
    if code_match is None:
        return None

    code = code_match.group(0)
    if code[:2].upper() == 'BV':
        # 仅统一固定的 "BV1" 前缀大小写，后续字符大小写敏感
        code = 'BV1' + code[3:]
        try:
            aid = BilibiliCodec.bv2av(code)
        except (AssertionError, ValueError):
            return None
    else:
        aid = int(code[2:])

    return aid, part


def resolve_short_link(value):
    if not re.search(r'(?i)(?:b23\.tv|bili2233\.cn)/', value):
        return value

    url = value if '://' in value else f'https://{value}'
    response = None
    try:
        response = request_get(url, stream=True, timeout=10)
        return response.url
    except requests.RequestException as error:
        print(f"Warning: 短链解析失败: {error}")
        return value
    finally:
        if response is not None:
            response.close()


def cookie_cache_path():
    configured = os.environ.get('BILIDOWN_COOKIE_CACHE')
    path = configured if configured else os.path.join('~', '.bilidown', 'cookies.txt')
    return os.path.abspath(os.path.expanduser(path))


def cookie_state_path():
    return os.path.join(os.path.dirname(cookie_cache_path()), 'state.json')


def load_cookie_state():
    try:
        with open(cookie_state_path(), encoding='utf-8') as file:
            data = jsonlib.load(file)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cookie_state(**updates):
    path = cookie_state_path()
    data = load_cookie_state()
    data.update(updates)
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix='.bilidown-state-', suffix='.json', dir=directory)
    os.close(fd)
    try:
        with open(temp_path, 'w', encoding='utf-8') as file:
            jsonlib.dump(data, file, ensure_ascii=False, indent=2)
        try:
            os.chmod(temp_path, 0o600)
        except OSError:
            pass
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def last_cookie_file():
    path = load_cookie_state().get('last_cookie_file')
    if not path:
        return None
    return os.path.abspath(os.path.expanduser(path))


def remember_cookie_file(path):
    path = os.path.abspath(os.path.expanduser(path))
    try:
        save_cookie_state(last_cookie_file=path, last_cookie_time=int(time.time()))
    except Exception as error:
        print(f'[cookie] 记录上次路径失败: {error}', file=sys.stderr)


def load_cookie_jar(cookiefile):
    jar = MozillaCookieJar(cookiefile)
    jar.load(ignore_discard=True, ignore_expires=True)
    bilibili = [cookie for cookie in jar if (cookie.domain or '').endswith('bilibili.com')]
    if not bilibili:
        raise ValueError(f'cookie 文件中没有 bilibili.com 的 cookie: {cookiefile}')
    return jar, bilibili


def apply_cookie_jar(jar):
    http.cookies.clear()
    for cookie in jar:
        http.cookies.set_cookie(cookie)


def bilibili_cookie_jar(bilibili_cookies):
    jar = MozillaCookieJar()
    for cookie in bilibili_cookies:
        jar.set_cookie(cookie)
    return jar


def save_cookie_snapshot(jar, path):
    path = os.path.abspath(os.path.expanduser(path))
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix='.bilidown-cookie-', suffix='.txt', dir=directory)
    os.close(fd)
    try:
        jar.save(temp_path, ignore_discard=True, ignore_expires=True)
        try:
            os.chmod(temp_path, 0o600)
        except OSError:
            pass
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
    return path


def cookie_details(bilibili_cookies):
    sessdata = [cookie for cookie in bilibili_cookies if cookie.name == 'SESSDATA']
    now = time.time()
    valid = any(cookie.expires is None or cookie.expires > now for cookie in sessdata)
    return len(bilibili_cookies), bool(sessdata), valid


def _cookie_bundle_from_path(path, source, tempfile_path=None):
    jar, bilibili = load_cookie_jar(path)
    apply_cookie_jar(bilibili_cookie_jar(bilibili))
    count, has_sessdata, sessdata_valid = cookie_details(bilibili)
    if count:
        state = '有效' if sessdata_valid else ('可能已过期' if has_sessdata else '无 SESSDATA')
        print(
            f'[cookie] 使用{source}: {path}'
            f'（{count} 个 bilibili cookie，SESSDATA {state}）',
            file=sys.stderr,
        )
        if has_sessdata and not sessdata_valid:
            print(
                '[cookie] SESSDATA 已过期，请重新导出或刷新浏览器 cookie，'
                '否则高清/会员画质可能仍不可用',
                file=sys.stderr,
            )
    return CookieBundle(
        cookiefile=path,
        tempfile_path=tempfile_path,
        source=source,
        cookie_count=count,
        has_sessdata=has_sessdata,
        sessdata_valid=sessdata_valid,
    )


def _refresh_cache_from_path(path, cache_path):
    if not cache_path:
        return
    path = os.path.abspath(path)
    cache_path = os.path.abspath(cache_path)
    if path == cache_path:
        return
    try:
        jar, bilibili = load_cookie_jar(path)
        _, _, sessdata_valid = cookie_details(bilibili)
        if not sessdata_valid:
            print('[cookie] SESSDATA 已过期，跳过写入缓存', file=sys.stderr)
            return
        save_cookie_snapshot(bilibili_cookie_jar(bilibili), cache_path)
        print(f'[cookie] 已刷新缓存: {cache_path}', file=sys.stderr)
    except Exception as error:
        print(f'[cookie] 刷新缓存失败: {error}', file=sys.stderr)


def _auto_cookie_bundle(cache_path, refresh=False, require=False):
    remembered = last_cookie_file()
    remembered_bundle = None
    if remembered and os.path.isfile(remembered):
        try:
            remembered_bundle = _cookie_bundle_from_path(remembered, '上次使用')
            if remembered_bundle.sessdata_valid:
                if refresh:
                    _refresh_cache_from_path(remembered, cache_path)
                return remembered_bundle
        except Exception as error:
            print(f'[cookie] 上次使用的 cookie 文件不可用: {error}', file=sys.stderr)

    cached_bundle = None
    if cache_path and os.path.isfile(cache_path):
        try:
            cached_bundle = _cookie_bundle_from_path(cache_path, '缓存')
            if cached_bundle.sessdata_valid and not refresh:
                return cached_bundle
        except Exception as error:
            print(f'[cookie] 缓存不可用: {error}', file=sys.stderr)

    if cached_bundle and cached_bundle.sessdata_valid:
        return cached_bundle
    if remembered_bundle:
        return remembered_bundle
    if cached_bundle:
        return cached_bundle
    if require:
        raise ValueError('没有找到上次使用的 cookie 文件或缓存')
    return CookieBundle()


def resolve_cookies(cookie_file=None, browser_spec=None, cache_path=None,
                    refresh=False, auto=True):
    cache_path = cookie_cache_path() if cache_path is None else (
        os.path.abspath(os.path.expanduser(cache_path)) if cache_path else ''
    )

    if cookie_file:
        value = cookie_file.strip()
        lowered = value.lower()
        if lowered == 'cache':
            if not cache_path or not os.path.isfile(cache_path):
                raise ValueError(f'cookie 缓存不存在: {cache_path}')
            return _cookie_bundle_from_path(cache_path, '缓存')
        if lowered == 'auto':
            return _auto_cookie_bundle(cache_path, refresh, require=True)

        path = os.path.abspath(os.path.expanduser(value))
        if not os.path.isfile(path):
            raise ValueError(f'cookie 文件不存在: {path}')
        bundle = _cookie_bundle_from_path(path, '指定文件')
        remember_cookie_file(path)
        if refresh:
            _refresh_cache_from_path(path, cache_path)
        return bundle

    if browser_spec:
        try:
            from yt_dlp.cookies import (
                SUPPORTED_BROWSERS,
                SUPPORTED_KEYRINGS,
                extract_cookies_from_browser,
            )

            match = BROWSER_SPEC_RE.fullmatch(browser_spec)
            if match is None:
                raise ValueError(f'无效的浏览器 cookie 参数: {browser_spec}')

            browser = match.group('name').lower()
            keyring = match.group('keyring')
            profile = match.group('profile')
            container = match.group('container')

            if browser not in SUPPORTED_BROWSERS:
                raise ValueError(
                    f'不支持的浏览器: {browser}，可选: {", ".join(sorted(SUPPORTED_BROWSERS))}'
                )
            if keyring is not None:
                keyring = keyring.upper()
                if keyring not in SUPPORTED_KEYRINGS:
                    raise ValueError(
                        f'不支持的 keyring: {keyring}，可选: {", ".join(sorted(SUPPORTED_KEYRINGS))}'
                    )

            jar = extract_cookies_from_browser(
                browser, profile, keyring=keyring, container=container
            )
            bilibili = [cookie for cookie in jar if (cookie.domain or '').endswith('bilibili.com')]
            if not bilibili:
                raise ValueError(
                    f'浏览器 {browser_spec} 中没有 bilibili.com 的 cookie，请确认已登录 B 站'
                )
            jar = bilibili_cookie_jar(bilibili)

            if cache_path:
                try:
                    save_cookie_snapshot(jar, cache_path)
                    return _cookie_bundle_from_path(cache_path, f'{browser_spec} 浏览器（已缓存）')
                except Exception as error:
                    print(f'[cookie] 写入缓存失败，改用临时文件: {error}', file=sys.stderr)

            fd, temp_path = tempfile.mkstemp(prefix='bilidown-cookies-', suffix='.txt')
            os.close(fd)
            try:
                jar.save(temp_path, ignore_discard=True, ignore_expires=True)
            except Exception:
                os.remove(temp_path)
                raise
            return _cookie_bundle_from_path(
                temp_path, f'{browser_spec} 浏览器（临时）', tempfile_path=temp_path
            )
        except Exception as error:
            error_text = str(error)
            if 'decrypt' in error_text.lower():
                hint = (
                    'Chrome/Edge 的 cookie 无法解密；'
                    '请改用 Firefox，或用扩展导出 cookies.txt 后通过 -c 指定。'
                )
            elif isinstance(error, PermissionError) or 'Could not copy' in error_text:
                hint = (
                    'Chrome/Edge 正在运行并锁定了 Cookie 数据库，'
                    'Windows 下无法在运行时读取。请关闭浏览器一次，'
                    '或改用 Firefox，或用扩展导出 cookies.txt'
                    '（导出时不需要关闭浏览器）。'
                )
            else:
                hint = (
                    '请关闭浏览器后重试，或改用 Firefox，'
                    '或用扩展导出 cookies.txt 后通过 -c 指定。'
                )
            raise RuntimeError(f'无法从浏览器读取 cookie: {error}。{hint}') from error

    if not auto:
        return CookieBundle()

    return _auto_cookie_bundle(cache_path, refresh, require=False)


def setup_cookies(cookie_file, browser_spec, cache_path=None, refresh=False, auto=True):
    return resolve_cookies(cookie_file, browser_spec, cache_path, refresh, auto)


def parse_parts(value):
    parts = set()
    for chunk in value.split(','):
        chunk = chunk.strip()
        if not chunk:
            continue
        if '-' in chunk:
            start, end = chunk.split('-', 1)
            start, end = int(start), int(end)
            if start < 1 or end < start:
                raise ValueError(f'无效范围: {chunk}')
            parts.update(range(start, end + 1))
        else:
            number = int(chunk)
            if number < 1:
                raise ValueError(f'分 P 必须大于 0: {chunk}')
            parts.add(number)
    if not parts:
        raise ValueError('分 P 范围不能为空')
    return sorted(parts)


def parts_type(value):
    try:
        return parse_parts(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f'无效的分 P 范围 {value!r}: {error}')


def validate_output_template(parser, template):
    if not template.strip():
        parser.error('--output-template 不能为空')

    try:
        fields = {
            field.split('.')[0].split('[')[0]
            for _, field, _, _ in string.Formatter().parse(template)
            if field
        }
    except ValueError as error:
        parser.error(f'--output-template 格式错误: {error}')

    unknown = fields - TEMPLATE_FIELDS
    if unknown:
        parser.error(
            f'--output-template 包含未知字段: {", ".join(sorted(unknown))}，'
            f'可用字段: {", ".join(sorted(TEMPLATE_FIELDS))}'
        )


def build_parser():
    parser = argparse.ArgumentParser(
        prog='bilidown',
        description='批量下载哔哩哔哩视频和弹幕',
    )
    parser.add_argument('--version', action='version', version='%(prog)s 2.1')
    parser.add_argument('target', nargs='+', metavar='URL|BV|AV',
                        help='视频地址、BV 号或 av 号，可传多个')
    parser.add_argument('-o', '--output', metavar='DIR', default=None,
                        help='下载目录，默认当前目录')
    parser.add_argument('-n', '--name-prefix', metavar='PREFIX', default='',
                        help='文件名前缀')

    part_group = parser.add_mutually_exclusive_group()
    part_group.add_argument('--all-parts', action='store_true',
                            help='下载全部分 P')
    part_group.add_argument('--parts', type=parts_type, metavar='SPEC',
                            help='指定分 P，如 1-5,8；优先于 URL 中的 ?p= 和 -P')
    parser.add_argument('-P', '--part', type=int, default=1, metavar='N',
                        help='分 P 序号，默认 1；URL 中的 ?p= 优先')

    parser.add_argument('--no-video', action='store_true',
                        help='不下载视频')
    parser.add_argument('--no-danmaku', action='store_true',
                        help='不下载弹幕')
    parser.add_argument('--no-thumbnail', action='store_true',
                        help='不下载和嵌入视频封面')

    format_group = parser.add_mutually_exclusive_group()
    format_group.add_argument('-f', '--format', dest='format_selector', metavar='FORMAT',
                              default=None,
                              help=f'yt-dlp 格式选择，默认 {default_format}')
    format_group.add_argument('-q', '--quality', choices=sorted(QUALITY_FORMATS),
                              help='画质快捷选项，如 1080、720、best')
    format_group.add_argument('--audio-only', action='store_true',
                              help='只下载音频流')

    parser.add_argument('--output-template', metavar='TEMPLATE',
                        default=DEFAULT_OUTPUT_TEMPLATE,
                        help='输出路径模板，默认 {name}；'
                             '可用字段: name,title,prefix,uploader,bvid,aid,page,part,p2')
    parser.add_argument('--dry-run', '--list', dest='dry_run', action='store_true',
                        help='只列出将要下载的内容，不实际下载')
    parser.add_argument('--json', action='store_true',
                        help='以单行 JSON 输出结果，日志写入 stderr（供 MCP/自动化使用）')

    cookie_group = parser.add_mutually_exclusive_group()
    cookie_group.add_argument('-c', '--cookies', metavar='FILE',
                              help='Netscape 格式 cookie 文件；'
                                   'auto=上次路径/缓存，cache=只使用缓存')
    cookie_group.add_argument('--cookies-from-browser', metavar='BROWSER[:PROFILE]',
                              help='从浏览器读取 cookie，如 chrome、edge、firefox；'
                                   '成功后会自动缓存')
    parser.add_argument('--cookie-cache', metavar='FILE', default=None,
                        help='cookie 缓存路径，默认 ~/.bilidown/cookies.txt')
    parser.add_argument('--refresh-cookies', action='store_true',
                        help='重新读取浏览器、上次路径或缓存，并更新缓存')
    parser.add_argument('--no-auto-cookies', action='store_true',
                        help='不自动使用上次路径、缓存或已导出的 cookie 文件')

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.part < 1:
        parser.error('--part 必须是大于 0 的整数')
    if args.audio_only and args.no_video:
        parser.error('--audio-only 与 --no-video 不能同时使用')
    if args.no_video and args.no_danmaku and not args.dry_run:
        parser.error('--no-video 和 --no-danmaku 不能同时使用，可用 --dry-run 仅查看信息')

    validate_output_template(parser, args.output_template)

    if args.audio_only:
        format_selector = 'bestaudio/best'
    elif args.quality:
        format_selector = QUALITY_FORMATS[args.quality]
    elif args.format_selector:
        format_selector = args.format_selector
    else:
        format_selector = default_format

    options = Options(
        output_path=os.path.normpath(os.path.expanduser(args.output)) if args.output else None,
        name_prefix=args.name_prefix,
        format_selector=format_selector,
        output_template=args.output_template,
        thumbnail=not args.no_thumbnail,
        damu=not args.no_danmaku,
        video=not args.no_video,
        parts=args.parts,
        all_parts=args.all_parts,
        default_part=args.part,
        dry_run=args.dry_run,
    )

    cookie_bundle = CookieBundle()
    result = None
    output_context = contextlib.redirect_stdout(sys.stderr) if args.json else contextlib.nullcontext()
    with output_context:
        try:
            try:
                cookie_bundle = resolve_cookies(
                    args.cookies,
                    args.cookies_from_browser,
                    cache_path=args.cookie_cache,
                    refresh=args.refresh_cookies,
                    auto=not args.no_auto_cookies,
                )
            except Exception as error:
                if args.cookies or args.cookies_from_browser:
                    parser.error(f'读取 cookie 失败: {error}')
                print(f'[cookie] {error}', file=sys.stderr)
            options.cookie_path = cookie_bundle.cookiefile

            targets = []
            for raw in args.target:
                parsed = parse_target(resolve_short_link(raw))
                if parsed is None:
                    parser.error(f'无法识别的视频地址或 ID: {raw}')
                targets.append(parsed)

            result = get_danmu_video(targets=targets, options=options)
        finally:
            cookie_bundle.cleanup()

    if args.json:
        print(jsonlib.dumps(result, ensure_ascii=False))
    return 0 if result.get('success') else 1


if __name__ == '__main__':
    sys.exit(main())
