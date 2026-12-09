# 部署说明

项目由三个进程组成：

| 服务 | 默认端口 | 说明 |
|---|---|---|
| Python Agent | 8000 | Agent 循环、沙箱、RAG、记忆 |
| Node BFF | 8080 | 鉴权、限流、SSE 转发 |
| 前端 | 5173（开发） | Vite；生产用静态文件 |

## 一、本机常驻运行

开发时双击 `start.bat` 即可。需要开机自启时，任选一种：

**任务计划程序**：创建基本任务 → 触发器「登录时」→ 操作启动 `D:\projects\agent-mvp\start.bat`。

**NSSM（推荐，可后台运行）**：

```bat
nssm install agent-backend "D:\projects\agent-mvp\backend\.venv\Scripts\python.exe" "-m uvicorn app.main:app --host 127.0.0.1 --port 8000"
nssm set agent-backend AppDirectory "D:\projects\agent-mvp\backend"

nssm install agent-bff "D:\dev\nodejs\node.exe" "D:\projects\agent-mvp\bff\dist\server.js"
nssm set agent-bff AppDirectory "D:\projects\agent-mvp\bff"
```

BFF 需要先构建：`cd bff && npm run build`。

**外网临时演示**（无需公网 IP）：

```bash
cloudflared tunnel --url http://localhost:5173
```

会得到一个临时 https 地址。注意：这会把你的服务暴露到公网，演示完及时关闭；BFF 有登录鉴权，但不要用弱密码。

## 二、云服务器（Ubuntu 22.04，2 核 4G 起）

```bash
# 1. 依赖
sudo apt update && sudo apt install -y python3.12 python3.12-venv nginx
# Node 22+（用 nvm 或 nodesource）

# 2. 后端
cd /opt && git clone <your-repo> agent-mvp && cd agent-mvp/backend
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # 填入 LLM_API_KEY / JWT_SECRET（BFF 用）

# 3. 前端构建
cd ../frontend && npm ci && npm run build   # 产物在 dist/

# 4. BFF
cd ../bff && npm ci && npm run build
```

**systemd 单元**（两个，`/etc/systemd/system/agent-backend.service`）：

```ini
[Unit]
Description=Agent backend
After=network.target

[Service]
WorkingDirectory=/opt/agent-mvp/backend
ExecStart=/opt/agent-mvp/backend/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=always
Environment=HF_HOME=/opt/agent-mvp/data/hf

[Install]
WantedBy=multi-user.target
```

BFF 同理，`ExecStart=/usr/bin/node dist/server.js`，WorkingDirectory 指向 `bff/`。

**Nginx（关键：SSE 必须关缓冲）**：

```nginx
server {
    listen 80;
    server_name your.domain.com;

    location / {
        root /opt/agent-mvp/frontend/dist;
        try_files $uri /index.html;
    }

    location /api/ {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;

        # SSE 长连接
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 3600s;
    }
}
```

HTTPS 用 `certbot --nginx` 一条命令。

## 三、资源与并发

- 单次任务主要是 LLM 延迟（2–4 秒）+ 沙箱（约 1 秒）
- 本地 embedding 在 CPU 上约 100 ms/篇；上传大文档时解析+向量化会占用一个线程
- 沙箱默认 20 秒超时、20 MB 上传限制
- 2 核 4G 可支撑演示和小团队；并发上量需要：多 worker、独立向量库（Qdrant）、沙箱容器化

## 四、未完成 / 已知限制

- 没有容器化（本机未装 Docker），上云用 systemd + Nginx
- 单机文件存储（SQLite + 本地向量索引），不支持横向扩展
- 没有自动化 HTTPS 和监控告警
