"""Install verified Windows tool releases into a managed directory."""

import hashlib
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
from uuid import uuid4
from zipfile import ZipFile

from .queue_runner import worker_lock
from .support_diagnostics import diagnostic, error_fields, tool_evidence
from .tool_download import BLOCK_SIZE, download_archive
from .workflow import tool_environment


RUNTIME_DIR = '.fablespool-runtime'
BLENDER_VERSION = '4.5.16'
BLENDER_FOLDER = f'blender-{BLENDER_VERSION}-windows-x64'
BLENDER_RELEASE = 'https://download.blender.org/release/Blender4.5/'
OLLAMA_VERSION = 'v0.40.4'
OLLAMA_PACKAGE = 'ollama-windows-amd64.zip'
OLLAMA_ASSET = (1469916992, '7485a1172f8527db4342a63521b9342fc466185ff0855da378cc864ecf6354cf')
COMFY_VERSION = 'v0.47.0'
COMFY_FILENAME = 'ComfyUI_windows_portable_{}.7z'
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


class ToolInstallError(ValueError):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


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


def open_release(url, headers=None):
    headers = {'User-Agent': 'FableSpool-Tool-Setup', 'Accept-Encoding': 'identity', **(headers or {})}
    return build_opener(OfficialRedirect()).open(
        Request(url, headers=headers), timeout=20)


def read_metadata(url):
    with open_release(url) as response:
        data = response.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError('工具发布信息超过预期大小。')
    return data.decode('utf-8')


def release(name, comfy_package):
    if name == 'comfy':
        size, digest = COMFY_PACKAGES[comfy_package]
        filename = COMFY_FILENAME.format(comfy_package)
        return f'https://github.com/Comfy-Org/ComfyUI/releases/download/{COMFY_VERSION}/{filename}', size, digest
    if name == 'blender':
        filename = BLENDER_FOLDER + '.zip'
        content = read_metadata(f'{BLENDER_RELEASE}blender-{BLENDER_VERSION}.sha256')
        for line in content.splitlines():
            digest, separator, entry = line.partition(' ')
            if separator and entry.strip().lstrip('*') == filename and re.fullmatch('[a-f0-9]{64}', digest):
                return BLENDER_RELEASE + filename, 398426797, digest
    if name == 'ollama':
        url = f'https://github.com/ollama/ollama/releases/download/{OLLAMA_VERSION}/{OLLAMA_PACKAGE}'
        return url, *OLLAMA_ASSET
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
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                       env=tool_environment(), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError) as error:
        diagnostic('tool_setup', phase='unpacking', status='failed', **error_fields(error),
                   evidence=tool_evidence(getattr(error, 'stderr', None)))
        raise ToolInstallError('Windows 无法解压 ComfyUI 工具包。请重新获取完整原包后重试。', 'tool_archive_unpack') from None


def identify_archive(source):
    size = source.stat().st_size
    suffix = source.suffix.lower()
    if suffix == '.zip' and size == OLLAMA_ASSET[0]:
        return 'ollama', 'nvidia_cu126'
    if suffix == '.7z':
        for variant, (expected_size, _) in COMFY_PACKAGES.items():
            if size == expected_size:
                return 'comfy', variant
    raise ToolInstallError('请选择完整的 Ollama 官方 Windows x64 ZIP 或受支持的 ComfyUI 官方便携 7z。'
                           '可在检测结果中下载匹配的原包。', 'tool_archive_unsupported')


def install_tool(tools, name, comfy_package='nvidia_cu126', progress=None, *, local_archive=None):
    if not supported():
        raise ToolInstallError('工具自动下载目前支持 Windows x64。', 'tool_platform_unsupported')
    storage = tools / RUNTIME_DIR
    destination = storage / name
    if ready(destination, name):
        return destination
    storage.mkdir(parents=True, exist_ok=True)
    try:
        with worker_lock(storage):
            if ready(destination, name):
                return destination
            return install_runtime(destination, name, comfy_package, progress, local_archive)
    except SystemExit:
        raise ToolInstallError('另一个 FableSpool 实例正在安装工具，请稍后重试。', 'tool_storage_busy') from None


