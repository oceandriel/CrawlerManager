# CrawlerManager

轻量级 Python 爬虫管理平台。仅使用 Python 标准库，在浏览器里完成脚本上传、进程启停、定时调度、日志查看与产出文件下载，并附带 CPU / 内存 / 磁盘监控。

网页为杂志风格单页，不需要登录，不需要外部数据库，数据全部落在本地 SQLite 与文件目录中。

## 功能

- 网页上传、覆盖、删除 Python 爬虫文件（UTF-8，单文件 ≤ 2MB）
- 启动 / 停止 / 重启，支持多任务并发，停止时结束整棵进程树
- 持续运行模式：异常退出后按 5s → 10s → 20s … 最长 120s 退避自动重启
- 定时执行模式：按分钟间隔重复触发，适合短生命周期采集脚本
- 实时日志：尾部轮询刷新，可暂停、自动滚动、下载完整日志
- 产出文件下载：CSV / JSON / TXT 等任意格式
- 系统与单进程资源监控：CPU、内存、磁盘、负载、进程 RSS
- 服务重启后自动恢复处于启用状态的任务
- Windows 本地运行、Ubuntu VPS 部署、Docker / GitHub Actions 镜像

## 项目结构

```
CrawlerManager/
├── app.py                入口：初始化数据库、恢复任务、启动 HTTP 服务
├── core/
│   ├── config.py         路径、端口、上传限制
│   ├── db.py             sqlite3（WAL）：tasks / runs
│   ├── monitor.py        CPU、内存、磁盘与进程资源采样
│   ├── manager.py        进程管理、定时调度、自动重启、日志
│   └── web.py            JSON API 与静态文件服务
├── static/               前端页面（原生 HTML / CSS / JS）
├── samples/              示例爬虫
├── crawlers/             上传的爬虫脚本（运行工作目录）
├── data/manager.db       任务与运行记录
├── logs/<任务>.log       每个任务的 stdout / stderr
├── output/<任务>/        爬虫产出文件
├── Dockerfile
├── docker-compose.yml
└── .github/workflows/docker-publish.yml
```

## 快速开始

```bash
# Windows（Python 3.10+）
python app.py --port 8000

# Ubuntu 24.04
python3 app.py --host 0.0.0.0 --port 8000
```

打开 <http://127.0.0.1:8000>，上传 `samples/demo_crawler.py` 并点击「启动」即可看到日志与产出文件。

Docker：

```bash
# 本地构建
docker compose up -d --build

# 使用 GitHub Actions 推送到 GHCR 的镜像
docker compose pull
docker compose up -d
```

Linux 宿主机若使用 bind mount，首次需对齐容器内用户（uid 1000）：

```bash
sudo chown -R 1000:1000 data logs output crawlers
```

## 爬虫约定

- 文件名以 `.py` 结尾，内容为 UTF-8。
- 平台通过环境变量注入路径：

| 变量 | 含义 |
| --- | --- |
| `CM_OUTPUT_DIR` | 本任务产出目录，网页「产出文件」即读取此处 |
| `CM_LOG_DIR` | 日志根目录 |
| `CM_CRAWLER_DIR` | 爬虫脚本目录（进程工作目录） |
| `CM_TASK_NAME` | 任务名（文件名去扩展名） |

- 将采集结果写入 `CM_OUTPUT_DIR`，即可在网页中下载。
- 平台不限制脚本内部逻辑，也不包含任何 AI 功能。

## 任务模式

| 模式 | 行为 |
| --- | --- |
| 持续运行 | 启动后常驻；崩溃且开启「异常自动重启」时按指数退避重新拉起 |
| 定时执行 | 启动时立即运行一次，之后每隔 N 分钟触发；脚本应自行退出 |

定时任务若脚本永不退出，会一直处于运行中，不会重复触发——长驻爬虫请使用「持续运行」。

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/system` | CPU / 内存 / 磁盘 / 负载 |
| GET | `/api/tasks` | 任务列表与运行状态 |
| GET | `/api/tasks/<id>` | 任务详情与最近 20 次运行记录 |
| GET | `/api/tasks/<id>/logs?tail=300` | 日志尾部内容 |
| GET | `/api/tasks/<id>/logfile` | 下载完整日志 |
| GET | `/api/tasks/<id>/source` | 下载爬虫源码 |
| POST | `/api/tasks/<id>/start` | 启动 / 恢复调度 |
| POST | `/api/tasks/<id>/stop` | 停止并结束进程树 |
| POST | `/api/tasks/<id>/restart` | 重启 |
| PATCH | `/api/tasks/<id>` | 修改模式、间隔、自动重启 |
| DELETE | `/api/tasks/<id>` | 删除任务、脚本与日志（产出文件保留） |
| PUT | `/api/files?name=x.py` | 上传脚本（请求体为原始文件内容） |
| GET | `/api/files?task=<name>` | 列出产出文件 |
| GET | `/api/download?path=<相对路径>` | 下载产出文件 |

## 数据与日志

- 任务、运行记录：`data/manager.db`（SQLite，WAL 模式）
- 日志：`logs/<任务>.log`，追加写入，不自动轮转
- 产出：`output/<任务>/`，删除任务时保留
- 服务正常退出（Ctrl+C）时会停止所有爬虫；下次启动自动恢复启用任务

## 镜像

`.github/workflows/docker-publish.yml` 在 `main` 分支推送、打 `v*` 标签或手动触发时构建多架构镜像（amd64 / arm64）并推送到：

```
ghcr.io/oceandriel/crawler-manager:latest
```

- `latest`：默认分支
- `v1.0.0`：版本标签
- `sha-xxxxxxx`：提交快照

包默认私有，需 `docker login ghcr.io`，或在 GitHub Packages 设置中改为 Public。

## 安全说明

平台仅供个人使用，**没有登录与权限系统**，默认监听 `0.0.0.0`。部署在公网时请用防火墙或安全组限制来源 IP；仅本机使用可加 `--host 127.0.0.1`。

## 限制

- 单个上传文件不超过 2MB，仅支持 UTF-8 编码的 `.py`
- 日志不自动切分，长期运行需自行清理 `logs/`
- Windows 上被强制结束的进程退出码记录为 `-1`
- 容器内只有 Python 标准库，爬虫若依赖第三方包需自行扩展镜像
