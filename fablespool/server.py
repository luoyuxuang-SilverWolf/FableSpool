import argparse
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryFile
from threading import Event, Thread
from urllib.parse import quote, urlsplit
from zipfile import ZIP_DEFLATED, ZipFile

from .api_errors import ApiError
from .artifacts import MANIFEST, available_artifacts, copy_verified, delivery_checks
from .cloud_settings import CloudSettings
from .jobs import JobStore
from .local_services import local_services
from .workbench import CLOUD_HISTORY_PATH, CLOUD_SETTINGS_PATH, JOB_PATH, Workbench, can_bundle, job_asset
from .workflow import Settings, run_job


WEB = Path(os.path.abspath(__file__)).parent / 'web'
PUBLIC = {'/': 'index.html', '/style.css': 'style.css', '/tokens.css': 'tokens.css',
          '/motion.css': 'motion.css', '/app.js': 'app.js', '/motion.js': 'motion.js', '/client.js': 'client.js',
          '/settings.js': 'settings.js', '/local-models.js': 'local-models.js',
          '/sample-print.webp': 'sample-print.webp', '/plex-sans.woff2': 'plex-sans.woff2',
          '/plex-mono.woff2': 'plex-mono.woff2', '/extensions': 'extensions.html', '/extensions.js': 'extensions.js',
          '/vendor/model-viewer.min.js': 'vendor/model-viewer.min.js'}
STATIC_MIME = {'.webp': 'image/webp', '.woff2': 'font/woff2', '.glb': 'model/gltf-binary'}
HEALTH_PATH = '/api/health'


def instance_identity(root):
    path = os.path.normcase(os.path.realpath(root))
    return {'service': 'FableSpool', 'instance': hashlib.sha256(os.fsencode(path)).hexdigest()}


def running_instance(port, identity):
    connection = HTTPConnection('127.0.0.1', port, timeout=.5)
    try:
        connection.request('GET', HEALTH_PATH)
        response = connection.getresponse()
        return response.status == 200 and json.loads(response.read(4096)) == identity
    except (OSError, HTTPException):
        return None
    except ValueError:
        return False
    finally:
        connection.close()


