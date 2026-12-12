from contextlib import asynccontextmanager

# ── 在所有 import 之前：网络兼容性补丁 ──
import os
import socket
import urllib.request

os.environ.setdefault("TQDM_DISABLE", "1")
os.environ["no_proxy"] = "*"

# 1) 绕过 Windows 系统代理（若代理不可用会导致 akshare/requests 请求失败）
_original_getproxies = urllib.request.getproxies
def _getproxies_no_system():
    return {}
urllib.request.getproxies = _getproxies_no_system

# 2) 强制 IPv4（部分网络 IPv6 不稳定导致东方财富远程断开）
_original_getaddrinfo = socket.getaddrinfo
def _getaddrinfo_ipv4(host, port, family=0, *args, **kwargs):
    return _original_getaddrinfo(host, port, socket.AF_INET, *args, **kwargs)
socket.getaddrinfo = _getaddrinfo_ipv4

try:
    from tqdm import tqdm
    tqdm.pandas(disable=True)
except Exception:
    pass

from concurrent.futures import ThreadPoolExecutor

import logging
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

from api import analysis, backtest, comparison, data_status, fund, history_frequency, market, portfolio, review
from api import portfolio_lab
from services import fund_service

# 用于后台预热缓存的线程池
_warmup_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="warmup-")


def _warmup_caches() -> None:
    """空闲片刻后预热基金列表与榜单，避免冷启动后首页/详情页长时间空数据。"""
    time.sleep(2)
    try:
        # 先把持久层快照灌回内存 last-good，冷启动一开始就有上次的真数据兜底。
        fund_service.restore_persisted_snapshots()
    except Exception as exc:
        print(f"Warmup snapshot restore failed: {exc}")
    try:
        fund_service.list_all()
    except Exception as exc:
        print(f"Warmup fund list failed: {exc}")
    try:
        # rankings() 本身只触发后台刷新线程，不阻塞预热。
        fund_service.rankings(8)
    except Exception as exc:
        print(f"Warmup rankings failed: {exc}")
    try:
        from services import analysis_service

        analysis_service._load_rank_df()
    except Exception as exc:
        print(f"Warmup rank df failed: {exc}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # startup: 后台预热缓存，应用本身可立即接收请求
    _warmup_executor.submit(_warmup_caches)
    yield
    # shutdown
    _warmup_executor.shutdown(wait=False)


app = FastAPI(
    title="Fund Analyzer API",
    description="基金分析助手后端 API",
    version="0.2.0",
    lifespan=lifespan,
)

# 允许的前端来源：本地开发默认 localhost:3000；部署时通过环境变量
# FUND_ANALYZER_CORS_ORIGINS 指定（多个来源用英文逗号分隔）。
_cors_origins = [
    _origin.strip()
    for _origin in os.environ.get(
        "FUND_ANALYZER_CORS_ORIGINS", "http://localhost:3000"
    ).split(",")
    if _origin.strip()
] or ["http://localhost:3000"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(fund.router, prefix="/api")
app.include_router(market.router, prefix="/api")
app.include_router(analysis.router, prefix="/api")
app.include_router(portfolio.router, prefix="/api")
app.include_router(portfolio_lab.router, prefix="/api")
app.include_router(review.router, prefix="/api")
app.include_router(history_frequency.router, prefix="/api")
app.include_router(backtest.router, prefix="/api")
app.include_router(comparison.router, prefix="/api")
app.include_router(data_status.router, prefix="/api")


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """兜底异常处理：避免未捕获异常返回裸 500，记录日志并返回结构化错误。"""
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "服务器内部错误，请稍后重试"},
    )


@app.get("/health", tags=["system"])
def health():
    return {"status": "ok"}
