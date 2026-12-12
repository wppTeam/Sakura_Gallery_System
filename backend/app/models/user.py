"""
用户模型

支持学号 (student_id) 作为主要身份标识。
预留 SSO/OAuth 字段，为对接学校统一身份认证（类似 Google OAuth）做准备。
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String
from sqlalchemy.orm import relationship

from app.core.database import Base


class User(Base):
    """
    用户表

    Attributes:
        student_id: 学号/工号，作为核心身份标识，唯一且有索引
        email: 邮箱，保留作为备用登录方式
        role: 角色 (admin/auditor/tagger/dept_user/user)
        auth_provider: 认证来源 (local/university_sso)，用于区分本地注册和 SSO 登录
        sso_id: SSO 系统中的唯一标识符，对接学校认证时填入
        username / display_name: 公开身份字段，公开页面只展示它们，绝不展示 student_id / full_name
    """
    __tablename__ = "users"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    student_id = Column(String(20), unique=True, index=True, nullable=False, comment="学号/工号，核心身份标识")
    email = Column(String(255), unique=True, nullable=True, index=True, comment="邮箱，可选")
    hashed_password = Column(String(255), nullable=True, comment="本地密码，SSO 用户可为空")
    full_name = Column(String(100))
    # ── 公开身份字段（公开响应只允许用这两个，禁止暴露学号/真实姓名）──
    username = Column(String(32), unique=True, nullable=True, index=True, comment="公开用户名，唯一；缺省时前端回退到展示名")
    display_name = Column(String(64), nullable=True, comment="公开昵称，展示用")
    bio = Column(String(200), nullable=True, comment="公开简介，展示在创作者主页")
    avatar_path = Column(String(500), nullable=True, comment="头像相对 UPLOAD_DIR 路径（本地存储）")
    sensitive_access = Column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="人像隐私白名单：可看 sensitive 作品原图（管理员授予）",
    )
    role = Column(String(20), default="user", nullable=False)  # admin/auditor/tagger/dept_user/user
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), nullable=False)

    # ── 安全与审计字段 ──
    last_login_at = Column(DateTime, nullable=True, comment="最后登录时间")
    login_count = Column(Integer, default=0, nullable=False, comment="累计登录次数")
    failed_login_attempts = Column(Integer, default=0, nullable=False, comment="连续登录失败次数")
    locked_until = Column(DateTime, nullable=True, comment="账号锁定截止时间")
    token_version = Column(Integer, default=1, nullable=False, comment="Token 版本号，改密码后递增使旧 Token 失效")
    email_verified = Column(Boolean, default=False, nullable=False, comment="邮箱是否已验证")
    buct_verified = Column(
        Boolean, default=False, server_default="false", nullable=False,
        comment="北化校园邮箱认证徽章（@buct.edu.cn / @mail.buct.edu.cn）",
    )
    buct_verified_at = Column(DateTime, nullable=True, comment="北化认证通过时间")

    # ── SSO/OAuth 预留字段 ──
    auth_provider = Column(
        String(50), default="local", nullable=False,
        comment="认证方式：local=本地密码, university_sso=学校统一认证"
    )
    sso_id = Column(
        String(255), unique=True, nullable=True, index=True,
        comment="SSO 系统中的用户唯一标识（如学校 CAS ticket 对应的 uid）"
    )

    # 关系
    photos = relationship("Photo", back_populates="uploader", cascade="all, delete-orphan")
    tasks = relationship("Task", back_populates="creator", cascade="all, delete-orphan")
    permissions = relationship("ResourcePermission", back_populates="user", cascade="all, delete-orphan", foreign_keys="ResourcePermission.user_id")

    @property
    def is_sso_user(self) -> bool:
        """判断是否为 SSO 登录用户"""
        return self.auth_provider != "local"

    @property
    def is_locked(self) -> bool:
        """判断账号是否处于锁定状态"""
        if self.locked_until is None:
            return False
        return self.locked_until > datetime.now(timezone.utc).replace(tzinfo=None)

    def __repr__(self):
        return f"<User(student_id='{self.student_id}', email='{self.email}', role='{self.role}', provider='{self.auth_provider}')>"