def start_background(port, data, open_browser):
    root = Path(data).resolve()
    identity = instance_identity(root)
    address = 'http://127.0.0.1:{}'.format(port)
    log_path = root / 'workbench.log'
    kind = running_instance(port, identity)
    if kind is None:
        try:
            root.mkdir(parents=True, exist_ok=True)
            command = [sys.executable, '-u', '-m', 'fablespool.server', '--port', str(port), '--data', str(root)]
            detached = ({'creationflags': subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
                        if os.name == 'nt' else {'start_new_session': True})
            with log_path.open('ab') as output:
                child = subprocess.Popen(command, cwd=str(Path.cwd().resolve()), stdin=subprocess.DEVNULL, stdout=output,
                                         stderr=subprocess.STDOUT, **detached)
        except OSError as error:
            raise SystemExit('无法启动 FableSpool：{}'.format(error)) from None
        deadline = time.monotonic() + 20
        while kind is None and time.monotonic() < deadline:
            if child.poll() is not None:
                # Another simultaneous launch may be about to serve the same address.
                deadline = min(deadline, time.monotonic() + 3)
            time.sleep(.15)
            kind = running_instance(port, identity)
    if kind is False:
        raise SystemExit('端口 {} 已被其他程序或另一份 FableSpool 占用。'.format(port))
    if kind is None:
        raise SystemExit('FableSpool 未能启动，请查看日志：{}'.format(log_path))
    print('FableSpool  ' + address, flush=True)
    if open_browser and not webbrowser.open(address):
        raise SystemExit('工作台已启动，请在浏览器打开 ' + address)


def handler_for(store, settings, cloud=None):
    identity = instance_identity(store.root)
    workbench = Workbench(store, settings, cloud)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def local_host(self):
            return self.headers.get('Host') in ('127.0.0.1:{}'.format(self.server.server_port),
                                                'localhost:{}'.format(self.server.server_port))

        def send_json(self, value, status=200):
            data = json.dumps(value, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def serve_file(self, path, download=False, expected=None):
            if not path.is_file():
                return self.send_json({'error': '文件尚未生成。'}, 404)
            mime = STATIC_MIME.get(path.suffix) or mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
            if path.suffix in ('.html', '.css', '.js'):
                mime += '; charset=utf-8'
            attachment = 'attachment; filename="{}"'.format(path.name) if download and path.suffix != '.png' else None
            with path.open('rb') as file:
                if expected is None:
                    return self.stream_file(file, mime, attachment)
                with TemporaryFile(dir=str(path.parent)) as verified:
                    copy_verified(file, verified, expected, path.name)
                    verified.seek(0)
                    return self.stream_file(verified, mime, attachment)

        def stream_file(self, file, mime, attachment):
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(os.fstat(file.fileno()).st_size))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            if attachment:
                self.send_header('Content-Disposition', attachment)
            self.end_headers()
            try:
                shutil.copyfileobj(file, self.wfile)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def serve_bundle(self, directory, job):
            files = available_artifacts(directory, job)
            if not can_bundle(job, files):
                return self.send_json({'error': '资产完整输出后可打包下载。'}, 409)
            try:
                package = TemporaryFile(dir=str(directory))
            except OSError:
                return self.send_json({'error': '无法创建模型压缩包。'}, 500)
            with package:
                try:
                    checks = delivery_checks(directory, job) if MANIFEST in files else {}
                    with ZipFile(package, 'w', compression=ZIP_DEFLATED, compresslevel=1) as archive:
                        for name in files:
                            with (directory / name).open('rb') as source, archive.open(name, 'w', force_zip64=True) as target:
                                copy_verified(source, target, checks.get(name), name)
                    package.seek(0)
                except OSError:
                    return self.send_json({'error': '读取资产或生成压缩包时出错。'}, 500)
                title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', job['request']['title']).strip(' .') or 'model'
                attachment = "attachment; filename=\"fablespool-{}.zip\"; filename*=UTF-8''{}".format(
                    job['id'][:8], quote(title + '.zip', safe=''))
                return self.stream_file(package, 'application/zip', attachment)

        def do_GET(self):
            if not self.local_host():
                return self.send_json({'error': '仅支持本机访问。'}, 403)
            target = urlsplit(self.path)
            route = target.path
            if route in PUBLIC:
                return self.serve_file(WEB / PUBLIC[route])
            if route == HEALTH_PATH:
                return self.send_json(identity)
            match = JOB_PATH.fullmatch(route)
            try:
                if match and match[2] and match[2] != 'live':
                    job_id, action = match.groups()
                    job = store.get(job_id)
                    directory = store.directory(job_id)
                    if action == 'bundle':
                        return self.serve_bundle(directory, job)
                    path = job_asset(directory, job, action)
                    if path is not None:
                        download = action.startswith('artifacts/')
                        expected = delivery_checks(directory, job).get(path.name) if download and path.suffix != '.png' else None
                        return self.serve_file(path, download=download, expected=expected)
                value, status = workbench.request(self.path)
                return self.send_json(value, status)
            except KeyError:
                return self.send_json(ApiError('任务不存在。', 'not_found').public(), 404)
            except ApiError as error:
                return self.send_json(error.public(), error.status)
            except ValueError as error:
                return self.send_json(ApiError(str(error)).public(), 400)
            except (OSError, TypeError, AttributeError):
                return self.send_json(ApiError('暂时无法读取任务文件。', 'asset_read_failed').public(), 500)

        def do_POST(self):
            origin = self.headers.get('Origin')
            if not self.local_host() or (origin and origin != 'http://' + self.headers.get('Host', '')):
                return self.send_json({'error': '仅支持本机访问。'}, 403)
            if self.headers.get_content_type() != 'application/json':
                return self.send_json({'error': '仅接受 JSON。'}, 415)
            route = urlsplit(self.path).path
            detail_route = route == CLOUD_HISTORY_PATH + '/detail'
            cloud_route = detail_route or route in (CLOUD_SETTINGS_PATH, CLOUD_SETTINGS_PATH + '/test')
            if detail_route and not origin:
                return self.send_json({'error': '请在本机工作台中查看明文详情。'}, 403)
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 1 <= size <= (8192 if cloud_route else 29 * 1024 * 1024):
                    return self.send_json({'error': '请求数据为空或超过容量上限。'}, 413)
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError('请求应为一个 JSON 对象。')
                value, status = workbench.request(route, body)
                return self.send_json(value, status)
            except ApiError as error:
                return self.send_json(error.public(), error.status)
            except KeyError:
                return self.send_json(ApiError('任务不存在。', 'not_found').public(), 404)
            except (UnicodeError, json.JSONDecodeError):
                return self.send_json({'error': 'JSON 请求或本地工作流格式不正确。'}, 400)
            except ValueError as error:
                return self.send_json(ApiError(str(error)).public(), 400)
            except OSError:
                if cloud_route:
                    return self.send_json({'error': '无法保存云端配置，请检查当前 Windows 账户和数据目录权限。'}, 500)
                return self.send_json({'error': '读取配置或保存文件时出错。'}, 500)
            return self.send_json({'error': '页面不存在。'}, 404)

    return Handler


def process_jobs(store, settings, stop, cloud=None):
    while not stop.is_set():
        job = store.claim()
        if job is None:
            stop.wait(0.35)
        else:
            run_job(cloud.effective() if cloud else settings, store, job)


@contextmanager
def worker_lock(root):
    with (root / 'worker.lock').open('a+b') as lock:
        try:
            if os.name == 'nt':
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit('此数据目录已有一个 FableSpool 实例。') from None
        yield


def main():
    parser = argparse.ArgumentParser(description='启动本机 FableSpool 控制面板')
    parser.add_argument('--port', type=int, default=7410)
    parser.add_argument('--data', default='data')
    parser.add_argument('--open', action='store_true', help='在默认浏览器打开控制面板')
    parser.add_argument('--background', action='store_true', help='在后台启动或重新打开已有工作台')
    args = parser.parse_args()
    if args.background:
        if not 1 <= args.port <= 65535:
            parser.error('后台启动端口必须在 1–65535 之间。')
        return start_background(args.port, args.data, args.open)
    bundled_sdk = WEB.parents[1] / 'data' / 'tools' / 'cloud-sdk'
    if (bundled_sdk / 'tencentcloud' / 'ai3d').is_dir():
        sys.path.insert(0, str(bundled_sdk))
    settings = Settings()
    store = JobStore(args.data)
    cloud = CloudSettings(store.root, settings)
    stop = Event()
    with worker_lock(store.root), ThreadingHTTPServer(
            ('127.0.0.1', args.port), handler_for(store, settings, cloud)) as server, local_services(settings):
        store.recover()
        worker = Thread(target=process_jobs, args=(store, settings, stop, cloud), daemon=True)
        worker.start()
        address = 'http://127.0.0.1:{}'.format(server.server_port)
        print('FableSpool  ' + address, flush=True)
        if args.open:
            webbrowser.open(address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()


if __name__ == '__main__':
    main()
