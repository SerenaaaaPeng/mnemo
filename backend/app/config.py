"""全局配置：读 .env，集中管理路径和模型参数。"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# backend/ 目录（config.py 在 backend/app/ 下）
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
RUNS_DIR = DATA_DIR / "runs"
RUNS_DIR.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class Settings:
    # 任何 OpenAI 兼容接口都能用：DeepSeek / 通义 / 智谱 / Ollama 本地
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_base_url: str = os.getenv("LLM_BASE_URL", "https://api.deepseek.com")
    llm_model: str = os.getenv("LLM_MODEL", "deepseek-chat")

    # 单次任务最多几轮「模型 -> 工具 -> 模型」
    max_steps: int = int(os.getenv("MAX_STEPS", "12"))

    # 混合检索里向量一路的权重。等权 0.5；在 NFCorpus 上 dev 调出 0.15 更优
    rag_alpha: float = float(os.getenv("RAG_ALPHA", "0.5"))

    # 上下文预算（字符数近似 token）。超出后压缩较早的工具输出
    context_budget: int = int(os.getenv("CONTEXT_BUDGET", "24000"))

    # 同一轮里的多个工具调用是否并发执行
    tool_concurrency: bool = os.getenv("TOOL_CONCURRENCY", "1") != "0"

    # 流式请求是否返回 token 用量（部分兼容接口不支持）
    stream_usage: bool = os.getenv("STREAM_USAGE", "1") != "0"

    @property
    def mock_mode(self) -> bool:
        """没配 Key 时走模拟模式，保证前端链路能跑通。"""
        return not self.llm_api_key


settings = Settings()
