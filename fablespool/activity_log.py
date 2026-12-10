"""Local desktop activity records and user-initiated diagnostic exports."""

import json
import re
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from .artifacts import write_json
from .support_diagnostics import CASE_ID, TOOL_OUTPUT, diagnostic_scope, safe_fields


ROUTE_PARTS = set(('api about adopt analyze apply artifacts backup cloud-settings commit config diagnostics export '
                   'exports from-job groups jobs local-models migrate migration models parts pause planning preferences probe '
                   'providers queue repair retry rollback runtime settings smoke start startup status test tool-archive tool-install '
                   'live progress zip').split())
UI_AREAS = {'generate', 'repair', 'settings'}
UI_SECTIONS = {'providers', 'defaults', 'local', 'tools', 'general', 'updates', 'appearance', 'data', 'archive', 'logs'}
UI_ACTIONS = {'button', 'link', 'selection', 'input', 'toggle', 'settings', 'new-task', 'escape', 'check-environment',
              'configure-tools', 'import-tool-archive', 'select-tools', 'select-blender', 'download-tool-archive', 'export-activity'}
LOG_FILENAME = re.compile(r'\d{4}-\d{2}-\d{2}\.jsonl')
PREVIEW_LIMIT = 100
PREVIEW_BYTES = 64 * 1024
DIAGNOSTIC_EVENTS = {
    'environment_snapshot', 'diagnostic_check', 'tool_setup', 'tool_preflight', 'tool_transfer',
    'tool_service', 'job_stage', 'job_attempt', 'job_result', 'cloud_stage', 'cloud_request',
    'repair_run', 'operation_fault', 'planner_pull', 'generation_preflight', 'startup_check',
}
ISO_TIME = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})')
ISSUES = {
    'tool_runtime_incomplete': ('发现不完整的工具目录。', '运行一键配置或导入完整官方包。'),
    'tool_disk_space': ('工具目录所在磁盘空间不足。', '释放空间后继续下载或配置。'),
    'tool_backup_failed': ('残留目录无法备份。', '关闭正在使用该工具的程序，然后重试配置。'),
    'tool_archive_checksum': ('工具包校验失败。', '重新下载官方原包并导入。'),
    'tool_archive_unpack': ('工具包解压失败。', '核对工具包完整性和目标磁盘空间，然后重新配置。'),
    'tool_archive_unsupported': ('文件与本版支持的官方工具包不匹配。', '从内置工具下载匹配的原包后再导入。'),
    'tool_missing': ('缺少工具的启动文件。', '打开内置工具，选择安装文件夹或运行一键配置。'),
    'tool_version_unsupported': ('工具版本不符合要求。', '选择满足版本要求的安装文件夹。'),
    'tool_not_executable': ('工具无法启动。', '在内置工具中核对路径并重新检测。'),
    'port_in_use': ('本地端口已被占用。', '确认该端口运行的是正确服务，然后重新检测。'),
    'service_start_timeout': ('本地服务未能在等待时间内启动。', '查看工具的诊断记录，再重新检测。'),
    'service_exit': ('本地服务启动后退出。', '查看本次诊断中的退出码和工具输出。'),
    'service_invalid_response': ('端口响应来自其他服务或返回内容异常。', '核对端口上的服务，再运行环境检测。'),
    'endpoint_unreachable': ('无法连接到服务。', '检查服务或网络，确认可用后重试。'),
    'transfer_interrupted': ('下载连接中断。', '恢复网络后继续下载。'),
    'weights_missing': ('工具缺少模型权重，或权重文件不完整。', '在本地模型页补全并校验权重。'),
    'weights_download_failed': ('模型权重下载未完成。', '在本地模型页检查下载来源并继续。'),
    'planner_model_missing': ('Ollama 缺少规划模型。', '在本地模型页安装规划模型后重试。'),
    'planner_manifest_permission': ('Ollama 无法访问模型清单。', '在启动浮窗选择可读写的模型文件夹后复检。'),
    'planner_service_unavailable': ('Ollama 未响应。', '在内置工具中配置或启动 Ollama。'),
    'planner_pull_failed': ('Ollama 未能下载规划模型。', '查看本次 HTTP 状态和失败阶段，再重试下载。'),
    'planner_registry_network': ('Ollama 无法稳定连接模型仓库。', '检查网络后重试模型下载。'),
    'planner_registry_tls': ('模型仓库的网络证书校验失败。', '检查系统时间和证书，再重试。'),
    'planner_registry_denied': ('模型仓库拒绝了下载。', '核对仓库可用性后重试。'),
    'planner_registry_redirect': ('Ollama 无法访问模型仓库的下载节点。', '应用可改用校验过的官方文件下载。'),
    'geometry_gpu_oom': ('本地生成显存不足。', '释放显存后恢复任务。'),
    'gpu_out_of_memory': ('本地推理显存不足。', '释放显存后恢复任务。'),
    'geometry_timeout': ('等待几何结果超时。', '恢复任务并续查原任务进度。'),
    'invalid_geometry_file': ('生成结果不是完整的模型文件。', '检查生成服务后从失败步骤续跑。'),
    'export_failed': ('Blender 或 FreeCAD 导出失败。', '核对工具版本和本次诊断记录，再恢复任务。'),
    'cloud_submission_unknown': ('云端请求是否提交成功尚未确认。', '先查询原任务，确认状态后再决定是否提交。'),
}
COMPONENT_LABELS = {
    'environment': '环境检测', 'blender': 'Blender', 'ollama': 'Ollama', 'comfy': 'ComfyUI',
    'freecad': 'FreeCAD', 'generation': '模型生成', 'cloud': '云端生成', 'repair': '打印修复',
    'weights': '模型权重', 'planner': '本地规划模型', 'startup': '启动环境检查',
}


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
        self.case_lock = Lock()
        self.cases_file = directory / 'active-cases.json'
        self.case_directory = directory / 'cases'
        try:
            saved = json.loads(self.cases_file.read_text(encoding='utf-8'))
            self.cases = {key: value for key, value in saved.items()
                          if isinstance(key, str) and key.partition(':')[0] in COMPONENT_LABELS
                          and isinstance(value, str) and CASE_ID.fullmatch(value)}
        except (OSError, ValueError, AttributeError):
            self.cases = {}
        self.observations = {}

    def case_for(self, component, subject=None):
        key = f'{component}:{subject}' if subject else component
        with self.case_lock:
            if key not in self.cases:
                self.cases[key] = uuid4().hex
                self.save_cases()
            return self.cases[key]

    def active_case(self, component):
        with self.case_lock:
            return self.cases.get(component)

    def resolve_case(self, component, identifier, subject=None):
        key = f'{component}:{subject}' if subject else component
        with self.case_lock:
            if self.cases.get(key) == identifier:
                self.cases.pop(key, None)
                self.save_cases()

    def save_cases(self):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            write_json(self.cases_file, self.cases)
        except OSError:
            pass

    def scoped(self, case_id, component, **context):
        return diagnostic_scope(lambda event, fields: self.record_diagnostic(
            event, **{**context, 'component': component, 'case_id': case_id, **fields}))

    def record_diagnostic(self, event, **fields):
        if event in DIAGNOSTIC_EVENTS:
            self.record(event, **safe_fields(fields))

    def observe_check(self, slot, fields):
        clean = safe_fields(fields)
        with self.case_lock:
            last, count = self.observations.get(slot, ({}, 0))
            if last == clean:
                self.observations[slot] = (last, count + 1)
                return
            if count:
                self.record_diagnostic('diagnostic_check', **last, repeat_count=count)
            self.observations[slot] = (clean, 0)
            self.record_diagnostic('diagnostic_check', **clean)

    def flush_observations(self):
        with self.case_lock:
            for slot, (fields, count) in self.observations.items():
                if count:
                    self.record_diagnostic('diagnostic_check', **fields, repeat_count=count)
                    self.observations[slot] = (fields, 0)

    def record(self, event, **fields):
        now = datetime.now(timezone.utc)
        record = json.dumps({'time': now.isoformat(timespec='milliseconds'), 'event': event, **fields}, ensure_ascii=False)
        try:
            with self.lock:
                self.directory.mkdir(parents=True, exist_ok=True)
                with (self.directory / f'{now.date()}.jsonl').open('a', encoding='utf-8') as output:
                    output.write(record + '\n')
                if case_id := fields.get('case_id'):
                    if isinstance(case_id, str) and CASE_ID.fullmatch(case_id):
                        self.case_directory.mkdir(exist_ok=True)
                        with (self.case_directory / (case_id + '.jsonl')).open('a', encoding='utf-8') as output:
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

    def log_files(self):
        return [path for path in sorted(self.directory.glob('*.jsonl'))
                if LOG_FILENAME.fullmatch(path.name) and path.is_file() and not path.is_symlink()]

    def preview(self, component=None, errors_only=False, case_id=None):
        entries = []
        remaining = PREVIEW_BYTES * (16 if component or errors_only or case_id else 1)
        with self.lock:
            for path in reversed(self.preview_files(case_id)):
                with path.open('rb') as source:
                    size = source.seek(0, 2)
                    start = max(0, size - remaining)
                    whole_line = not start
                    if start:
                        source.seek(start - 1)
                        whole_line = source.read(1) == b'\n'
                    source.seek(start)
                    data = source.read(remaining)
                remaining -= len(data)
                if not whole_line:
                    fragment, separator, data = data.partition(b'\n')
                    start += len(fragment) + len(separator)
                recent = []
                for line in data.splitlines(keepends=True):
                    if line.endswith(b'\n'):
                        try:
                            item = json.loads(line)
                        except (ValueError, RecursionError):
                            pass
                        else:
                            if matches(item, component, errors_only, case_id):
                                recent.append({**item, 'key': f'{path.name}:{start}'})
                    start += len(line)
                entries = recent + entries
                if remaining <= 0 or len(entries) >= PREVIEW_LIMIT:
                    break
        return entries[-PREVIEW_LIMIT:]

    def preview_files(self, case_id):
        if isinstance(case_id, str) and CASE_ID.fullmatch(case_id):
            path = self.case_directory / (case_id + '.jsonl')
            if path.is_file() and not path.is_symlink():
                return [path]
        return self.log_files()

    def export(self, destination, case_id=None):
        target = Path(destination).resolve()
        if target.suffix.lower() != '.zip' or not target.parent.is_dir() or self.directory.resolve() in target.parents:
            raise ValueError('请选择日志目录以外的 ZIP 保存位置。')
        if case_id is not None and (not isinstance(case_id, str) or not CASE_ID.fullmatch(case_id)):
            raise ValueError('诊断编号无效。')
        self.flush_observations()
        self.record('activity_export', status='requested')
        with self.lock:
            files = [(path, path.stat().st_size) for path in self.preview_files(case_id)]
        if not files:
            raise ValueError('暂无可导出的本机日志。请检查数据目录是否可写。')
        entries = self.case_entries(files, case_id) if case_id else self.preview(errors_only=True)
        if case_id and not entries:
            raise ValueError('没有找到这次诊断的本机记录。')
        if case_id:
            related = dict.fromkeys(row['related_case_id'] for row in entries if 'related_case_id' in row)
            started = entries[0]['time']
            for identifier in list(related)[:12]:
                path = self.case_directory / (identifier + '.jsonl')
                if identifier != case_id and path.is_file() and not path.is_symlink():
                    entries.extend(row for row in self.case_entries([(path, path.stat().st_size)], identifier)
                                   if row['time'] >= started)
            entries.sort(key=lambda row: row['time'])
        with NamedTemporaryFile(dir=target.parent, prefix='.fablespool-activity-', suffix='.zip', delete=False) as output:
            staging = Path(output.name)
        try:
            with ZipFile(staging, 'w', ZIP_DEFLATED) as archive:
                if case_id:
                    archive.writestr('诊断摘要.md', diagnostic_summary(entries, case_id))
                    archive.writestr('故障时间线.jsonl', ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in entries))
                    snapshots = [row for row in entries if row['event'] == 'environment_snapshot']
                    archive.writestr('环境信息.json', json.dumps(snapshots, ensure_ascii=False, indent=2))
                    excerpts = {code for row in entries for code in row.get('evidence', ()) if code in TOOL_OUTPUT}
                    if excerpts:
                        archive.writestr('工具输出摘要.txt', '\n'.join(TOOL_OUTPUT[code][1] for code in sorted(excerpts)))
                for path, length in (() if case_id else files):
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
        return {'files': len(files) if not case_id else 3 + bool(excerpts)}

    def case_entries(self, files, case_id):
        entries = deque(maxlen=800)
        for path, length in files:
            with path.open('rb') as source:
                while source.tell() < length:
                    line = source.readline()
                    if not line or source.tell() > length:
                        break
                    try:
                        row = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if not matches(row, None, False, case_id):
                        continue
                    if row['event'] not in DIAGNOSTIC_EVENTS or not ISO_TIME.fullmatch(row['time']):
                        continue
                    entries.append({'time': row['time'], 'event': row['event'], **safe_fields(row)})
        return list(entries)


