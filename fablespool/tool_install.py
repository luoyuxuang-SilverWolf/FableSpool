"""Install verified Windows tool releases into a managed directory."""

import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZipFile

from .workflow import tool_environment


RUNTIME_DIR = '.fablespool-runtime'
BLENDER_VERSION = '4.5.16'
BLENDER_FOLDER = f'blender-{BLENDER_VERSION}-windows-x64'
BLENDER_RELEASE = 'https://download.blender.org/release/Blender4.5/'
OLLAMA_VERSION = 'v0.40.4'
COMFY_VERSION = 'v0.47.0'
COMFY_PACKAGES = {
    'nvidia_cu126': (1999512675, '62c91355ce9e69615ed3d9eac1fa84e59c1935d5a678610dd7f628121c4b82d9'),
    'nvidia': (2107960067, '8ab3f3f22161689436befe60fcc127a306577ab4eec3b524d0ef6ecd1aed8153'),
    'amd': (1725322377, '10bba38a4340ce96607840d5efd2284fe27d8702b529819bd518c7406511769c'),
    'intel': (1540449828, '3bd23478c6a2593a867688f5e5ebeba0463b3d01155d4741ca4cd4b8f5711bc2'),
}
REQUIRED_FILES = {
    'blender': ('blender.exe',),
    'ollama': ('ollama.exe',),
    'comfy': ('python_embeded/python.exe', 'ComfyUI/main.py'),
}
DOWNLOAD_HOSTS = {'download.blender.org', 'github.com', 'api.github.com',
                  'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}


def supported():
    return os.name == 'nt' and platform.machine().lower() in ('amd64', 'x86_64')


def ready(directory, name):
    return all((directory / file).is_file() for file in REQUIRED_FILES[name])


class OfficialRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != 'https' or target.hostname not in DOWNLOAD_HOSTS or target.username:
            raise ValueError('官方下载跳转到了未认可的地址。')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_release(url):
    return build_opener(OfficialRedirect()).open(
        Request(url, headers={'User-Agent': 'FableSpool-Tool-Setup'}), timeout=30)


def read_metadata(url):
    with open_release(url) as response:
        data = response.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError('工具发布信息超过预期大小。')
    return data.decode('utf-8')


def release(name, comfy_package):
    if name == 'comfy':
        size, digest = COMFY_PACKAGES[comfy_package]
        filename = f'ComfyUI_windows_portable_{comfy_package}.7z'
        return f'https://github.com/Comfy-Org/ComfyUI/releases/download/{COMFY_VERSION}/{filename}', size, digest
    if name == 'blender':
        filename = BLENDER_FOLDER + '.zip'
        content = read_metadata(f'{BLENDER_RELEASE}blender-{BLENDER_VERSION}.sha256')
        for line in content.splitlines():
            digest, separator, entry = line.partition(' ')
            if separator and entry.strip().lstrip('*') == filename and re.fullmatch('[a-f0-9]{64}', digest):
                return BLENDER_RELEASE + filename, 398426797, digest
    if name == 'ollama':
        filename = 'ollama-windows-amd64.zip'
        url = f'https://github.com/ollama/ollama/releases/download/{OLLAMA_VERSION}/{filename}'
        metadata = json.loads(read_metadata(f'https://api.github.com/repos/ollama/ollama/releases/tags/{OLLAMA_VERSION}'))
        for item in metadata.get('assets', []):
            digest = re.fullmatch('sha256:([a-f0-9]{64})', item.get('digest') or '')
            if item.get('browser_download_url') == url and item.get('name') == filename and digest:
                size = item.get('size')
                if type(size) is int and 0 < size <= 5_000_000_000:
                    return url, size, digest[1]
    raise ValueError('无法核对官方工具包的大小或 SHA-256，请稍后重试。')


def unpack(archive, destination):
    if archive.suffix == '.zip':
        with ZipFile(archive) as package:
            for entry in package.infolist():
                path = PureWindowsPath(entry.filename)
                if path.anchor or '..' in path.parts or stat.S_ISLNK(entry.external_attr >> 16):
                    raise ValueError('工具包包含无效的解压路径。')
            package.extractall(destination)
        return
    tar = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'tar.exe'
    try:
        subprocess.run([str(tar), '-xf', str(archive), '-C', str(destination)], check=True, timeout=600,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=tool_environment(), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        raise ValueError('Windows 无法解压 ComfyUI 工具包。请使用安装说明手动解压到 tools。') from None


def install_tool(tools, name, comfy_package='nvidia_cu126', progress=None):
    if not supported():
        raise ValueError('工具自动下载目前支持 Windows x64。')
    storage = tools / RUNTIME_DIR
    destination = storage / name
    if ready(destination, name):
        return destination
    if destination.exists():
        raise ValueError('自动安装目录已有不完整的工具。请检查该目录或通过安装说明手动配置。')
    storage.mkdir(parents=True, exist_ok=True)
    url, size, checksum = release(name, comfy_package)
    if shutil.disk_usage(storage).free < size * (5 if name == 'comfy' else 3):
        raise ValueError('工具目录所在磁盘空间不足，请释放空间后重试。')
    with TemporaryDirectory(prefix='install-', dir=storage) as temporary:
        staging = Path(temporary)
        archive = staging / Path(urlsplit(url).path).name
        digest = hashlib.sha256()
        downloaded = 0
        if progress:
            progress('downloading', 0, size)
        with open_release(url) as response, archive.open('xb') as output:
            while block := response.read(1024 * 1024):
                downloaded += len(block)
                if downloaded > size:
                    raise ValueError('工具下载大小超过官方记录。')
                digest.update(block)
                output.write(block)
                if progress:
                    progress('downloading', downloaded, size)
        if downloaded != size or digest.hexdigest() != checksum:
            raise ValueError('工具下载不完整或 SHA-256 校验失败。')
        if progress:
            progress('unpacking', size, size)
        extracted = staging / 'files'
        extracted.mkdir()
        source = extracted
        unpack(archive, extracted)
        if not ready(source, name):
            source = next((path for path in extracted.iterdir() if path.is_dir() and ready(path, name)), None)
            if source is None:
                raise ValueError('工具包缺少启动文件。')
        source.rename(destination)
    return destination
