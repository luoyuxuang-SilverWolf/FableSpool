"""Local desktop activity records and user-initiated diagnostic exports."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from zipfile import ZIP_DEFLATED, ZipFile


ROUTE_PARTS = set(('api about adopt analyze apply artifacts backup cloud-settings commit config diagnostics export '
                   'exports from-job groups jobs local-models migrate migration models parts pause preferences probe '
                   'providers queue repair retry rollback runtime settings smoke start status test tool-archive tool-install zip').split())
UI_AREAS = {'generate', 'repair', 'settings'}
UI_SECTIONS = {'providers', 'defaults', 'local', 'tools', 'general', 'updates', 'appearance', 'data', 'archive', 'logs'}
UI_ACTIONS = {'button', 'link', 'selection', 'input', 'toggle', 'settings', 'new-task', 'escape', 'check-environment',
              'configure-tools', 'import-tool-archive', 'select-tools', 'select-blender', 'download-tool-archive', 'export-activity'}


def request_label(operation, arguments):
    if operation != 'workbench':
        return operation
    path = arguments.get('path', '')
    route = path.split('?', 1)[0] if isinstance(path, str) else ''
    return '/'.join(part if not part or part in ROUTE_PARTS else ':parameter' for part in route.split('/')[:7])


class ActivityLog:
    def __init__(self, directory):
        self.directory = directory
        self.lock = Lock()

    def record(self, event, **fields):
        now = datetime.now(timezone.utc)
        record = json.dumps({'time': now.isoformat(timespec='milliseconds'), 'event': event, **fields}, ensure_ascii=False)
        try:
            with self.lock:
                self.directory.mkdir(parents=True, exist_ok=True)
                with (self.directory / f'{now.date()}.jsonl').open('a', encoding='utf-8') as output:
                    output.write(record + '\n')
        except OSError:
            pass

    def ui(self, events):
        if not isinstance(events, list) or len(events) > 64:
            raise ValueError('日志事件格式无效。')
        for item in events:
            if not isinstance(item, dict):
                continue
            kind, area, section, action = (item.get(key) for key in ('kind', 'area', 'section', 'action'))
            if not all(isinstance(value, str) for value in (kind, area, section, action)):
                continue
            if area not in UI_AREAS or kind not in ('click', 'change', 'navigate', 'shortcut', 'error'):
                continue
            if section not in UI_SECTIONS:
                section = ''
            if action not in UI_ACTIONS:
                action = ''
            self.record('desktop_ui', kind=kind, area=area, section=section, action=action)
        return {}

    def export(self, destination):
        target = Path(destination).resolve()
        if target.suffix.lower() != '.zip' or not target.parent.is_dir() or self.directory.resolve() in target.parents:
            raise ValueError('请选择日志目录以外的 ZIP 保存位置。')
        self.record('activity_export', status='requested')
        with self.lock:
            files = [(path, path.stat().st_size) for path in sorted(self.directory.glob('*.jsonl'))
                     if path.is_file() and re.fullmatch(r'\d{4}-\d{2}-\d{2}\.jsonl', path.name)]
        if not files:
            raise ValueError('暂无可导出的本机日志。请检查数据目录是否可写。')
        with NamedTemporaryFile(dir=target.parent, prefix='.fablespool-activity-', suffix='.zip', delete=False) as output:
            staging = Path(output.name)
        try:
            with ZipFile(staging, 'w', ZIP_DEFLATED) as archive:
                for path, length in files:
                    with path.open('rb') as source, archive.open(path.name, 'w', force_zip64=True) as member:
                        while length:
                            block = source.read(min(length, 1024 * 1024))
                            if not block:
                                raise OSError('日志文件在导出时发生变化。')
                            member.write(block)
                            length -= len(block)
            staging.replace(target)
        finally:
            staging.unlink(missing_ok=True)
        return {'files': len(files)}
