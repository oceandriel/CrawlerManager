"""CrawlerManager 入口：初始化数据库、恢复任务、启动网页后台。"""

import argparse
import sys

from core import config, db, manager, monitor, web


def main(argv=None):
    parser = argparse.ArgumentParser(description="轻量级 Python 爬虫管理平台")
    parser.add_argument("--host", default=config.HOST, help="监听地址（默认 0.0.0.0）")
    parser.add_argument("--port", type=int, default=config.PORT, help="监听端口（默认 8000）")
    args = parser.parse_args(argv)

    db.init()
    mon = monitor.SystemMonitor()
    mgr = manager.TaskManager(mon)
    restored = mgr.restore()
    httpd = web.create_server(args.host, args.port, mgr)

    shown_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    print("=" * 62)
    print("  CRAWLER MANAGER · 轻量级爬虫管理台")
    print(f"  访问地址: http://{shown_host}:{args.port}")
    print(f"  数据目录: {config.BASE_DIR}")
    print(f"  已恢复任务: {restored} 个")
    print("=" * 62, flush=True)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n收到退出信号，正在停止全部爬虫...", flush=True)
    finally:
        mgr.shutdown()
        httpd.server_close()
        print("已安全退出。", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
