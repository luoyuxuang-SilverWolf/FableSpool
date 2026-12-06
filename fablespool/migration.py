"""Copy a stopped workbench into a desktop database without scheduling its jobs."""

import hashlib
import json
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Lock, Thread
from uuid import uuid4

from .artifacts import (FINAL_STATES, MANIFEST, available_artifacts, file_digest, file_size,
                        required_outputs, validate_snapshot, write_json)
from .desktop import DesktopWorkspace, job_id, within
from .jobs import SUPPORTED_JOB, JobStore, register_job_filter, timestamp
from .queue_runner import worker_lock


ROW = 'id, created_at, updated_at, request, models, status, stage, details, error'
STATES = {*FINAL_STATES, 'queued', 'running', 'blocked', 'failed', 'paused', 'pausing'}
OWNER = '.fablespool-import.json'
ASSET_WARNING = '发布资产缺失或未通过校验。'
INPUT_WARNING = '原始任务快照或参考图缺失或未通过校验。'


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode('utf-8')).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def normal(path):
    info = path.lstat()
    if path.is_symlink() or getattr(info, 'st_file_attributes', 0) & 1024:
        raise ValueError('任务目录含有链接或重解析点，请复制为普通文件后再迁移。')
    return info


def file_index(directory):
    if not directory.exists():
        return {}
    normal(directory)
    result = {}
    def walk_error(error):
        raise error

    for parent, dirs, files in os.walk(directory, onerror=walk_error):
        dirs[:] = sorted(name for name in dirs if name != '__pycache__')
        for name in dirs:
            normal(Path(parent) / name)
        for name in sorted(files):
            if name == OWNER or name.endswith('.tmp'):
                continue
            file = Path(parent) / name
            info = normal(file)
            if not file.is_file():
                raise ValueError('任务目录含有无法复制的文件。')
            result[file.relative_to(directory).as_posix()] = [info.st_size, info.st_mtime_ns]
    return result


def verify_job(directory, job):
    warnings = []
    try:
        for relative in job['request']['source_views'].values():
            if Path(relative).is_absolute() or '..' in Path(relative).parts:
                raise ValueError('invalid reference path')
            if not file_size(within(directory, directory / relative)):
                raise ValueError('missing reference')
        validate_snapshot(directory, job)
    except (ValueError, OSError, KeyError, TypeError):
        warnings.append(INPUT_WARNING)
    manifest = directory / MANIFEST
    if manifest.exists():
        try:
            outputs = {entry['name']: entry for entry in read_json(manifest)['outputs']}
            for name in required_outputs(job['request']):
                path = directory / name
                if not file_size(path) or file_digest(path) != outputs[name]['sha256']:
                    raise ValueError('invalid output')
            if MANIFEST not in available_artifacts(directory, job):
                raise ValueError('invalid manifest')
        except (ValueError, OSError, KeyError, TypeError):
            manifest.replace(directory / 'migration-invalid-artifacts.json')
            write_json(manifest, {})
            warnings.append(ASSET_WARNING)
    elif job['status'] in FINAL_STATES and not set(required_outputs(job['request'])).issubset(
            available_artifacts(directory, job)):
        warnings.append(ASSET_WARNING)
    return warnings


