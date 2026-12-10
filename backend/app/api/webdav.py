"""WebDAV 自动同步配置、连通性测试、立即增量同步与远端恢复接口。"""
from datetime import timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user_id
from app.models.webdav import WebDavConfig
from app.schemas.webdav import (
    WebDavConfigResponse,
    WebDavConfigUpdate,
    WebDavRestoreResponse,
    WebDavSyncResponse,
    WebDavTestRequest,
    WebDavTestResponse,
)
from app.utils.webdav_crypto import decrypt_secret, encrypt_secret
from app.utils.webdav_sync import (
    default_client_factory,
    restore_user_from_webdav,
    sync_user_to_webdav,
)

router = APIRouter(prefix="/api/webdav", tags=["WebDAV 同步"])

# 允许测试注入 MockTransport 客户端工厂
_client_factory = default_client_factory


def _iso_utc(dt) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


def _config_to_response(cfg: WebDavConfig | None) -> WebDavConfigResponse:
    if cfg is None:
        return WebDavConfigResponse()
    return WebDavConfigResponse(
        enabled=bool(cfg.enabled),
        server_url=cfg.server_url or "",
        username=cfg.username or "",
        has_password=bool(cfg.password_encrypted),
        remote_path=cfg.remote_path or "/时光相册",
        auto_sync_interval_minutes=cfg.auto_sync_interval_minutes,
        sync_on_change=bool(cfg.sync_on_change),
        sync_media=bool(cfg.sync_media),
        sync_delete=bool(cfg.sync_delete),
        last_sync_at=_iso_utc(cfg.last_sync_at),
        last_sync_status=cfg.last_sync_status or "idle",
        last_sync_message=cfg.last_sync_message or "",
        last_sync_uploaded_files=cfg.last_sync_uploaded_files or 0,
        last_sync_skipped_files=cfg.last_sync_skipped_files or 0,
    )


@router.get("/config", response_model=WebDavConfigResponse)
def get_webdav_config(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    cfg = db.query(WebDavConfig).filter(WebDavConfig.user_id == user_id).first()
    return _config_to_response(cfg)


@router.put("/config", response_model=WebDavConfigResponse)
def update_webdav_config(
    payload: WebDavConfigUpdate,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    if payload.enabled and not payload.server_url:
        raise HTTPException(status_code=400, detail="启用 WebDAV 同步前必须填写服务器地址")

    cfg = db.query(WebDavConfig).filter(WebDavConfig.user_id == user_id).first()
    if cfg is None:
        cfg = WebDavConfig(user_id=user_id)
        db.add(cfg)

    # 如果更换了服务器或远端目录，重置本地增量同步清单，确保新远端收到完整文件
    remote_changed = (
        (cfg.server_url or "") != payload.server_url
        or (cfg.remote_path or "") != payload.remote_path
    )

    cfg.enabled = payload.enabled
    cfg.server_url = payload.server_url
    cfg.username = payload.username.strip()
    if payload.password is not None and payload.password != "":
        cfg.password_encrypted = encrypt_secret(payload.password)
    cfg.remote_path = payload.remote_path
    cfg.auto_sync_interval_minutes = payload.auto_sync_interval_minutes
    cfg.sync_on_change = payload.sync_on_change
    cfg.sync_media = payload.sync_media
    cfg.sync_delete = payload.sync_delete
    if remote_changed:
        cfg.synced_manifest_json = "{}"

    db.commit()
    db.refresh(cfg)
    return _config_to_response(cfg)


@router.post("/test", response_model=WebDavTestResponse)
async def test_webdav_connection(
    payload: WebDavTestRequest,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    password = payload.password or ""
    if not password:
        existing = db.query(WebDavConfig).filter(WebDavConfig.user_id == user_id).first()
        if existing and existing.password_encrypted:
            try:
                password = decrypt_secret(existing.password_encrypted)
            except ValueError:
                return WebDavTestResponse(ok=False, message="已保存的密码无法解密，请重新填写密码")

    async with _client_factory(
        payload.server_url,
        payload.username.strip(),
        password,
        payload.remote_path,
    ) as client:
        ok, message = await client.test_connection()
    return WebDavTestResponse(ok=ok, message=message)


@router.post("/sync", response_model=WebDavSyncResponse)
async def trigger_webdav_sync(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    cfg = db.query(WebDavConfig).filter(WebDavConfig.user_id == user_id).first()
    if cfg is None or not cfg.server_url:
        raise HTTPException(status_code=400, detail="请先保存 WebDAV 服务器配置")

    res = await sync_user_to_webdav(db, cfg, client_factory=_client_factory)
    return WebDavSyncResponse(
        status=res.status,
        message=res.message,
        uploaded_files=res.uploaded_files,
        skipped_files=res.skipped_files,
        deleted_files=res.deleted_files,
        synced_moments=res.synced_moments,
        synced_trips=res.synced_trips,
        last_sync_at=_iso_utc(res.last_sync_at),
    )


@router.post("/restore", response_model=WebDavRestoreResponse)
async def trigger_webdav_restore(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    cfg = db.query(WebDavConfig).filter(WebDavConfig.user_id == user_id).first()
    if cfg is None or not cfg.server_url:
        raise HTTPException(status_code=400, detail="请先保存 WebDAV 服务器配置")

    res = await restore_user_from_webdav(db, cfg, client_factory=_client_factory)
    return WebDavRestoreResponse(
        status=res.status,
        message=res.message,
        restored_moments=res.restored_moments,
        restored_trips=res.restored_trips,
        restored_media_files=res.restored_media_files,
        skipped_media_files=res.skipped_media_files,
    )
