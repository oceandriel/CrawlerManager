"""任务进程管理：启停、定时调度、自动重启、日志落盘。"""

import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta

from . import config, db, monitor

AUTO_RESTART_BASE_DELAY = 5
AUTO_RESTART_MAX_DELAY = 120
FAST_FAIL_WINDOW = 30

TRIGGER_LABELS = {
    "manual": "手动启动",
    "schedule": "定时触发",
    "auto-restart": "自动重启",
    "restore": "服务恢复",
}


class TaskError(Exception):
    """可直接展示给用户的业务错误。"""


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_ts(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


class TaskManager:
    def __init__(self, mon=None):
        self._lock = threading.RLock()
        self._procs = {}          # task_id -> {proc, log, started, run_id}
        self._pending_restart = set()
        self._fail_streak = {}
        self._next_run = {}       # task_id -> datetime（定时任务）
        self._stop_evt = threading.Event()
        self.monitor = mon or monitor.SystemMonitor()
        self._scheduler = threading.Thread(
            target=self._scheduler_loop, name="cm-scheduler", daemon=True
        )
        self._scheduler.start()

    # ---------- 查询 ----------
    def get(self, task_id):
        task = db.one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if not task:
            raise TaskError("任务不存在")
        return task

    def path_of(self, task):
        return os.path.join(config.CRAWLER_DIR, task["filename"])

    def log_path(self, task):
        return os.path.join(config.LOG_DIR, task["name"] + ".log")

    def is_running(self, task_id):
        with self._lock:
            return task_id in self._procs

    def _status(self, task):
        if task["id"] in self._procs:
            return "running"
        if not task["enabled"]:
            return "stopped"
        if task["mode"] == "scheduled":
            return "waiting"
        if task["id"] in self._pending_restart:
            return "restarting"
        return "exited"

    def view(self, task):
        item = dict(task)
        item["mode_label"] = "定时执行" if task["mode"] == "scheduled" else "持续运行"
        entry = self._procs.get(task["id"])
        pid = entry["proc"].pid if entry else None
        item["pid"] = pid
        item["status"] = self._status(task)
        item["uptime"] = int(time.time() - entry["started"]) if entry else 0
        stats = self.monitor.process(pid) if pid else {"cpu": None, "rss_mb": None}
        item["cpu"] = stats["cpu"]
        item["rss_mb"] = stats["rss_mb"]
        item["next_run"] = None
        if item["status"] == "waiting":
            nxt = self._next_run.get(task["id"])
            if nxt is None:
                last = _parse_ts(task["last_start"])
                nxt = (last or datetime.now()) + timedelta(minutes=max(1, task["interval_min"]))
            item["next_run"] = nxt.strftime("%Y-%m-%d %H:%M:%S")
        item["log_size"] = self._log_size(task)
        item["output_dir"] = os.path.join(config.OUTPUT_DIR, task["name"])
        item["fail_streak"] = self._fail_streak.get(task["id"], 0)
        return item

    def list_tasks(self):
        return [self.view(t) for t in db.query("SELECT * FROM tasks ORDER BY id DESC")]

    def detail(self, task_id):
        task = self.get(task_id)
        data = self.view(task)
        data["runs"] = db.query(
            "SELECT * FROM runs WHERE task_id=? ORDER BY id DESC LIMIT 20", (task_id,)
        )
        data["log_path"] = self.log_path(task)
        return data

    def _log_size(self, task):
        try:
            return os.path.getsize(self.log_path(task))
        except OSError:
            return 0

    def tail_log(self, task, lines=300):
        path = self.log_path(task)
        try:
            size = os.path.getsize(path)
        except OSError:
            return "", 0
        with open(path, "rb") as fh:
            fh.seek(max(0, size - config.LOG_TAIL_BYTES))
            text = fh.read().decode("utf-8", "replace")
        rows = text.splitlines()[-max(1, min(lines, 2000)):]
        return "\n".join(rows), size

    # ---------- 启动 / 停止 ----------
    def _spawn(self, task, trigger):
        with self._lock:
            if task["id"] in self._procs:
                return
            script = self.path_of(task)
            if not os.path.isfile(script):
                raise TaskError(f"爬虫文件不存在：{task['filename']}")
            out_dir = os.path.join(config.OUTPUT_DIR, task["name"])
            os.makedirs(out_dir, exist_ok=True)
            os.makedirs(config.LOG_DIR, exist_ok=True)
            log_fh = open(self.log_path(task), "ab")
            header = (
                "\n" + "=" * 62 + "\n"
                f"[{_now()}] 启动 · 触发方式：{TRIGGER_LABELS.get(trigger, trigger)}\n"
                + "=" * 62 + "\n"
            )
            log_fh.write(header.encode("utf-8"))
            log_fh.flush()

            env = os.environ.copy()
            env.update(
                {
                    "PYTHONUNBUFFERED": "1",
                    "CM_TASK_NAME": task["name"],
                    "CM_OUTPUT_DIR": out_dir,
                    "CM_LOG_DIR": config.LOG_DIR,
                    "CM_CRAWLER_DIR": config.CRAWLER_DIR,
                }
            )
            kwargs = {
                "cwd": config.CRAWLER_DIR,
                "stdin": subprocess.DEVNULL,
                "stdout": log_fh,
                "stderr": subprocess.STDOUT,
                "env": env,
            }
            if os.name == "nt":
                kwargs["creationflags"] = (
                    subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                )
            else:
                kwargs["start_new_session"] = True
            try:
                proc = subprocess.Popen([sys.executable, "-u", script], **kwargs)
            except Exception as exc:
                log_fh.write(f"[{_now()}] 启动失败：{exc}\n".encode("utf-8"))
                log_fh.close()
                raise TaskError(f"启动失败：{exc}") from exc

            run_id = db.execute(
                "INSERT INTO runs(task_id, started_at) VALUES(?,?)", (task["id"], _now())
            )
            db.execute(
                "UPDATE tasks SET last_start=?, run_count=run_count+1 WHERE id=?",
                (_now(), task["id"]),
            )
            self._procs[task["id"]] = {
                "proc": proc,
                "log": log_fh,
                "started": time.time(),
                "run_id": run_id,
            }
            if task["mode"] == "scheduled":
                self._next_run[task["id"]] = datetime.now() + timedelta(
                    minutes=max(1, task["interval_min"])
                )
        threading.Thread(
            target=self._watch,
            args=(task["id"], proc, log_fh, run_id, time.time()),
            name=f"cm-watch-{task['id']}",
            daemon=True,
        ).start()

    def _append_note(self, task, text):
        try:
            with open(self.log_path(task), "ab") as fh:
                fh.write(f"[{_now()}] {text}\n".encode("utf-8"))
        except OSError:
            pass

    def _watch(self, task_id, proc, log_fh, run_id, started):
        code = proc.wait()
        if code is not None and code > 0x7FFFFFFF:
            code -= 0x100000000  # Windows 强制结束的退出码转为负数
        uptime = time.time() - started
        with self._lock:
            self._procs.pop(task_id, None)
        try:
            log_fh.write(f"[{_now()}] 进程退出，退出码 {code}，运行 {int(uptime)} 秒\n".encode("utf-8"))
            log_fh.close()
        except (OSError, ValueError):
            pass
        db.execute(
            "UPDATE runs SET ended_at=?, exit_code=? WHERE id=?", (_now(), code, run_id)
        )
        db.execute(
            "UPDATE tasks SET last_exit=?, last_exit_code=? WHERE id=?",
            (_now(), code, task_id),
        )

        task = db.one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if not task or not task["enabled"]:
            self._fail_streak.pop(task_id, None)
            return
        if task["mode"] == "scheduled":
            return
        if not task["autorestart"]:
            self._append_note(task, "自动重启已关闭，进程退出后不再拉起")
            return

        streak = 0 if uptime >= FAST_FAIL_WINDOW else self._fail_streak.get(task_id, 0) + 1
        self._fail_streak[task_id] = streak
        delay = min(AUTO_RESTART_BASE_DELAY * (2 ** max(0, streak - 1)), AUTO_RESTART_MAX_DELAY)
        if streak:
            self._append_note(task, f"进程快速退出（{int(uptime)}s），{delay} 秒后自动重启（连续第 {streak} 次）")
        else:
            self._append_note(task, f"{delay} 秒后自动重启")
        with self._lock:
            self._pending_restart.add(task_id)

        deadline = time.time() + delay
        while time.time() < deadline:
            if self._stop_evt.is_set():
                self._pending_restart.discard(task_id)
                return
            fresh = db.one("SELECT enabled FROM tasks WHERE id=?", (task_id,))
            if not fresh or not fresh["enabled"]:
                self._pending_restart.discard(task_id)
                return
            time.sleep(0.5)

        with self._lock:
            self._pending_restart.discard(task_id)
        fresh = db.one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if not fresh or not fresh["enabled"] or task_id in self._procs:
            return
        try:
            self._spawn(fresh, "auto-restart")
        except TaskError as exc:
            self._append_note(fresh, f"自动重启失败：{exc}")

    def start(self, task_id):
        task = self.get(task_id)
        db.execute("UPDATE tasks SET enabled=1 WHERE id=?", (task_id,))
        task = self.get(task_id)
        if task["mode"] == "scheduled":
            self._next_run.setdefault(task_id, datetime.now())
        try:
            self._spawn(task, "manual")
        except TaskError:
            db.execute("UPDATE tasks SET enabled=0 WHERE id=?", (task_id,))
            raise
        self._fail_streak.pop(task_id, None)
        return self.view(self.get(task_id))

    def _kill_tree(self, proc):
        if proc.poll() is not None:
            return
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except Exception:
                try:
                    proc.kill()
                except OSError:
                    pass
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except ProcessLookupError:
            return
        except OSError:
            try:
                proc.terminate()
            except OSError:
                return
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass

    def stop(self, task_id, disable=True):
        self.get(task_id)
        if disable:
            db.execute("UPDATE tasks SET enabled=0 WHERE id=?", (task_id,))
        self._next_run.pop(task_id, None)
        self._pending_restart.discard(task_id)
        with self._lock:
            entry = self._procs.get(task_id)
        if entry:
            self._kill_tree(entry["proc"])
            deadline = time.time() + 10
            while time.time() < deadline and entry["proc"].poll() is None:
                time.sleep(0.1)
            if entry["proc"].poll() is None:
                try:
                    entry["proc"].kill()
                except OSError:
                    pass
            deadline = time.time() + 5
            while time.time() < deadline and task_id in self._procs:
                time.sleep(0.05)
        return self.view(self.get(task_id))

    def restart(self, task_id):
        self.get(task_id)
        if task_id in self._procs:
            self.stop(task_id, disable=False)
        db.execute("UPDATE tasks SET enabled=1 WHERE id=?", (task_id,))
        self._fail_streak.pop(task_id, None)
        self._next_run.pop(task_id, None)
        return self.start(task_id)

    # ---------- 配置 / 删除 ----------
    def update(self, task_id, payload):
        task = self.get(task_id)
        mode = payload.get("mode", task["mode"])
        if mode not in ("continuous", "scheduled"):
            raise TaskError("运行模式不合法")
        try:
            interval = int(payload.get("interval_min", task["interval_min"]))
        except (TypeError, ValueError):
            raise TaskError("定时间隔必须是整数（分钟）") from None
        if not 1 <= interval <= 1440:
            raise TaskError("定时间隔需在 1 - 1440 分钟之间")
        autorestart = 1 if payload.get("autorestart", bool(task["autorestart"])) else 0
        db.execute(
            "UPDATE tasks SET mode=?, interval_min=?, autorestart=? WHERE id=?",
            (mode, interval, autorestart, task_id),
        )
        self._next_run.pop(task_id, None)
        if mode == "continuous":
            self._pending_restart.discard(task_id)
        return self.view(self.get(task_id))

    def delete(self, task_id):
        task = self.get(task_id)
        self.stop(task_id)
        for path in (self.path_of(task), self.log_path(task)):
            try:
                os.remove(path)
            except OSError:
                pass
        db.execute("DELETE FROM runs WHERE task_id=?", (task_id,))
        db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        self._fail_streak.pop(task_id, None)
        self._next_run.pop(task_id, None)
        return {"deleted": task_id}

    # ---------- 调度 ----------
    def _scheduler_loop(self):
        while not self._stop_evt.wait(1.0):
            try:
                self._tick()
            except Exception as exc:  # 调度线程必须活下去
                print(f"[scheduler] 异常: {exc}", flush=True)

    def _tick(self):
        now = datetime.now()
        tasks = db.query("SELECT * FROM tasks WHERE enabled=1 AND mode='scheduled'")
        for task in tasks:
            if task["id"] in self._procs:
                continue
            nxt = self._next_run.get(task["id"])
            if nxt is None:
                last = _parse_ts(task["last_start"])
                nxt = (last or now) + timedelta(minutes=max(1, task["interval_min"]))
                if last is None:
                    nxt = now
                self._next_run[task["id"]] = nxt
            if now >= nxt:
                try:
                    self._spawn(task, "schedule")
                except TaskError as exc:
                    self._append_note(task, f"定时启动失败：{exc}")
                    self._next_run[task["id"]] = now + timedelta(
                        minutes=max(1, task["interval_min"])
                    )

    def restore(self):
        """服务重启后恢复上次处于启用状态的任务。"""
        restored = 0
        for task in db.query("SELECT * FROM tasks WHERE enabled=1"):
            try:
                if task["mode"] == "continuous":
                    self._spawn(task, "restore")
                else:
                    last = _parse_ts(task["last_start"])
                    nxt = (last or datetime.now()) + timedelta(
                        minutes=max(1, task["interval_min"])
                    )
                    self._next_run[task["id"]] = max(nxt, datetime.now())
                restored += 1
            except TaskError as exc:
                db.execute("UPDATE tasks SET enabled=0 WHERE id=?", (task["id"],))
                self._append_note(task, f"启动恢复失败，已停止该任务：{exc}")
        return restored

    def shutdown(self):
        self._stop_evt.set()
        with self._lock:
            entries = list(self._procs.values())
        for entry in entries:
            self._kill_tree(entry["proc"])
