"""Desktop export locations and atomic model saves."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from .artifacts import copy_verified, write_json


def check_location(path, protected):
    resolved = path.resolve()
    if any(root.resolve() in (resolved, *resolved.parents) for root in protected):
        raise ValueError('请选择任务数据目录以外的位置。')


def check_directory(path, protected):
    if not path.is_absolute() or not path.is_dir():
        raise ValueError('请选择一个现有的保存文件夹。')
    try:
        check_location(path, protected)
        with NamedTemporaryFile(prefix='.fablespool-', suffix='.tmp', dir=path):
            pass
    except OSError:
        raise ValueError('无法在所选文件夹写入，请选择可写的保存位置。') from None


class ExportLocation:
    def __init__(self, workspace):
        self.workspace = workspace
        self.config = workspace / 'production' / 'export-location.json'
        self.protected = (workspace / 'production', workspace / 'imported', workspace / 'repair')

    def current(self):
        configured = self.config.is_file()
        if configured:
            try:
                path = self.workspace / Path(json.loads(self.config.read_text(encoding='utf-8'))['folder'])
                check_directory(path, self.protected)
                return {'path': str(path.resolve()), 'custom': True, 'fallback': False}
            except (OSError, KeyError, TypeError, ValueError):
                pass
        default = self.workspace / 'exports'
        try:
            default.mkdir(exist_ok=True)
        except OSError:
            raise ValueError('无法创建默认导出文件夹，请在设置中选择可写目录。') from None
        check_directory(default, self.protected)
        return {'path': str(default.resolve()), 'custom': configured, 'fallback': configured}

    def configure(self, folder=None):
        if folder is None:
            self.config.unlink(missing_ok=True)
        else:
            path = Path(folder)
            check_directory(path, self.protected)
            resolved = path.resolve()
            try:
                saved = resolved.relative_to(self.workspace)
            except ValueError:
                saved = resolved
            write_json(self.config, {'folder': str(saved)})
        return self.current()


def save_files(destination, sources, *, bundle, protected, checks=None):
    path = Path(destination)
    if not path.is_absolute() or (bundle and path.suffix.lower() != '.zip') or path.is_dir():
        raise ValueError('请选择有效的文件名和保存位置。')
    checks = checks or {}
    temp = None
    try:
        check_location(path, protected)
        with NamedTemporaryFile(prefix='.fablespool-', suffix='.tmp', dir=path.parent, delete=False) as output:
            temp = Path(output.name)
            if bundle:
                with ZipFile(output, 'w', compression=ZIP_DEFLATED, compresslevel=1) as archive:
                    for name, source in sources:
                        with source.open('rb') as data, archive.open(name, 'w', force_zip64=True) as target:
                            copy_verified(data, target, checks.get(name), name)
            else:
                name, path_to_copy = sources[0]
                with path_to_copy.open('rb') as source:
                    copy_verified(source, output, checks.get(name), name)
        size = temp.stat().st_size
        temp.replace(path)
    except PermissionError:
        raise ValueError('无法写入所选位置。请另选可写目录，或关闭正在占用目标文件的程序。') from None
    except FileNotFoundError:
        raise ValueError('保存目录或模型文件已移动，请重新选择位置后再试。') from None
    finally:
        if temp:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
    return {'name': path.name, 'bytes': size, 'path': str(path)}
