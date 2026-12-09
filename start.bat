@echo off
REM 一键启动：Python Agent (8000) + Node BFF (8080) + 前端 (5173)
REM 前置：backend/.venv 已创建、bff 与 frontend 已 npm install、Node 在 PATH 中
cd /d "%~dp0"

start "agent-backend" cmd /k "cd /d %~dp0backend && .venv\Scripts\python.exe -m uvicorn app.main:app --port 8000 --reload --reload-dir app"
start "agent-bff" cmd /k "cd /d %~dp0bff && npm run dev"
start "agent-frontend" cmd /k "cd /d %~dp0frontend && npm run dev"

echo 前端    http://localhost:5173
echo BFF     http://127.0.0.1:8080/health
echo Agent   http://127.0.0.1:8000/docs
