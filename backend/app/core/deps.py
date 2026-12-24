"""
Dependency injection functions

提供 FastAPI 依赖注入函数，用于数据库会话、用户认证和权限校验。
"""
from typing import AsyncGenerator, Optional
import time
from fastapi import Depends, HTTPException, Query, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import AsyncSessionLocal
from app.core.security import decode_access_token
from app.crud import user as user_crud
from app.models.user import User
from app.models.system_config import SystemConfig, ConfigKeys, PortraitVisibility

# OAuth2 scheme for token authentication
# OpenAPI/OAuth2 password flow must point to the form-based token endpoint.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token")
oauth2_scheme_optional = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=False)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Database session dependency

    获取异步数据库会话，用于 CRUD 操作。
    事务由端点/服务层自行管理（显式 commit/rollback）。
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def _get_user_from_token(
    token: Optional[str],
    db: AsyncSession
) -> Optional[User]:
    """
    Resolve user from JWT token.

    Returns None for missing/invalid tokens or missing users.
    同时校验 token_version，改密码后旧 Token 会失效。
    """
    if not token:
        return None

    payload = decode_access_token(token)
    if payload is None:
        return None

    student_id: Optional[str] = payload.get("sub")
    if student_id is None:
        return None

    # 优先按 student_id 查找，回退到 email（兼容旧 token）
    user = await user_crud.get_user_by_student_id(db, student_id=student_id)
    if user is None:
        user = await user_crud.get_user_by_email(db, email=student_id)

    if user is None:
        return None

    # 校验 token_version，防止密码修改后的旧 Token 仍可用
    token_ver = payload.get("ver")
    if type(token_ver) is not int or token_ver != user.token_version:
        return None

    return user


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db)
) -> User:
    """
    Get current authenticated user from token
    
    从 JWT token 中解析并验证当前用户。
    JWT subject 为 student_id。
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无法验证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )

    user = await _get_user_from_token(token, db)
    if user is None:
        raise credentials_exception

    return user


async def get_current_active_user(
    current_user: User = Depends(get_current_user)
) -> User:
    """
    Get current active user
    
    验证用户账号是否处于激活状态。
    """
    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Inactive user"
        )
    return current_user


async def get_current_admin_user(
    current_user: User = Depends(get_current_active_user)
) -> User:
    """
    Get current admin user (超级管理员)
    
    严格校验用户角色为 admin，用于需要超级管理员权限的接口。
    """
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions. Admin role required."
        )
    return current_user


async def get_current_auditor_user(
    current_user: User = Depends(get_current_active_user)
) -> User:
    """
    Get current auditor or admin user (审核员或管理员)
    
    校验用户角色为 admin 或 auditor，用于需要审核权限的接口。
    """
    if current_user.role not in ("admin", "auditor"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions. Auditor or Admin role required."
        )
    return current_user


async def get_current_tagger_user(
    current_user: User = Depends(get_current_active_user)
) -> User:
    """
    Get current tagger, auditor, or admin user.

    Taggers can only access their assigned tagging tasks. Auditors/admins use
    the same endpoints for review and troubleshooting.
    """
    if current_user.role not in ("admin", "auditor", "tagger"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions. Tagger, Auditor, or Admin role required."
        )
    return current_user


async def get_optional_current_user(
    token: Optional[str] = Depends(oauth2_scheme_optional),
    db: AsyncSession = Depends(get_db)
) -> Optional[User]:
    """
    Get current user if authenticated, otherwise return None
    
    用于公开接口，允许游客访问但可能根据登录状态返回不同内容。
    """
    user = await _get_user_from_token(token, db)
    return user if user and user.is_active else None


async def get_optional_current_user_for_media(
    token: Optional[str] = Depends(oauth2_scheme_optional),
    access_token: Optional[str] = Query(None, description="JWT token for image requests"),
    db: AsyncSession = Depends(get_db)
) -> Optional[User]:
    """
    Resolve the current user for media requests.

    Browsers won't attach Authorization headers to cross-origin <img> requests,
    so media endpoints also accept the JWT via query string.
    """
    user = await _get_user_from_token(token or access_token, db)
    return user if user and user.is_active else None


async def get_system_config(
    db: AsyncSession = Depends(get_db)
) -> dict:
    """
    获取系统配置（进程内 TTL 缓存 30s）

    每个公开 photos 请求都经 get_portrait_visibility 依赖此函数，原先每次全表读
    system_configs。配置极少变化，缓存 30s 省掉每请求一次 DB 往返；管理端写入时
    主动 bust（见 runtime_settings），人像可见性收紧最多延迟 30s 生效。
    """
    global _system_config_cache, _system_config_cache_at
    now = time.monotonic()
    if _system_config_cache is not None and now - _system_config_cache_at < _SYSTEM_CONFIG_TTL:
        return dict(_system_config_cache)

    result = await db.execute(select(SystemConfig))
    configs = result.scalars().all()

    config_dict = {config.key: config.value for config in configs}

    # 设置默认值
    if ConfigKeys.PORTRAIT_VISIBILITY not in config_dict:
        config_dict[ConfigKeys.PORTRAIT_VISIBILITY] = PortraitVisibility.LOGIN_REQUIRED

    _system_config_cache = config_dict
    _system_config_cache_at = now
    return dict(config_dict)


_SYSTEM_CONFIG_TTL = 30.0
_system_config_cache: dict | None = None
_system_config_cache_at = 0.0


def bust_system_config_cache() -> None:
    """管理端写入 SystemConfig 后调用，使下一次读取立即回源。"""
    global _system_config_cache
    _system_config_cache = None


async def get_portrait_visibility(
    config: dict = Depends(get_system_config)
) -> str:
    """
    获取人像照片可见性设置
    
    返回值:
    - public: 公开访问
    - login_required: 需要登录
    - authorized_only: 仅授权用户
    """
    return config.get(ConfigKeys.PORTRAIT_VISIBILITY, PortraitVisibility.LOGIN_REQUIRED)