class Migration:
    def __init__(self, store, cloud, queue_lock):
        self.store, self.cloud, self.queue_lock = store, cloud, queue_lock
        self.root = store.root / '.migrations'
        self.active = self.root / 'active.json'
        self.selection = None
        self.thread = None
        self.action_lock = Lock()
        self.status_lock = Lock()

    def perform(self, action, **arguments):
        if not self.action_lock.acquire(blocking=False):
            raise ValueError('数据迁移正在处理另一项操作，请稍后重试。')
        try:
            return action(**arguments)
        finally:
            self.action_lock.release()

    def batch(self):
        with self.status_lock:
            return read_json(self.active) if self.active.is_file() else None

    def write_batch(self, batch):
        with self.status_lock:
            write_json(self.active, batch)

    def inspect(self, directory):
        root = Path(directory).resolve(strict=True)
        if root == self.store.root.resolve() or self.store.root.resolve() in root.parents:
            raise ValueError('请选择旧工作台的 data 目录。')
        result, _, _ = self.inventory(root)
        self.selection = (root, result['token'])
        return result

    def inventory(self, root):
        with DesktopWorkspace.connect(root) as source, self.store.connection() as target:
            rows = [dict(row) for row in source.execute('SELECT ' + ROW + ' FROM jobs WHERE ' + SUPPORTED_JOB + ' ORDER BY id')]
            entries, counts = {}, dict(new=0, duplicates=0, missing=0, held=0)
            conflicts, size = [], 0
            existing = {row['id']: dict(row) for row in target.execute('SELECT ' + ROW + ' FROM jobs')}
            source_runs = root / 'runs'
            if source_runs.exists():
                normal(source_runs)
            for row in rows:
                identifier = job_id(row['id'])
                job = JobStore.record(row)
                if job['status'] not in STATES or job['request'].get('kind') not in ('figurine', 'dimension'):
                    raise ValueError('旧库中有无法识别的任务状态或类型。')
                source_run = source_runs / identifier
                files = file_index(source_run)
                destination = self.store.directory(identifier)
                current = existing.get(identifier)
                if current or destination.exists():
                    if current == row and files.keys() == file_index(destination).keys() and all(
                            file_size(source_run / name) == file_size(destination / name)
                            and file_digest(source_run / name) == file_digest(destination / name) for name in files):
                        counts['duplicates'] += 1
                    else:
                        conflicts.append(identifier)
                    continue
                entries[identifier] = files
                counts['new'] += 1
                counts['held'] += job['status'] not in FINAL_STATES
                missing = not files or any(relative not in files for relative in job['request']['source_views'].values())
                if job['status'] in FINAL_STATES:
                    missing |= not set(required_outputs(job['request'])).issubset(files)
                counts['missing'] += missing
                size += sum(info[0] for info in files.values())
            source_settings = within(root, root / self.cloud.path.name)
            config_hash = file_digest(source_settings) if source_settings.is_file() else None
            token = fingerprint([rows, entries, conflicts, config_hash])
            return {'source': str(root), 'token': token, 'total': len(rows), **counts, 'conflicts': conflicts,
                    'bytes': size, 'free_bytes': shutil.disk_usage(self.store.root).free,
                    'settings': bool(config_hash)}, rows, entries

    def status(self):
        batch = self.batch()
        busy = bool(self.thread and self.thread.is_alive())
        if batch:
            batch.pop('token', None)
            phase = batch['phase']
            batch.update(can_resume=not busy and phase in ('copy', 'publish', 'rollback'),
                         can_discard=not busy and phase == 'copy', rollback_available=not busy and phase == 'complete')
        return {'workspace': str(self.store.root.parent), 'tools': str(self.cloud.base.tools),
                'free_bytes': shutil.disk_usage(self.store.root).free,
                'busy': busy, 'batch': batch}

    def begin(self, token, import_settings=False, skip_conflicts=False):
        if not self.selection or self.selection[1] != token:
            raise ValueError('请先扫描要迁移的旧数据目录。')
        current = self.status()
        if current['busy'] or current['batch'] and current['batch']['phase'] not in ('complete', 'rolled_back', 'abandoned'):
            raise ValueError('请先完成或继续上一次迁移。')
        source, _ = self.selection
        preview, _, _ = self.inventory(source)
        if preview['token'] != token:
            raise ValueError('旧工作台或目标数据有变动，请重新扫描。')
        if preview['conflicts'] and skip_conflicts is not True:
            raise ValueError('请确认保留现有记录并跳过编号冲突的任务。')
        self.root.mkdir(exist_ok=True)
        batch = {'id': uuid4().hex, 'source': str(source), 'token': token, 'started_at': timestamp(),
                 'phase': 'copy', 'total': preview['new'], 'verified': 0, 'import_settings': import_settings is True}
        (self.root / batch['id']).mkdir()
        self.write_batch(batch)
        self.launch(batch)
        return self.status()

    def resume(self):
        batch = self.batch()
        if not batch or batch['phase'] in ('complete', 'rolled_back', 'abandoned') or self.status()['busy']:
            raise ValueError('当前没有可继续的迁移。')
        self.launch(batch)
        return self.status()

    def discard(self):
        batch = self.batch()
        if not batch or batch['phase'] != 'copy' or self.status()['busy']:
            raise ValueError('当前没有可放弃的复制批次。')
        folder = self.path(batch)
        staged = folder / 'files'
        if staged.exists():
            normal(staged)
            shutil.rmtree(staged)
        batch['phase'] = 'abandoned'
        batch.pop('error', None)
        self.write_batch(batch)
        return self.status()

    def launch(self, batch):
        self.thread = Thread(target=self.run, args=(batch,), daemon=True)
        self.thread.start()

    def path(self, batch):
        return within(self.root, self.root / job_id(batch['id']))

    def run(self, batch):
        batch.pop('error', None)
        folder = self.path(batch)
        try:
            with self.queue_lock:
                with self.store.connection() as db:
                    active = db.execute("""SELECT 1 FROM jobs WHERE status IN ('running', 'pausing')
                        AND id NOT IN (SELECT job_id FROM migrated_jobs WHERE held=1) LIMIT 1""").fetchone()
                    if active:
                        raise ValueError('桌面端有正在生产的任务，结束后再继续迁移。')
                if batch['phase'] == 'rollback':
                    self.finish_rollback(batch, folder)
                    return
                if batch['phase'] == 'copy':
                    self.stage(batch, folder)
                self.publish(batch, folder)
        except (OSError, sqlite3.Error, KeyError, TypeError, ValueError, SystemExit) as error:
            if isinstance(error, SystemExit):
                message = '旧工作台仍在使用数据目录，请结束旧工作台服务后继续迁移。'
            elif isinstance(error, ValueError):
                message = str(error)
            else:
                message = '迁移暂未完成，请检查源文件、目录权限和可用空间后重试。'
            batch['error'] = message
            self.write_batch(batch)

    def stage(self, batch, folder):
        source = Path(batch['source']).resolve(strict=True)
        with worker_lock(source):
            preview, rows, entries = self.inventory(source)
            if preview['token'] != batch['token']:
                raise ValueError('源文件或目标记录在迁移期间发生变化。请放弃本次迁移后重新扫描。')
            snapshot = folder / 'source.sqlite3'
            with DesktopWorkspace.connect(source) as old, closing(sqlite3.connect(str(snapshot))) as frozen:
                register_job_filter(frozen)
                old.backup(frozen)
                with frozen:
                    frozen.execute('PRAGMA secure_delete = ON')
                    frozen.execute('DELETE FROM jobs WHERE NOT ' + SUPPORTED_JOB)
                if frozen.execute('PRAGMA quick_check').fetchone()[0] != 'ok' or frozen.execute('SELECT count(*) FROM jobs').fetchone()[0] != len(rows):
                    raise ValueError('旧任务数据库未通过完整性检查。')
            pending = folder / 'files'
            pending.mkdir(exist_ok=True)
            report = {'source_count': len(rows), 'imported': [], 'duplicates': preview['duplicates'],
                      'skipped_conflicts': preview['conflicts'], 'held': 0, 'warnings': {}}
            needed = sum(info[0] for files in entries.values() for info in files.values())
            for row in rows:
                identifier = row['id']
                if identifier not in entries:
                    continue
                copied = pending / identifier
                copied.mkdir(exist_ok=True)
                originals = entries[identifier]
                for name, info in originals.items():
                    original = within(source, source / 'runs' / identifier / name)
                    target = within(copied, copied / name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if not target.is_file() or target.stat().st_size != info[0] or file_digest(original) != file_digest(target):
                        if shutil.disk_usage(self.store.root).free < info[0]:
                            raise ValueError('目标磁盘空间不足，请释放空间后继续迁移。')
                        part = target.with_name(target.name + '.tmp')
                        shutil.copyfile(original, part)
                        if part.stat().st_size != info[0] or file_digest(part) != file_digest(original):
                            raise ValueError('复制文件未通过校验，请检查源目录后继续。')
                        part.replace(target)
                if file_index(source / 'runs' / identifier) != originals:
                    raise ValueError('复制期间检测到源文件变化，请放弃本批次后重新扫描。')
                warnings = verify_job(copied, JobStore.record(row))
                write_json(copied / OWNER, {'batch': batch['id']})
                report['imported'].append(identifier)
                report['held'] += row['status'] not in FINAL_STATES
                if warnings:
                    report['warnings'][identifier] = warnings
                batch['verified'] = len(report['imported'])
                self.write_batch(batch)
            if batch['import_settings'] and preview['settings']:
                shutil.copyfile(within(source, source / self.cloud.path.name), folder / 'source.dpapi')
            report['bytes'] = needed
            write_json(folder / 'report.json', report)
            batch['phase'] = 'publish'
            self.write_batch(batch)

    def publish(self, batch, folder):
        report = read_json(folder / 'report.json')
        with self.store.connection() as db, closing(sqlite3.connect(str(folder / 'source.sqlite3'))) as frozen:
            frozen.row_factory = sqlite3.Row
            register_job_filter(frozen)
            rows = {row['id']: row for row in frozen.execute('SELECT ' + ROW + ' FROM jobs WHERE ' + SUPPORTED_JOB)}
            if any(identifier not in rows for identifier in report['imported']):
                raise ValueError('迁移批次含有当前版本不支持的任务，请重新扫描。')
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM migration_batches WHERE id=?', (batch['id'],)).fetchone():
                for identifier in report['imported']:
                    target = self.store.directory(identifier)
                    staged = folder / 'files' / identifier
                    if db.execute('SELECT 1 FROM jobs WHERE id=?', (identifier,)).fetchone():
                        raise ValueError('发布期间发现相同任务编号，请检查当前记录。')
                    if not target.exists():
                        staged.rename(target)
                    if read_json(within(target, target / OWNER)) != {'batch': batch['id']}:
                        raise ValueError('目标目录已有其他任务文件，迁移已暂停。')
                    row = rows[identifier]
                    db.execute('INSERT INTO jobs (' + ROW + ') VALUES (?,?,?,?,?,?,?,?,?)', tuple(row))
                    db.execute('INSERT INTO migrated_jobs VALUES (?,?,?,?,?)', (identifier, batch['id'],
                               fingerprint(dict(row)), int(row['status'] not in FINAL_STATES),
                               json.dumps(report['warnings'].get(identifier, []))))
                db.execute('INSERT INTO migration_batches (id) VALUES (?)', (batch['id'],))
        report['settings'] = self.cloud.import_migration(folder)
        report['finished_at'] = timestamp()
        write_json(folder / 'report.json', report)
        batch.update(phase='complete', report=report)
        self.write_batch(batch)

    def rollback(self):
        batch = self.batch()
        if not batch or batch['phase'] != 'complete' or self.status()['busy']:
            raise ValueError('当前没有可撤销的已完成迁移。')
        with self.queue_lock, self.store.connection() as db:
            for row in db.execute('SELECT * FROM migrated_jobs WHERE batch_id=?', (batch['id'],)):
                current = db.execute('SELECT ' + ROW + ' FROM jobs WHERE id=?', (row['job_id'],)).fetchone()
                if current is None or fingerprint(dict(current)) != row['original_hash']:
                    raise ValueError('有已继续生产或修改过的迁移任务。请先备份桌面工作区，再切回旧工作台。')
            batch['phase'] = 'rollback'
            self.write_batch(batch)
            self.finish_rollback(batch, self.path(batch))
        return self.status()

    def finish_rollback(self, batch, folder):
        archive = folder / 'rollback-files'
        archive.mkdir(exist_ok=True)
        with self.store.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM jobs WHERE id IN (SELECT job_id FROM migrated_jobs WHERE batch_id=?)', (batch['id'],))
            db.execute('DELETE FROM migrated_jobs WHERE batch_id=?', (batch['id'],))
            db.execute('UPDATE migration_batches SET rolled_back=1 WHERE id=?', (batch['id'],))
        for identifier in batch['report']['imported']:
            path = self.store.directory(identifier)
            if path.exists() and read_json(within(path, path / OWNER)) == {'batch': batch['id']}:
                path.rename(archive / identifier)
        batch['report']['settings_rollback'] = self.cloud.rollback_migration(folder)
        batch['phase'] = 'rolled_back'
        write_json(folder / 'report.json', batch['report'])
        self.write_batch(batch)
