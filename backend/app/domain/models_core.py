"""Core domain models: Users, Roles, Sessions, Site Access, Audit Logs, and Sites."""

import uuid
from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Table, Text
from sqlalchemy.orm import relationship

from ..database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# 3.1 Users, Roles, Permissions (Associations)
user_roles = Table(
    "user_roles",
    Base.metadata,
    Column("user_id", String, ForeignKey("users.user_id", ondelete="CASCADE"), primary_key=True),
    Column("role_id", String, ForeignKey("roles.role_id", ondelete="CASCADE"), primary_key=True),
)


class User(Base):
    """Application user account."""

    __tablename__ = "users"

    user_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    username = Column(String, unique=True, nullable=False, index=True)
    display_name = Column(String, nullable=True)
    email = Column(String, unique=True, nullable=True)
    password_hash = Column(String, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    preferences = Column(JSON, nullable=True, default=dict)
    created_at = Column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_login_at = Column(DateTime(timezone=True), nullable=True)

    roles = relationship("Role", secondary=user_roles, back_populates="users")
    sessions = relationship("UserSession", back_populates="user", cascade="all, delete-orphan")
    site_access_entries = relationship(
        "UserSiteAccess", back_populates="user", cascade="all, delete-orphan"
    )


class Role(Base):
    """Role with fine-grained permissions."""

    __tablename__ = "roles"

    role_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String, unique=True, nullable=False)  # admin, planner, viewer
    permissions = Column(JSON, default=list)  # e.g. ["SITE_CONFIG_EDIT", ...]

    users = relationship("User", secondary=user_roles, back_populates="roles")


class UserSession(Base):
    """DB-persisted authentication session supporting multi-worker revocation."""

    __tablename__ = "user_sessions"

    session_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(
        String, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True
    )
    refresh_token_jti = Column(String, nullable=True, index=True)
    ip_address = Column(String, nullable=True)
    user_agent = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_activity_at = Column(DateTime(timezone=True), default=_utcnow, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="sessions")


class UserSiteAccess(Base):
    """Per-user site authorization mapping."""

    __tablename__ = "user_site_access"

    user_id = Column(
        String, ForeignKey("users.user_id", ondelete="CASCADE"), primary_key=True
    )
    site_id = Column(
        String, ForeignKey("sites.site_id", ondelete="CASCADE"), primary_key=True
    )
    access_level = Column(String, default="read", nullable=False)  # read, write, admin
    granted_at = Column(DateTime(timezone=True), default=_utcnow, nullable=False)

    user = relationship("User", back_populates="site_access_entries")
    site = relationship("Site")


class AuditLog(Base):
    """Persistent security and operational audit trail."""

    __tablename__ = "audit_logs"

    log_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    timestamp = Column(DateTime(timezone=True), default=_utcnow, nullable=False, index=True)
    user_id = Column(String, nullable=True, index=True)
    username = Column(String, nullable=False)
    action = Column(String, nullable=False, index=True)
    resource_type = Column(String, nullable=False, index=True)
    resource_id = Column(String, nullable=False)
    site_id = Column(String, nullable=True, index=True)
    ip_address = Column(String, nullable=True)
    success = Column(Boolean, default=True, nullable=False)
    details = Column(Text, nullable=True)


class AuthRateLimitEvent(Base):
    """Shared authentication rate-limit events for multi-worker throttling."""

    __tablename__ = "auth_rate_limit_events"
    __table_args__ = (
        Index("ix_rate_limit_key_created", "rate_key", "created_at"),
    )

    event_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    rate_key = Column(String, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, index=True)


# 3.2 Site
class Site(Base):
    """Mine site root entity."""

    __tablename__ = "sites"

    site_id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String, nullable=False)
    time_zone = Column(String, default="UTC")
    unit_system = Column(String, default="Metric")
    default_quality_basis_preferences = Column(JSON)  # e.g. {"CV": "ARB"}
    commodity_profile = Column(String, nullable=False, default="coal", server_default="coal")
    terminology_overrides = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow)

    # Coordinate Reference System fields
    crs_epsg = Column(Integer, nullable=True)  # EPSG code (e.g., 2048 for SA Lo27)
    crs_wkt = Column(String, nullable=True)    # Well-Known Text representation
    crs_name = Column(String, nullable=True)   # Human-readable name

    # Relationships
    material_types = relationship("MaterialType", back_populates="site")
    quality_fields = relationship("QualityField", back_populates="site")
    resources = relationship("Resource", back_populates="site")
    activities = relationship("Activity", back_populates="site")
