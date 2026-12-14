"""http.server 路由层：JSON API 与静态文件。"""

import json
import mimetypes
import os
import re
import sys
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config, db
from .manager import TaskError

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")


class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


TASK_ROUTE = re.compile(r"^/api/tasks/(\d+)$")
TASK_ACTION_ROUTE = re.compile(r"^/api/tasks/(\d+)/(start|stop|restart)$")
TASK_SUB_ROUTE = re.compile(r"^/api/tasks/(\d+)/(logs|logfile|source)$")
FILENAME_RE = re.compile(r'^[^/\\:*?"<>|\x00-\x1f]{1,80}\.py$')


def create_server(host, port, task_manager):
    class Handler(BaseHTTPRequestHandler):
        server_version = "CrawlerManager/1.0"
        protocol_version = "HTTP/1.1"
        mgr = task_manager

        # ---------- 基础输出 ----------
        def log_message(self, fmt, *args):
            pass

        def _json(self, payload, status=200):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _file(self, path, download=None):
            if not os.path.isfile(path):
                raise ApiError("文件不存在", 404)
            size = os.path.getsize(path)
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype == "application/javascript":
                if "charset" not in ctype:
                    ctype += "; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            if download:
                ascii_name = download.encode("ascii", "ignore").decode() or "download"
                quoted = urllib.parse.quote(download)
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quoted}',
                )
            self.end_headers()
            with open(path, "rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

        def _body(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise ApiError("Content-Length 不合法") from None
            if length <= 0:
                return b""
            if length > config.MAX_UPLOAD_BYTES + 4096:
                raise ApiError("请求体过大（上限 2MB）", 413)
            return self.rfile.read(length)

        def _json_body(self):
            body = self._body()
            if not body:
                return {}
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise ApiError("请求体不是合法 JSON") from None
            if not isinstance(payload, dict):
                raise ApiError("请求体格式不正确")
            return payload

        # ---------- 路由 ----------
        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_PUT(self):
            self._dispatch("PUT")

        def do_PATCH(self):
            self._dispatch("PATCH")

        def do_DELETE(self):
            self._dispatch("DELETE")

        def _dispatch(self, method):
            parsed = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(parsed.path)
            qs = {
                k: v[-1]
                for k, v in urllib.parse.parse_qs(parsed.query, keep_blank_values=True).items()
            }
            try:
                self._route(method, path, qs)
            except ApiError as exc:
                self._json({"error": str(exc)}, exc.status)
            except TaskError as exc:
                self._json({"error": str(exc)}, 400)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as exc:
                traceback.print_exc()
                try:
                    self._json({"error": f"服务器错误：{exc}"}, 500)
                except Exception:
                    pass

        def _route(self, method, path, qs):
            if method == "GET":
                if path in ("/", "/index.html"):
                    return self._file(os.path.join(config.STATIC_DIR, "index.html"))
                if path.startswith("/static/"):
                    return self._serve_static(path[len("/static/"):])
                if path == "/api/system":
                    return self._json(self.mgr.monitor.system(config.BASE_DIR))
                if path == "/api/tasks":
                    tasks = self.mgr.list_tasks()
                    running = sum(1 for t in tasks if t["status"] == "running")
                    return self._json({"tasks": tasks, "running": running, "total": len(tasks)})
                m = TASK_ROUTE.match(path)
                if m:
                    return self._json(self.mgr.detail(int(m.group(1))))
                m = TASK_SUB_ROUTE.match(path)
                if m:
                    return self._task_asset(int(m.group(1)), m.group(2), qs)
                if path == "/api/files":
                    return self._json({"files": self._list_outputs(qs.get("task"))})
                if path == "/api/download":
                    return self._download(qs.get("path") or "")
                raise ApiError("接口不存在", 404)

            if method == "PUT":
                if path == "/api/files":
                    return self._upload(qs)
                raise ApiError("接口不存在", 404)

            if method == "POST":
                m = TASK_ACTION_ROUTE.match(path)
                if m:
                    task_id, action = int(m.group(1)), m.group(2)
                    if action == "start":
                        return self._json(self.mgr.start(task_id))
                    if action == "stop":
                        return self._json(self.mgr.stop(task_id))
                    return self._json(self.mgr.restart(task_id))
                raise ApiError("接口不存在", 404)

            if method == "PATCH":
                m = TASK_ROUTE.match(path)
                if m:
                    return self._json(self.mgr.update(int(m.group(1)), self._json_body()))
                raise ApiError("接口不存在", 404)

            if method == "DELETE":
                m = TASK_ROUTE.match(path)
                if m:
                    return self._json(self.mgr.delete(int(m.group(1))))
                raise ApiError("接口不存在", 404)

            raise ApiError("方法不支持", 405)

        # ---------- 具体处理 ----------
        def _serve_static(self, rel):
            root = os.path.realpath(config.STATIC_DIR)
            full = os.path.realpath(os.path.join(root, rel))
            if not (full == root or full.startswith(root + os.sep)):
                raise ApiError("非法路径", 403)
            return self._file(full)

        def _task_asset(self, task_id, kind, qs):
            task = self.mgr.get(task_id)
            if kind == "logs":
                try:
                    lines = int(qs.get("tail") or 300)
                except ValueError:
                    lines = 300
                content, size = self.mgr.tail_log(task, lines)
                return self._json(
                    {"task_id": task_id, "name": task["name"], "content": content, "size": size}
                )
            if kind == "logfile":
                return self._file(self.mgr.log_path(task), download=task["name"] + ".log")
            return self._file(self.mgr.path_of(task), download=task["filename"])

        def _list_outputs(self, task_name=None):
            root = os.path.realpath(config.OUTPUT_DIR)
            base = root
            if task_name:
                base = os.path.realpath(os.path.join(root, task_name))
                if not (base == root or base.startswith(root + os.sep)):
                    raise ApiError("任务名称不合法", 403)
            if not os.path.isdir(base):
                return []
            entries = []
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
                for filename in sorted(filenames):
                    full = os.path.join(dirpath, filename)
                    try:
                        stat = os.stat(full)
                    except OSError:
                        continue
                    rel = os.path.relpath(full, root).replace(os.sep, "/")
                    entries.append(
                        {
                            "path": rel,
                            "name": rel.split("/")[-1],
                            "task": rel.split("/")[0],
                            "size": stat.st_size,
                            "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime)),
                        }
                    )
            entries.sort(key=lambda item: item["mtime"], reverse=True)
            return entries

        def _download(self, rel):
            root = os.path.realpath(config.OUTPUT_DIR)
            full = os.path.realpath(os.path.join(root, rel))
            if not (full == root or full.startswith(root + os.sep)):
                raise ApiError("非法路径", 403)
            return self._file(full, download=os.path.basename(full))

        def _upload(self, qs):
            name = (qs.get("name") or self.headers.get("X-Filename") or "").strip()
            if not name or name.startswith(".") or ".." in name or not FILENAME_RE.match(name):
                raise ApiError("文件名不合法：仅支持上传 UTF-8 编码的 .py 文件（不含路径）")
            body = self._body()
            if not body:
                raise ApiError("文件内容为空")
            try:
                text = body.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise ApiError("仅支持 UTF-8 编码的 Python 文件") from None
            if "\x00" in text:
                raise ApiError("文件包含非法字符")
            stem = name[:-3].strip()
            if not stem:
                raise ApiError("文件名不合法")

            existing = db.one("SELECT * FROM tasks WHERE name=?", (stem,))
            if existing and self.mgr.is_running(existing["id"]):
                raise ApiError("同名任务正在运行，请先停止再覆盖上传", 409)

            path = os.path.join(config.CRAWLER_DIR, name)
            tmp = path + ".uploading"
            with open(tmp, "wb") as fh:
                fh.write(body)
            os.replace(tmp, path)

            if existing:
                if existing["filename"] != name:
                    old = os.path.join(config.CRAWLER_DIR, existing["filename"])
                    if os.path.abspath(old) != os.path.abspath(path):
                        try:
                            os.remove(old)
                        except OSError:
                            pass
                    db.execute("UPDATE tasks SET filename=? WHERE id=?", (name, existing["id"]))
                return self._json({"task": self.mgr.view(self.mgr.get(existing["id"])), "replaced": True})

            task_id = db.execute(
                "INSERT INTO tasks(name, filename, mode, interval_min, autorestart, enabled, created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (stem, name, "continuous", 60, 1, 0, time.strftime("%Y-%m-%d %H:%M:%S")),
            )
            return self._json({"task": self.mgr.view(self.mgr.get(task_id)), "replaced": False})

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

        def handle_error(self, request, client_address):
            exc = sys.exc_info()[1]
            if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
                return
            super().handle_error(request, client_address)

    return Server((host, port), Handler)
