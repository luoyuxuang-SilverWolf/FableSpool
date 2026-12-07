"""Download a pinned tool archive with persistent, verified byte ranges."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from threading import Lock
from time import sleep

from .support_diagnostics import diagnostic, error_fields

CHUNK_SIZE = 16 * 1024 * 1024
BLOCK_SIZE = 1024 * 1024


def transfer(response, path, count, progress, *, append=False):
    with path.open('ab' if append else 'wb') as output:
        remaining = count
        while remaining:
            block = response.read(min(BLOCK_SIZE, remaining))
            if not block:
                raise OSError('工具包下载中断。')
            output.write(block)
            remaining -= len(block)
            progress(len(block))
        if response.read(1):
            raise ValueError('官方下载返回了超出预期的数据。')


def checked_range(response, start, end, size):
    if response.status != 206 or response.headers.get('Content-Range') != f'bytes {start}-{end}/{size}':
        raise OSError('官方服务器返回的下载区间不正确。')


def download_archive(open_release, url, archive, size, digest, report):
    """Use disk checkpoints across process restarts, and trust only the final SHA-256."""
    archive.parent.mkdir(parents=True, exist_ok=True)
    stream = archive.with_suffix('.stream')
    parts = [(archive.parent / f'{start // CHUNK_SIZE:04d}.part', start, min(start + CHUNK_SIZE, size))
             for start in range(0, size, CHUNK_SIZE)]
    if not archive.is_file() and not stream.is_file() and not any(part.is_file() for part, _, _ in parts):
        with open_release(url, {'Range': 'bytes=0-0'}) as response:
            if response.status == 206:
                checked_range(response, 0, 0, size)
            elif response.status == 200:
                diagnostic('tool_transfer', phase='downloading', download_mode='stream', resumed_bytes=0, total=size)
                download_stream(response, stream, size, 0, report)
            else:
                raise OSError('官方下载服务器未返回有效的工具包。')

    if not archive.is_file() and stream.is_file():
        completed = stream.stat().st_size
        if completed < size:
            with open_release(url, {'Range': f'bytes={completed}-{size - 1}'}) as response:
                if response.status == 200:
                    completed = 0
                else:
                    checked_range(response, completed, size - 1, size)
                diagnostic('tool_transfer', phase='downloading', download_mode='stream', resumed_bytes=completed, total=size)
                download_stream(response, stream, size, completed, report)
        stream.replace(archive)

    if not archive.is_file():
        completed = sum(part.stat().st_size for part, _, _ in parts if part.is_file())
        resumed = completed
        retry_count = 0
        lock = Lock()
        report('downloading', completed, size)

        def progress(count):
            nonlocal completed
            with lock:
                completed += count
                report('downloading', completed, size)

        def download_part(item):
            nonlocal retry_count
            part, start, end = item
            for attempt in range(3):
                offset = part.stat().st_size if part.is_file() else 0
                if start + offset == end:
                    return
                if start + offset > end:
                    raise ValueError('已保存的工具下载分段无效。')
                try:
                    with open_release(url, {'Range': f'bytes={start + offset}-{end - 1}'}) as response:
                        checked_range(response, start + offset, end - 1, size)
                        transfer(response, part, end - start - offset, progress, append=offset > 0)
                    return
                except (OSError, HTTPException):
                    if attempt == 2:
                        raise
                    with lock:
                        retry_count += 1
                    sleep(attempt + 0.5)

        try:
            with ThreadPoolExecutor(max_workers=6, thread_name_prefix='tool-download') as executor:
                futures = [executor.submit(download_part, item) for item in parts]
                try:
                    for future in futures:
                        future.result()
                except BaseException:
                    for future in futures:
                        future.cancel()
                    raise
        except (OSError, HTTPException, ValueError) as error:
            diagnostic('tool_transfer', phase='downloading', status='failed', download_mode='ranges', total=size,
                       resumed_bytes=resumed, downloaded=completed, retry_count=retry_count, **error_fields(error))
            raise
        diagnostic('tool_transfer', phase='downloading', status='ok', download_mode='ranges', total=size,
                   resumed_bytes=resumed, downloaded=completed, retry_count=retry_count)
        staged = archive.with_suffix('.joining')
        with staged.open('wb') as output:
            for part, _, _ in parts:
                with part.open('rb') as source:
                    while block := source.read(BLOCK_SIZE):
                        output.write(block)
        staged.replace(archive)

    report('verifying', size, size)
    with archive.open('rb') as source:
        valid = archive.stat().st_size == size and hashlib.file_digest(source, 'sha256').hexdigest() == digest
    for part, _, _ in parts:
        part.unlink(missing_ok=True)
    if not valid:
        archive.unlink()
        diagnostic('tool_transfer', phase='verifying', status='failed', error_code='tool_archive_checksum', total=size)
        raise ValueError('工具包不完整或 SHA-256 校验失败。请重新下载。')
    return archive


def download_stream(response, stream, size, completed, report):
    report('downloading', completed, size)

    def progress(count):
        nonlocal completed
        completed += count
        report('downloading', completed, size)

    transfer(response, stream, size - completed, progress, append=completed > 0)
