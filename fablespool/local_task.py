"""Isolate a desktop local task so a pause stops its Python and child processes."""

import json
import os
import signal
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic, sleep
from urllib.parse import quote, urlsplit

from .jobs import JobStore
from .support_diagnostics import diagnostic, diagnostic_scope, safe_fields, tool_evidence
from .workflow import Settings, TaskPause, WorkflowError, fetch, json_api, run_job


@contextmanager
def task_process_tree(process):
    if os.name != 'nt':
        try:
            yield
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        return

    import ctypes
    from ctypes import wintypes as win

    class BasicLimits(ctypes.Structure):
        _fields_ = [('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64),
                    ('flags', win.DWORD), ('min_working_set', ctypes.c_size_t),
                    ('max_working_set', ctypes.c_size_t), ('active_processes', win.DWORD),
                    ('affinity', ctypes.c_size_t), ('priority', win.DWORD), ('scheduling', win.DWORD)]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [('basic', BasicLimits), ('io_counters', ctypes.c_uint64 * 6),
                    ('process_memory', ctypes.c_size_t), ('job_memory', ctypes.c_size_t),
                    ('peak_process_memory', ctypes.c_size_t), ('peak_job_memory', ctypes.c_size_t)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, win.LPCWSTR]
    kernel.CreateJobObjectW.restype = win.HANDLE
    kernel.SetInformationJobObject.argtypes = [win.HANDLE, ctypes.c_int, ctypes.c_void_p, win.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [win.HANDLE, win.HANDLE]
    kernel.OpenProcess.argtypes = [win.DWORD, win.BOOL, win.DWORD]
    kernel.OpenProcess.restype = win.HANDLE
    kernel.CloseHandle.argtypes = [win.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        handle = kernel.OpenProcess(0x0101, False, process.pid)  # SET_QUOTA | TERMINATE
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not kernel.AssignProcessToJobObject(job, handle):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel.CloseHandle(handle)
        yield
    finally:
        kernel.CloseHandle(job)


def run_local_process(settings, store, job, stop):
    command = [sys.executable]
    if not getattr(sys, 'frozen', False):
        command += ['-m', 'fablespool.desktop']
    command += ['--workspace', str(store.root), '--local-job', job['id'], '--job-tools', str(settings.tools)]
    if settings.blender:
        command += ['--job-blender', settings.blender]
    if settings.freecad:
        command += ['--job-freecad', settings.freecad]
    with TemporaryDirectory(prefix='job-diagnostics-', dir=store.root) as scratch, TemporaryFile(dir=scratch) as stderr:
        journal = Path(scratch) / 'stages.jsonl'
        command += ['--job-diagnostics', str(journal)]
        offset = 0
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=stderr, start_new_session=os.name != 'nt',
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
            try:
                with task_process_tree(process):
                    process.stdin.write(b'1')
                    process.stdin.close()
                    while process.poll() is None:
                        offset = replay_child_log(journal, offset)
                        if stop.is_set() or store.get(job['id'])['status'] == 'pausing':
                            break
                        stop.wait(.2)
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                replay_child_log(journal, offset)
        if not stop.is_set() and store.get(job['id'])['status'] == 'running':
            size = stderr.seek(0, 2)
            stderr.seek(max(0, size - 16384))
            diagnostic('job_result', status='failed', phase='worker_exit', error_code='worker_exit',
                       exit_code=process.returncode, evidence=tool_evidence(stderr.read(16384)))
    if not stop.is_set() and store.get(job['id'])['status'] == 'running':
        raise RuntimeError('本地生成进程未完成任务。')


def replay_child_log(path, offset):
    try:
        with path.open('rb') as source:
            source.seek(offset)
            for line in source:
                if not line.endswith(b'\n'):
                    break
                offset += len(line)
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and isinstance(entry.get('event'), str):
                    diagnostic(entry['event'], **safe_fields(entry))
    except OSError:
        pass
    return offset


def run_local_child(args):
    # The parent releases the child only after its subprocess tree can be stopped.
    if sys.stdin.buffer.read(1) != b'1':
        return
    store = JobStore(args.workspace)
    job = store.get(args.local_job)
    if job['request']['mode'] != 'local' or job['status'] != 'running':
        return
    settings = Settings(tools=args.job_tools, default_comfy_port=18188)
    settings.blender = args.job_blender
    settings.freecad = args.job_freecad
    def record_child(event, fields):
        if args.job_diagnostics is not None:
            try:
                with args.job_diagnostics.open('a', encoding='utf-8', newline='\n') as output:
                    output.write(json.dumps({'event': event, **fields}, ensure_ascii=False) + '\n')
            except OSError:
                pass

    with diagnostic_scope(record_child):
        try:
            run_job(settings, store, job, lane='local')
        except TaskPause:
            pass


def comfy_checkpoints(details):
    yield details
    yield from (entry for entry in details.get('precision_candidates', {}).values() if isinstance(entry, dict))


def cancel_comfy(settings, job, stop_owned_server):
    checkpoints = tuple(comfy_checkpoints(job['details']))
    prompts = {entry[key] for entry in checkpoints for key in ('comfy_pending_id', 'comfy_prompt_id') if entry.get(key)}
    if not prompts:
        return

    def is_ours(item):
        return isinstance(item, list) and len(item) >= 2 and isinstance(item[1], str) and (
            item[1] in prompts or len(item) > 3 and isinstance(item[3], dict) and item[3].get('client_id') == job['id'])

    def post(route, payload):
        fetch(settings.comfy + route, json.dumps(payload).encode('utf-8'),
              {'Content-Type': 'application/json'}, local=True, timeout=2)

    deadline = monotonic() + 5
    idle = 0
    targeted_cancel = None
    while monotonic() < deadline:
        try:
            queue = json_api(settings.comfy + '/queue', local=True, timeout=2)
        except WorkflowError as error:
            if error.code == 'endpoint_unreachable':
                endpoint = urlsplit(settings.comfy)
                try:
                    with socket.create_connection((endpoint.hostname, endpoint.port or 80), timeout=.5):
                        pass
                except ConnectionRefusedError:
                    return
            raise
        running, pending = queue.get('queue_running'), queue.get('queue_pending')
        if not isinstance(running, list) or not isinstance(pending, list):
            raise ValueError('ComfyUI 没有返回有效的任务队列。')
        waiting = [item[1] for item in pending if is_ours(item)]
        if waiting:
            post('/queue', {'delete': waiting})
        active = [item[1] for item in running if is_ours(item)]
        if active and all(is_ours(item) for item in running + pending) and stop_owned_server():
            return
        if active and targeted_cancel is None:
            system = json_api(settings.comfy + '/system_stats', local=True, timeout=2).get('system') or {}
            version = str(system.get('comfyui_version', '')).split('.')
            targeted_cancel = len(version) >= 2 and all(part.isdecimal() for part in version[:2]) and (
                tuple(map(int, version[:2])) >= (0, 47))
        if targeted_cancel:
            for prompt in active:
                post('/api/jobs/' + quote(prompt, safe='') + '/cancel', {})
        if not active and not waiting:
            idle += 1
            if idle >= 3:
                return
        else:
            idle = 0
        sleep(.25)
    raise ValueError('ComfyUI 仍在执行此任务，正在等待停止确认。')