def install_runtime(destination, name, comfy_package, progress, local_archive):
    storage = destination.parent
    url, size, checksum = release(name, comfy_package)
    filename = Path(urlsplit(url).path).name
    cache = storage / 'downloads' / checksum
    existing = 0
    if local_archive is None and cache.is_dir():
        existing = min(size, sum(path.stat().st_size for path in cache.iterdir()
                                 if path.is_file() and path.suffix in ('.zip', '.7z', '.part', '.stream')))
    required = size * (5 if name == 'comfy' else 3) - existing
    free = shutil.disk_usage(storage).free
    missing = [entry for entry in REQUIRED_FILES[name] if not (destination / entry).is_file()]
    residual = destination.exists() or destination.is_symlink()
    diagnostic('tool_preflight', tool=name, phase='checking', status='partial' if residual else 'checking',
               error_code='tool_runtime_incomplete' if residual else None, missing_files=missing,
               variant=comfy_package if name == 'comfy' else None,
               version={'comfy': COMFY_VERSION, 'ollama': OLLAMA_VERSION, 'blender': BLENDER_VERSION}[name],
               free_bytes=free, required_bytes=required, total=size, resumed_bytes=existing,
               source='import' if local_archive is not None else 'download')
    if free < required:
        raise ToolInstallError('工具目录所在磁盘空间不足，请释放空间后重试。', 'tool_disk_space')
    report = progress or (lambda *_: None)
    if local_archive is None:
        archive = download_archive(open_release, url, cache / filename, size, checksum, report)
    with TemporaryDirectory(prefix='install-', dir=storage) as temporary:
        staging = Path(temporary)
        if local_archive is not None:
            archive = staging / filename
            copied = 0
            digest = hashlib.sha256()
            report('verifying', 0, size)
            with local_archive.open('rb') as source, archive.open('xb') as output:
                while block := source.read(BLOCK_SIZE):
                    copied += len(block)
                    if copied > size:
                        raise ValueError('导入文件大小超过官方记录。')
                    digest.update(block)
                    output.write(block)
                    report('verifying', copied, size)
            if copied != size or digest.hexdigest() != checksum:
                raise ToolInstallError('导入的工具包 SHA-256 校验失败，请重新获取官方原包。', 'tool_archive_checksum')
        report('unpacking', size, size)
        extracted = staging / 'files'
        extracted.mkdir()
        source = extracted
        unpack(archive, extracted)
        if not ready(source, name):
            source = next((path for path in extracted.iterdir() if path.is_dir() and ready(path, name)), None)
            if source is None:
                raise ToolInstallError('工具包缺少启动文件。', 'tool_archive_incomplete')
        promote_runtime(source, destination, report)
        if local_archive is None:
            archive.unlink(missing_ok=True)
    return destination


def promote_runtime(source, destination, report):
    backup = None
    if destination.exists() or destination.is_symlink():
        candidate = destination.with_name(f'{destination.name}.incomplete-{uuid4().hex[:12]}')
        report('recovering', 0, 0)
        try:
            destination.rename(candidate)
        except OSError:
            raise ToolInstallError('无法备份不完整的工具目录。请关闭占用该目录的程序后重试。', 'tool_backup_failed') from None
        backup = candidate
    try:
        source.rename(destination)
    except OSError:
        if backup is not None and not destination.exists() and not destination.is_symlink():
            try:
                backup.rename(destination)
            except OSError:
                raise ToolInstallError('未能切换工具，旧文件仍保留在工具备份目录。', 'tool_restore_failed') from None
        raise ToolInstallError('未能切换到完整工具目录，请重试。', 'tool_activate_failed') from None