def matches(item, component, errors_only, case_id):
    if not isinstance(item, dict) or not isinstance(item.get('event'), str) or not isinstance(item.get('time'), str):
        return False
    category = item.get('component') or item.get('tool')
    return ((not case_id or item.get('case_id') == case_id) and (not component or category == component)
            and (not errors_only or is_failure(item)))


def is_failure(item):
    return (item.get('status') in ('error', 'failed', 'blocked', 'partial') or item.get('phase') == 'failed'
            or item.get('kind') == 'error')


def diagnostic_summary(entries, case_id):
    lines = ['# FableSpool 本机诊断', '']
    if case_id:
        lines += [f'诊断编号 {case_id}', '']
    failures = [item for item in entries if is_failure(item) and not item.get('repeat_count')]
    if not failures:
        lines.append('本次导出范围内没有记录到失败。')
    for row in failures[-12:]:
        safe = safe_fields(row)
        code = safe.get('error_code') or next(iter(safe.get('evidence', ())), '')
        label = COMPONENT_LABELS.get(safe.get('component', ''), '后台操作')
        phase = safe.get('previous_phase') or safe.get('stage') or safe.get('phase')
        title, action = ISSUES.get(code, ('操作未完成。', '查看时间线中的阶段和错误代码。'))
        lines += [f'- {label} · {phase or "未记录阶段"} · {code or "未分类"}。{title}', f'  {action}']
    last = next((safe_fields(item) for item in reversed(entries) if not item.get('repeat_count')), {})
    if case_id and last:
        lines += ['', f'最后记录状态 {last.get("status") or last.get("phase") or "已记录"}。']
    return '\n'.join(lines) + '\n'
