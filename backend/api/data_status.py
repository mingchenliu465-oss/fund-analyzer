"""提供只读数据源状态总览，不触发上游抓取或数据库探活。"""

from fastapi import APIRouter

from services import data_status_service


router = APIRouter(prefix="/data-status", tags=["data-status"])


@router.get("")
def get_data_status() -> dict:
    """读取进程内缓存与登记元数据，不刷新数据、不连接快照库探活。"""
    return data_status_service.data_status()
