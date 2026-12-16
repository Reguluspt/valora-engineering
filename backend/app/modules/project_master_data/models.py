import enum
import uuid
from datetime import datetime
from typing import List, Optional
from sqlalchemy import String, Text, ForeignKey, ForeignKeyConstraint, UniqueConstraint, Index, Boolean, DateTime, JSON, text, Numeric, CheckConstraint, func, Uuid, BigInteger, Integer, LargeBinary
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin
from app.db.mixins import utc_now


class OrganizationStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class UserStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    INVITED = "invited"
    LOCKED = "locked"


class OrganizationProfile(Base, UUIDMixin, TimestampMixin):
    """Represents an organization/tenant in the system."""
    __tablename__ = "organization_profiles"

    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    organization_slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    tax_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    website: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    default_currency_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    status: Mapped[OrganizationStatus] = mapped_column(
        String(50),
        nullable=False,
        default=OrganizationStatus.ACTIVE
    )

    users: Mapped[List["User"]] = relationship(
        "User",
        back_populates="organization",
        cascade="all, delete-orphan"
    )


class User(Base, UUIDMixin, TimestampMixin):
    """Represents a user account in the system."""
    __tablename__ = "users"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="CASCADE"),
        nullable=False
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[UserStatus] = mapped_column(
        String(50),
        nullable=False,
        default=UserStatus.ACTIVE
    )
    last_login_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    organization: Mapped["OrganizationProfile"] = relationship(
        "OrganizationProfile",
        back_populates="users"
    )
    roles: Mapped[List["UserRole"]] = relationship(
        "UserRole",
        back_populates="user",
        foreign_keys="[UserRole.user_id]",
        cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("organization_id", "email", name="uq_user_org_email"),
        UniqueConstraint(
            "organization_id", "id", name="uq_s13_pr004_user_tenant_id"
        ),
    )


class Role(Base, UUIDMixin):
    """Represents a system role containing permission scopes."""
    __tablename__ = "roles"

    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    permissions: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    user_roles: Mapped[List["UserRole"]] = relationship(
        "UserRole",
        back_populates="role",
        cascade="all, delete-orphan"
    )


class UserRole(Base, UUIDMixin):
    """Relationship table mapping users to roles with active/revoked status."""
    __tablename__ = "user_roles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"),
        nullable=False
    )
    assigned_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    user: Mapped["User"] = relationship(
        "User",
        back_populates="roles",
        foreign_keys=[user_id]
    )
    role: Mapped["Role"] = relationship("Role", back_populates="user_roles")

    __table_args__ = (
        Index(
            "uq_active_user_role",
            "user_id",
            "role_id",
            unique=True,
            postgresql_where=text("is_active = true"),
            sqlite_where=text("is_active = 1")
        ),
    )


class UserSession(Base, UUIDMixin):
    """Represents an active or revoked user session for authentication."""
    __tablename__ = "user_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="CASCADE"),
        nullable=False
    )
    access_token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_token_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now
    )
    access_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )
    idle_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )
    absolute_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    revoked_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    user: Mapped["User"] = relationship("User", foreign_keys=[user_id])
    organization: Mapped["OrganizationProfile"] = relationship("OrganizationProfile", foreign_keys=[organization_id])

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'expired', 'revoked', 'suspicious')",
            name="chk_user_sessions_status"
        ),
        Index("idx_user_sessions_user_status", "user_id", "status"),
    )


class RefreshTokenRecord(Base, UUIDMixin):
    """Represents a refresh token record for token rotation and reuse detection."""
    __tablename__ = "refresh_token_records"

    user_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user_sessions.id", ondelete="CASCADE"),
        nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    token_family_id: Mapped[uuid.UUID] = mapped_column(nullable=False, default=uuid.uuid4)
    parent_token_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("refresh_token_records.id", ondelete="SET NULL"),
        nullable=True
    )
    replaced_by_token_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("refresh_token_records.id", ondelete="SET NULL"),
        nullable=True
    )
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="active")
    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )
    consumed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    rotated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    reuse_detected_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    user_session: Mapped["UserSession"] = relationship("UserSession", foreign_keys=[user_session_id])

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'rotated', 'revoked', 'reused_detected')",
            name="chk_refresh_token_records_status"
        ),
        Index("idx_refresh_token_records_session", "user_session_id"),
        Index("idx_refresh_token_records_family", "token_family_id"),
        Index("idx_refresh_token_records_status", "status"),
        Index("idx_refresh_token_records_expires", "expires_at"),
    )



class ReferenceStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class UnitType(str, enum.Enum):
    QUANTITY = "quantity"
    LENGTH = "length"
    AREA = "area"
    WEIGHT = "weight"
    OTHER = "other"


class Country(Base, UUIDMixin, TimestampMixin):
    """Represents a country in the lookup database."""
    __tablename__ = "countries"

    iso2: Mapped[Optional[str]] = mapped_column(String(2), unique=True, nullable=True)
    iso3: Mapped[Optional[str]] = mapped_column(String(3), unique=True, nullable=True)
    name_vi: Mapped[str] = mapped_column(String(128), nullable=False)
    name_en: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    status: Mapped[ReferenceStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ReferenceStatus.ACTIVE
    )

    provinces: Mapped[List["Province"]] = relationship(
        "Province",
        back_populates="country",
        cascade="all, delete-orphan"
    )


class Province(Base, UUIDMixin):
    """Represents a province/city within a country."""
    __tablename__ = "provinces"

    country_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("countries.id", ondelete="CASCADE"),
        nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    status: Mapped[ReferenceStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ReferenceStatus.ACTIVE
    )

    country: Mapped["Country"] = relationship("Country", back_populates="provinces")


class Unit(Base, UUIDMixin):
    """Represents a measurement unit lookup."""
    __tablename__ = "units"

    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    symbol: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    unit_type: Mapped[Optional[UnitType]] = mapped_column(
        String(50),
        nullable=True
    )
    status: Mapped[ReferenceStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ReferenceStatus.ACTIVE
    )


class Currency(Base, UUIDMixin):
    """Represents a monetary currency lookup."""
    __tablename__ = "currencies"

    code: Mapped[str] = mapped_column(String(3), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    symbol: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    decimal_places: Mapped[int] = mapped_column(nullable=False, default=0)
    status: Mapped[ReferenceStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ReferenceStatus.ACTIVE
    )


class CustomerStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    MERGED = "merged"


class SupplierStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    MERGED = "merged"


class BrandStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    MERGED = "merged"


class ManufacturerStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class SignerStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class Customer(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Represents a customer organization in the system."""
    __tablename__ = "customers"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="CASCADE"),
        nullable=False
    )
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    tax_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    province_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("provinces.id", ondelete="SET NULL"),
        nullable=True
    )
    contact_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    contact_phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    contact_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[CustomerStatus] = mapped_column(
        String(50),
        nullable=False,
        default=CustomerStatus.ACTIVE
    )
    merged_into_customer_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("customers.id", ondelete="SET NULL"),
        nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )

    organization: Mapped["OrganizationProfile"] = relationship("OrganizationProfile")
    province: Mapped[Optional["Province"]] = relationship("Province")
    aliases: Mapped[List["CustomerAlias"]] = relationship(
        "CustomerAlias",
        back_populates="customer",
        cascade="all, delete-orphan"
    )
    merged_into: Mapped[Optional["Customer"]] = relationship(
        "Customer",
        remote_side="[Customer.id]"
    )

    __table_args__ = (
        UniqueConstraint("organization_id", "tax_code", name="uq_customer_tax_org"),
        UniqueConstraint(
            "organization_id", "id", name="uq_s13_pr004_customer_tenant_id"
        ),
    )


class CustomerAlias(Base, UUIDMixin):
    """Stores fuzzy matching name aliases for a customer."""
    __tablename__ = "customer_aliases"

    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"),
        nullable=False
    )
    alias_name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_project_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    confidence_score: Mapped[Optional[float]] = mapped_column(Numeric(5, 4), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now
    )

    customer: Mapped["Customer"] = relationship("Customer", back_populates="aliases")


class Supplier(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Represents a supplier organization in the system."""
    __tablename__ = "suppliers"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="CASCADE"),
        nullable=False
    )
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    tax_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    province_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("provinces.id", ondelete="SET NULL"),
        nullable=True
    )
    contact_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    contact_phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    contact_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    reliability_score: Mapped[Optional[float]] = mapped_column(Numeric(5, 4), nullable=True)
    status: Mapped[SupplierStatus] = mapped_column(
        String(50),
        nullable=False,
        default=SupplierStatus.ACTIVE
    )
    merged_into_supplier_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("suppliers.id", ondelete="SET NULL"),
        nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )

    organization: Mapped["OrganizationProfile"] = relationship("OrganizationProfile")
    province: Mapped[Optional["Province"]] = relationship("Province")
    aliases: Mapped[List["SupplierAlias"]] = relationship(
        "SupplierAlias",
        back_populates="supplier",
        cascade="all, delete-orphan"
    )
    merged_into: Mapped[Optional["Supplier"]] = relationship(
        "Supplier",
        remote_side="[Supplier.id]"
    )

    __table_args__ = (
        UniqueConstraint("organization_id", "tax_code", name="uq_supplier_tax_org"),
        UniqueConstraint("organization_id", "id", name="uq_suppliers_tenant_id"),
    )


class SupplierAlias(Base, UUIDMixin):
    """Stores fuzzy matching name aliases for a supplier."""
    __tablename__ = "supplier_aliases"

    supplier_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("suppliers.id", ondelete="CASCADE"),
        nullable=False
    )
    alias_name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_project_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    confidence_score: Mapped[Optional[float]] = mapped_column(Numeric(5, 4), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now
    )

    supplier: Mapped["Supplier"] = relationship("Supplier", back_populates="aliases")


class Manufacturer(Base, UUIDMixin, TimestampMixin):
    """Represents a product manufacturer."""
    __tablename__ = "manufacturers"

    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    country_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("countries.id", ondelete="SET NULL"),
        nullable=True
    )
    website: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[ManufacturerStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ManufacturerStatus.ACTIVE
    )

    country: Mapped[Optional["Country"]] = relationship("Country")
    brands: Mapped[List["Brand"]] = relationship(
        "Brand",
        back_populates="manufacturer"
    )


class Brand(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Represents a product brand name."""
    __tablename__ = "brands"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    country_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("countries.id", ondelete="SET NULL"),
        nullable=True
    )
    manufacturer_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("manufacturers.id", ondelete="SET NULL"),
        nullable=True
    )
    status: Mapped[BrandStatus] = mapped_column(
        String(50),
        nullable=False,
        default=BrandStatus.ACTIVE
    )

    country: Mapped[Optional["Country"]] = relationship("Country")
    manufacturer: Mapped[Optional["Manufacturer"]] = relationship(
        "Manufacturer",
        back_populates="brands"
    )

    __table_args__ = (
        Index("uq_brand_name_lower", text("lower(name)"), unique=True),
    )


class SignerProfile(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Represents an authorized signature profile for appraisals."""
    __tablename__ = "signer_profiles"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="CASCADE"),
        nullable=False
    )
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    certificate_number: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    signature_image_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[SignerStatus] = mapped_column(
        String(50),
        nullable=False,
        default=SignerStatus.ACTIVE
    )

    organization: Mapped["OrganizationProfile"] = relationship("OrganizationProfile")


class ProjectWorkflowStatus(str, enum.Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    ARCHIVED = "archived"
    CANCELLED = "cancelled"


class KnowledgeUpdateStatus(str, enum.Enum):
    PENDING = "pending"
    APPLIED = "applied"
    DEFERRED = "deferred"
    IGNORED = "ignored"


class AssetLineReviewStatus(str, enum.Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    FLAGGED = "flagged"
    REJECTED = "rejected"


class AssetLineValidationStatus(str, enum.Enum):
    UNVALIDATED = "unvalidated"
    VALID = "valid"
    INVALID = "invalid"
    WARNING = "warning"


class ProjectFileCategory(str, enum.Enum):
    INPUT_CONTRACT = "input_contract"
    REFERENCE_DOC = "reference_doc"
    APPRAISAL_REPORT = "appraisal_report"
    SUPPORT_FILE = "support_file"
    OTHER = "other"


class FileProcessingStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class Project(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Represents a valuation project in the system."""
    __tablename__ = "projects"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="CASCADE"),
        nullable=False
    )
    customer_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    current_preliminary_import_batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid, nullable=True
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[ProjectWorkflowStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ProjectWorkflowStatus.DRAFT
    )
    knowledge_status: Mapped[KnowledgeUpdateStatus] = mapped_column(
        String(50),
        nullable=False,
        default=KnowledgeUpdateStatus.PENDING
    )
    fee_amount: Mapped[float] = mapped_column(Numeric(15, 2), nullable=False, default=0.0)
    fee_currency_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("currencies.id", ondelete="SET NULL"),
        nullable=True
    )
    signer_profile_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("signer_profiles.id", ondelete="SET NULL"),
        nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )

    organization: Mapped["OrganizationProfile"] = relationship("OrganizationProfile")
    customer: Mapped[Optional["Customer"]] = relationship(
        "Customer", foreign_keys=[customer_id]
    )
    currency: Mapped[Optional["Currency"]] = relationship("Currency")
    signer_profile: Mapped[Optional["SignerProfile"]] = relationship("SignerProfile")

    asset_lines: Mapped[List["ProjectAssetLine"]] = relationship(
        "ProjectAssetLine",
        back_populates="project",
        cascade="all, delete-orphan"
    )
    files: Mapped[List["ProjectFile"]] = relationship(
        "ProjectFile",
        back_populates="project",
        cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_project_code_org"),
        UniqueConstraint(
            "organization_id",
            "customer_id",
            "id",
            name="uq_s13_pr004_project_tenant_customer_id",
        ),
        UniqueConstraint("organization_id", "id", name="uq_projects_tenant_id"),
        ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            name="fk_project_customer_tenant",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "id", "current_preliminary_import_batch_id"],
            [
                "project_asset_import_batches.organization_id",
                "project_asset_import_batches.project_id",
                "project_asset_import_batches.id",
            ],
            name="fk_project_current_preliminary_batch_tenant",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        Index("idx_project_current_preliminary_batch", "current_preliminary_import_batch_id"),
        CheckConstraint("fee_amount >= 0", name="chk_project_fee_positive"),
    )


class ProjectAssetLine(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Represents a single line item of assets under evaluation in a project."""
    __tablename__ = "project_asset_lines"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False
    )
    asset_name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    quantity: Mapped[float] = mapped_column(Numeric(15, 4), nullable=False, default=1.0)
    unit_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("units.id", ondelete="SET NULL"),
        nullable=True
    )
    raw_price: Mapped[Optional[float]] = mapped_column(Numeric(15, 2), nullable=True)
    raw_price_currency_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("currencies.id", ondelete="SET NULL"),
        nullable=True
    )
    appraised_unit_price: Mapped[Optional[float]] = mapped_column(Numeric(15, 2), nullable=True)
    appraised_currency_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("currencies.id", ondelete="SET NULL"),
        nullable=True
    )
    review_status: Mapped[AssetLineReviewStatus] = mapped_column(
        String(50),
        nullable=False,
        default=AssetLineReviewStatus.PENDING
    )
    validation_status: Mapped[AssetLineValidationStatus] = mapped_column(
        String(50),
        nullable=False,
        default=AssetLineValidationStatus.UNVALIDATED
    )
    brand_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("brands.id", ondelete="SET NULL"),
        nullable=True
    )
    manufacturer_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("manufacturers.id", ondelete="SET NULL"),
        nullable=True
    )

    # S12-PR-004 Excel Apply lineage (nullable for manual lines)
    source_import_batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("project_asset_import_batches.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    source_staging_row_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("project_asset_import_staging_rows.id", ondelete="RESTRICT"),
        nullable=True,
        unique=True,
        index=True,
    )

    # Future Placeholders
    matched_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    matched_knowledge_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    taxonomy_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)

    suggested_taxonomy_node_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("taxonomy_nodes.id", ondelete="RESTRICT"),
        nullable=True
    )
    approved_taxonomy_node_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("taxonomy_nodes.id", ondelete="RESTRICT"),
        nullable=True
    )
    suggested_canonical_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=True
    )
    approved_canonical_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=True
    )
    suggested_asset_variant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("asset_variants.id", ondelete="RESTRICT"),
        nullable=True
    )
    approved_asset_variant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("asset_variants.id", ondelete="RESTRICT"),
        nullable=True
    )

    project: Mapped["Project"] = relationship("Project", back_populates="asset_lines")
    unit: Mapped[Optional["Unit"]] = relationship("Unit")
    raw_price_currency: Mapped[Optional["Currency"]] = relationship(
        "Currency",
        foreign_keys=[raw_price_currency_id]
    )
    appraised_currency: Mapped[Optional["Currency"]] = relationship(
        "Currency",
        foreign_keys=[appraised_currency_id]
    )
    brand: Mapped[Optional["Brand"]] = relationship("Brand")
    manufacturer: Mapped[Optional["Manufacturer"]] = relationship("Manufacturer")

    suggested_taxonomy_node: Mapped[Optional["TaxonomyNode"]] = relationship(
        "TaxonomyNode",
        foreign_keys=[suggested_taxonomy_node_id]
    )
    approved_taxonomy_node: Mapped[Optional["TaxonomyNode"]] = relationship(
        "TaxonomyNode",
        foreign_keys=[approved_taxonomy_node_id]
    )
    suggested_canonical_asset: Mapped[Optional["CanonicalAsset"]] = relationship(
        "CanonicalAsset",
        foreign_keys=[suggested_canonical_asset_id]
    )
    approved_canonical_asset: Mapped[Optional["CanonicalAsset"]] = relationship(
        "CanonicalAsset",
        foreign_keys=[approved_canonical_asset_id]
    )
    suggested_asset_variant: Mapped[Optional["AssetVariant"]] = relationship(
        "AssetVariant",
        foreign_keys=[suggested_asset_variant_id]
    )
    approved_asset_variant: Mapped[Optional["AssetVariant"]] = relationship(
        "AssetVariant",
        foreign_keys=[approved_asset_variant_id]
    )

    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_project_asset_lines_project_id"),
        CheckConstraint("quantity >= 0", name="chk_asset_quantity_positive"),
        CheckConstraint("raw_price >= 0", name="chk_asset_raw_price_positive"),
        CheckConstraint("appraised_unit_price >= 0", name="chk_asset_appraised_price_positive"),
    )


class ProjectFile(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Represents a file uploaded as part of a project."""
    __tablename__ = "project_files"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_category: Mapped[ProjectFileCategory] = mapped_column(
        String(50),
        nullable=False,
        default=ProjectFileCategory.SUPPORT_FILE
    )
    file_size: Mapped[int] = mapped_column(nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    storage_object_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    processing_status: Mapped[FileProcessingStatus] = mapped_column(
        String(50),
        nullable=False,
        default=FileProcessingStatus.PENDING
    )
    extracted_metadata: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )

    project: Mapped["Project"] = relationship("Project", back_populates="files")
    uploader: Mapped["User"] = relationship("User")

    __table_args__ = (
        CheckConstraint("file_size >= 0", name="chk_file_size_positive"),
    )


class PreliminaryResultArtifact(Base, UUIDMixin):
    """Immutable, versioned preliminary-result file and source-snapshot lineage."""

    __tablename__ = "preliminary_result_artifacts"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    customer_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), nullable=False
    )
    content_checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_object_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    source_snapshot_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    request_digest_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    lineage_manifest: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False
    )
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "project_id",
            "version",
            name="uq_preliminary_result_project_version",
        ),
        UniqueConstraint(
            "storage_object_key", name="uq_preliminary_result_storage_object"
        ),
        UniqueConstraint(
            "organization_id", "project_id", "id",
            name="uq_preliminary_result_tenant_project_id_without_customer",
        ),
        Index(
            "uq_preliminary_result_idempotency",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_preliminary_result_project_without_customer",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            name="fk_preliminary_result_customer_tenant",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "created_by_user_id"],
            ["users.organization_id", "users.id"],
            name="fk_preliminary_result_creator_tenant",
            ondelete="RESTRICT",
        ),
        CheckConstraint("version > 0", name="chk_preliminary_result_version"),
        CheckConstraint("file_size_bytes >= 0", name="chk_preliminary_result_size"),
        CheckConstraint(
            "length(content_checksum_sha256) = 64 "
            "AND content_checksum_sha256 = lower(content_checksum_sha256) "
            "AND content_checksum_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_preliminary_result_content_checksum",
        ),
        CheckConstraint(
            "length(source_snapshot_sha256) = 64 "
            "AND source_snapshot_sha256 = lower(source_snapshot_sha256) "
            "AND source_snapshot_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_preliminary_result_source_snapshot",
        ),
        CheckConstraint(
            "idempotency_key IS NULL OR length(trim(idempotency_key)) > 0",
            name="chk_preliminary_result_idempotency_trim",
        ),
        CheckConstraint(
            "request_digest_sha256 IS NULL OR ("
            "length(request_digest_sha256) = 64 "
            "AND request_digest_sha256 = lower(request_digest_sha256) "
            "AND request_digest_sha256 ~ '^[0-9a-f]{64}$')",
            name="chk_preliminary_result_request_digest",
        ),
        CheckConstraint(
            "(idempotency_key IS NULL) = (request_digest_sha256 IS NULL)",
            name="chk_preliminary_result_request_pairing",
        ),
        Index("idx_preliminary_result_project", "organization_id", "project_id"),
    )


class ProjectOfficialIntakeCommit(Base, UUIDMixin):
    """Append-only business fact for the official-intake commit boundary."""

    __tablename__ = "project_official_intake_commits"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    preliminary_result_artifact_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    preliminary_result_version: Mapped[int] = mapped_column(Integer, nullable=False)
    preliminary_result_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_snapshot_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    project_version_before: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_digest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    committed_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    committed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    __table_args__ = (
        UniqueConstraint(
            "organization_id", "project_id", name="uq_official_intake_project"
        ),
        UniqueConstraint(
            "organization_id", "project_id", "id", "preliminary_result_artifact_id",
            name="uq_official_intake_seal_lineage",
        ),
        UniqueConstraint(
            "organization_id", "idempotency_key", name="uq_official_intake_idempotency"
        ),
        ForeignKeyConstraint(
            ["organization_id", "customer_id", "project_id"],
            ["projects.organization_id", "projects.customer_id", "projects.id"],
            name="fk_official_intake_project_tenant",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "organization_id",
                "project_id",
                "preliminary_result_artifact_id",
            ],
            [
                "preliminary_result_artifacts.organization_id",
                "preliminary_result_artifacts.project_id",
                "preliminary_result_artifacts.id",
            ],
            name="fk_official_intake_artifact_without_customer",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "committed_by_user_id"],
            ["users.organization_id", "users.id"],
            name="fk_official_intake_actor_tenant",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "preliminary_result_version > 0", name="chk_official_intake_artifact_version"
        ),
        CheckConstraint(
            "project_version_before > 0", name="chk_official_intake_project_version"
        ),
        CheckConstraint(
            "length(trim(idempotency_key)) > 0", name="chk_official_intake_idempotency"
        ),
        CheckConstraint(
            "length(preliminary_result_sha256) = 64 "
            "AND preliminary_result_sha256 = lower(preliminary_result_sha256) "
            "AND preliminary_result_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_official_intake_result_checksum",
        ),
        CheckConstraint(
            "length(source_snapshot_sha256) = 64 "
            "AND source_snapshot_sha256 = lower(source_snapshot_sha256) "
            "AND source_snapshot_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_official_intake_source_snapshot",
        ),
        CheckConstraint(
            "length(request_digest_sha256) = 64 "
            "AND request_digest_sha256 = lower(request_digest_sha256) "
            "AND request_digest_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_official_intake_request_digest",
        ),
        Index("idx_official_intake_project", "organization_id", "project_id"),
    )


class PreliminaryProjectLifecycleCommandReceipt(Base, UUIDMixin):
    """Immutable replay identity for the two Pre-case Project lifecycle commands."""

    __tablename__ = "preliminary_project_lifecycle_command_receipts"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    command_type: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_digest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    expected_project_version: Mapped[int] = mapped_column(Integer, nullable=False)
    committed_project_version: Mapped[int] = mapped_column(Integer, nullable=False)
    target_customer_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    previous_import_batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    target_import_batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "organization_id", "idempotency_key", name="uq_preliminary_lifecycle_idempotency"
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_preliminary_lifecycle_project_tenant", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "actor_user_id"],
            ["users.organization_id", "users.id"],
            name="fk_preliminary_lifecycle_actor_tenant", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "target_customer_id"],
            ["customers.organization_id", "customers.id"],
            name="fk_preliminary_lifecycle_customer_tenant", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "target_import_batch_id"],
            [
                "project_asset_import_batches.organization_id",
                "project_asset_import_batches.project_id",
                "project_asset_import_batches.id",
            ],
            name="fk_preliminary_lifecycle_target_batch_tenant", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "previous_import_batch_id"],
            [
                "project_asset_import_batches.organization_id",
                "project_asset_import_batches.project_id",
                "project_asset_import_batches.id",
            ],
            name="fk_preliminary_lifecycle_previous_batch_tenant", ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(command_type = 'BindPreliminaryProjectCustomer' "
            "AND target_customer_id IS NOT NULL AND target_import_batch_id IS NULL "
            "AND previous_import_batch_id IS NULL) OR "
            "(command_type = 'SwitchCurrentPreliminaryImportBatch' "
            "AND target_customer_id IS NULL AND target_import_batch_id IS NOT NULL "
            "AND previous_import_batch_id IS NOT NULL)",
            name="chk_preliminary_lifecycle_outcome_shape",
        ),
        CheckConstraint(
            "length(trim(idempotency_key)) > 0", name="chk_preliminary_lifecycle_key"
        ),
        CheckConstraint(
            "request_digest_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_preliminary_lifecycle_digest",
        ),
        CheckConstraint(
            "expected_project_version > 0 AND committed_project_version = expected_project_version + 1",
            name="chk_preliminary_lifecycle_versions",
        ),
        Index("idx_preliminary_lifecycle_project", "organization_id", "project_id"),
    )


class ProjectAssetReviewSeal(Base, UUIDMixin):
    """Immutable initial authoritative membership created by guarded Apply."""

    __tablename__ = "project_asset_review_seals"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    official_intake_commit_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    preliminary_result_artifact_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    import_batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_artifact_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    structure_snapshot_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    mapping_decision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    staging_usage_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    lineage_manifest: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False
    )
    correspondence: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False
    )
    entry_lineage_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    authoritative_set_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    membership_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    actor_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default=func.now()
    )
    contract_version: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("organization_id", "project_id", name="uq_asset_review_seal_project"),
        UniqueConstraint("organization_id", "project_id", "id", name="uq_ar_seal_scope"),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_asset_review_seal_project", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "official_intake_commit_id",
             "preliminary_result_artifact_id"],
            ["project_official_intake_commits.organization_id",
             "project_official_intake_commits.project_id",
             "project_official_intake_commits.id",
             "project_official_intake_commits.preliminary_result_artifact_id"],
            name="fk_asset_review_seal_intake_result", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "import_batch_id"],
            ["project_asset_import_batches.organization_id",
             "project_asset_import_batches.project_id", "project_asset_import_batches.id"],
            name="fk_asset_review_seal_batch", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "import_batch_id", "source_artifact_id"],
            ["import_source_artifacts.organization_id", "import_source_artifacts.project_id",
             "import_source_artifacts.import_batch_id", "import_source_artifacts.id"],
            name="fk_asset_review_seal_source", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "import_batch_id", "source_artifact_id",
             "structure_snapshot_id", "mapping_decision_id"],
            ["column_mapping_decisions.organization_id", "column_mapping_decisions.project_id",
             "column_mapping_decisions.import_batch_id", "column_mapping_decisions.source_artifact_id",
             "column_mapping_decisions.structure_snapshot_id", "column_mapping_decisions.id"],
            name="fk_asset_review_seal_mapping", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "import_batch_id", "source_artifact_id",
             "structure_snapshot_id", "staging_usage_id"],
            ["column_mapping_profile_usages.organization_id",
             "column_mapping_profile_usages.project_id", "column_mapping_profile_usages.import_batch_id",
             "column_mapping_profile_usages.source_artifact_id",
             "column_mapping_profile_usages.structure_snapshot_id", "column_mapping_profile_usages.id"],
            name="fk_asset_review_seal_usage", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "actor_user_id"], ["users.organization_id", "users.id"],
            name="fk_asset_review_seal_actor", ondelete="RESTRICT",
        ),
        CheckConstraint("membership_version = 1", name="chk_asset_review_seal_membership"),
        CheckConstraint(
            "contract_version = 's12-post-intake-guarded-apply-v2'",
            name="chk_asset_review_seal_contract",
        ),
        CheckConstraint(
            "entry_lineage_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_asset_review_seal_entry_digest",
        ),
        CheckConstraint(
            "authoritative_set_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_asset_review_seal_set_digest",
        ),
        CheckConstraint(
            "jsonb_typeof(lineage_manifest) = 'object'",
            name="chk_asset_review_seal_manifest",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "CASE WHEN jsonb_typeof(correspondence) = 'array' "
            "THEN jsonb_array_length(correspondence) > 0 ELSE false END",
            name="chk_asset_review_seal_correspondence",
        ).ddl_if(dialect="postgresql"),
    )


class PreliminaryAnalysisFinalizeAttempt(Base, UUIDMixin):
    __tablename__ = "preliminary_analysis_finalize_attempts"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    command_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    state_version: Mapped[int] = mapped_column(Integer, nullable=False)
    execution_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    lineage: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    row_binding_proof: Mapped[Optional[dict]] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    committed_snapshot_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, unique=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now(),
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "project_id"], ["projects.organization_id", "projects.id"],
            name="fk_analysis_attempt_project_tenant", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "committed_snapshot_id"],
            ["preliminary_analysis_snapshots.organization_id", "preliminary_analysis_snapshots.project_id",
             "preliminary_analysis_snapshots.id"],
            name="fk_analysis_attempt_snapshot_tenant", ondelete="RESTRICT",
        ),
        UniqueConstraint("organization_id", "command_id", name="uq_analysis_attempt_command"),
        CheckConstraint(
            "status IN ('RECEIVED', 'IN_PROGRESS', 'UNKNOWN', 'COMMITTED', 'REJECTED_TERMINAL')",
            name="ck_analysis_attempt_status",
        ),
        CheckConstraint(
            "state_version >= 1 AND execution_generation >= 0", name="ck_analysis_attempt_versions",
        ),
        CheckConstraint(
            "(status = 'COMMITTED') = (committed_snapshot_id IS NOT NULL)",
            name="ck_analysis_attempt_committed_snapshot",
        ),
        Index(
            "uq_analysis_attempt_open_project", "organization_id", "project_id", unique=True,
            postgresql_where=text("status IN ('RECEIVED', 'IN_PROGRESS', 'UNKNOWN')"),
            sqlite_where=text("status IN ('RECEIVED', 'IN_PROGRESS', 'UNKNOWN')"),
        ),
    )


class PreliminaryAnalysisSnapshot(Base, UUIDMixin):
    """Immutable, versioned authoritative fact for preliminary catalog/price analysis."""

    __tablename__ = "preliminary_analysis_snapshots"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    customer_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    import_batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_artifact_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    structure_snapshot_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    mapping_decision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    mapping_profile_usage_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_artifact_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    mapping_decision_digest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    profile_usage_mapping_digest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    line_manifest: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False
    )
    line_manifest_digest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_digest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    finalized_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    finalized_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "project_id",
            "version",
            name="uq_preliminary_analysis_project_version",
        ),
        UniqueConstraint(
            "organization_id", "project_id", "id", name="uq_preliminary_analysis_tenant_snapshot",
        ),
        UniqueConstraint(
            "organization_id",
            "idempotency_key",
            name="uq_preliminary_analysis_idempotency",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_preliminary_analysis_project_without_customer",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            name="fk_preliminary_analysis_customer_tenant",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "import_batch_id"],
            [
                "project_asset_import_batches.organization_id",
                "project_asset_import_batches.project_id",
                "project_asset_import_batches.id",
            ],
            name="fk_preliminary_analysis_batch_tenant",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "organization_id",
                "project_id",
                "import_batch_id",
                "source_artifact_id",
            ],
            [
                "import_source_artifacts.organization_id",
                "import_source_artifacts.project_id",
                "import_source_artifacts.import_batch_id",
                "import_source_artifacts.id",
            ],
            name="fk_preliminary_analysis_artifact_tenant",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "organization_id",
                "project_id",
                "import_batch_id",
                "source_artifact_id",
                "structure_snapshot_id",
            ],
            [
                "workbook_structure_snapshots.organization_id",
                "workbook_structure_snapshots.project_id",
                "workbook_structure_snapshots.import_batch_id",
                "workbook_structure_snapshots.source_artifact_id",
                "workbook_structure_snapshots.id",
            ],
            name="fk_preliminary_analysis_structure_tenant",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "organization_id",
                "project_id",
                "import_batch_id",
                "source_artifact_id",
                "structure_snapshot_id",
                "mapping_decision_id",
            ],
            [
                "column_mapping_decisions.organization_id",
                "column_mapping_decisions.project_id",
                "column_mapping_decisions.import_batch_id",
                "column_mapping_decisions.source_artifact_id",
                "column_mapping_decisions.structure_snapshot_id",
                "column_mapping_decisions.id",
            ],
            name="fk_preliminary_analysis_decision_without_customer",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "organization_id",
                "project_id",
                "import_batch_id",
                "source_artifact_id",
                "structure_snapshot_id",
                "mapping_profile_usage_id",
            ],
            [
                "column_mapping_profile_usages.organization_id",
                "column_mapping_profile_usages.project_id",
                "column_mapping_profile_usages.import_batch_id",
                "column_mapping_profile_usages.source_artifact_id",
                "column_mapping_profile_usages.structure_snapshot_id",
                "column_mapping_profile_usages.id",
            ],
            name="fk_preliminary_analysis_usage_tenant",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "finalized_by_user_id"],
            ["users.organization_id", "users.id"],
            name="fk_preliminary_analysis_actor_tenant",
            ondelete="RESTRICT",
        ),
        CheckConstraint("version > 0", name="chk_preliminary_analysis_version"),
        CheckConstraint(
            "source_artifact_generation > 0",
            name="chk_preliminary_analysis_generation",
        ),
        CheckConstraint(
            "length(mapping_decision_digest_sha256) = 64 "
            "AND mapping_decision_digest_sha256 = lower(mapping_decision_digest_sha256) "
            "AND mapping_decision_digest_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_preliminary_analysis_decision_digest",
        ),
        CheckConstraint(
            "length(profile_usage_mapping_digest_sha256) = 64 "
            "AND profile_usage_mapping_digest_sha256 = lower(profile_usage_mapping_digest_sha256) "
            "AND profile_usage_mapping_digest_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_preliminary_analysis_usage_digest",
        ),
        CheckConstraint(
            "length(line_manifest_digest_sha256) = 64 "
            "AND line_manifest_digest_sha256 = lower(line_manifest_digest_sha256) "
            "AND line_manifest_digest_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_preliminary_analysis_line_manifest_digest",
        ),
        CheckConstraint(
            "length(trim(idempotency_key)) > 0",
            name="chk_preliminary_analysis_idempotency",
        ),
        CheckConstraint(
            "length(request_digest_sha256) = 64 "
            "AND request_digest_sha256 = lower(request_digest_sha256) "
            "AND request_digest_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_preliminary_analysis_request_digest",
        ),
        Index("idx_preliminary_analysis_project", "organization_id", "project_id"),
    )



class AuditEvent(Base, UUIDMixin):
    """Stores append-only audit log events for system and user mutations."""
    __tablename__ = "audit_events"

    organization_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="SET NULL"),
        nullable=True
    )
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True
    )
    command_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    event_name: Mapped[str] = mapped_column(String(128), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(128), nullable=False)
    entity_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )
    correlation_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    # Relationships
    organization: Mapped[Optional["OrganizationProfile"]] = relationship("OrganizationProfile")
    actor: Mapped[Optional["User"]] = relationship("User")

    __table_args__ = (
        UniqueConstraint("organization_id", "actor_user_id", "entity_id", "id", name="uq_pcreate_audit_binding"),
        Index("idx_audit_event_org", "organization_id"),
        Index("idx_audit_event_actor", "actor_user_id"),
        Index("idx_audit_event_entity", "entity_type", "entity_id"),
    )


class PreliminaryProjectCreateReceipt(Base, UUIDMixin):
    """Append-only identity and canonical input of an acknowledged create command."""

    __tablename__ = "preliminary_project_create_receipts"

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    project_code: Mapped[str] = mapped_column(String(39), nullable=False)
    audit_event_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    canonical_version: Mapped[str] = mapped_column(String(32), nullable=False)
    canonical_payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("organization_id", "actor_user_id", "request_id", name="uq_pcreate_scope"),
        UniqueConstraint("project_id", name="uq_pcreate_project"),
        UniqueConstraint("audit_event_id", name="uq_pcreate_audit"),
        CheckConstraint("canonical_version = 'preliminary-create-v1'", name="ck_pcreate_version"),
        CheckConstraint("project_code ~ '^[0-9]{39}$'", name="ck_pcreate_code"),
        CheckConstraint("payload_digest ~ '^[0-9a-f]{64}$'", name="ck_pcreate_digest"),
        CheckConstraint("octet_length(canonical_payload) BETWEEN 1 AND 60000", name="ck_pcreate_payload_size"),
        ForeignKeyConstraint(["organization_id"], ["organization_profiles.id"], name="fk_pcreate_org", ondelete="RESTRICT"),
        ForeignKeyConstraint(["organization_id", "actor_user_id"], ["users.organization_id", "users.id"], name="fk_pcreate_actor", ondelete="RESTRICT"),
        ForeignKeyConstraint(["organization_id", "project_id"], ["projects.organization_id", "projects.id"], name="fk_pcreate_project", ondelete="RESTRICT"),
        ForeignKeyConstraint(["organization_id", "actor_user_id", "project_id", "audit_event_id"], ["audit_events.organization_id", "audit_events.actor_user_id", "audit_events.entity_id", "audit_events.id"], name="fk_pcreate_audit", ondelete="RESTRICT"),
    )


# ==================================================
# TAXONOMY CORE ENUMS & MODELS
# ==================================================

class TaxonomyNodeLevel(str, enum.Enum):
    DOMAIN = "domain"
    CATEGORY = "category"
    SUBCATEGORY = "subcategory"
    GROUP = "group"


class TaxonomyStatus(str, enum.Enum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    REJECTED = "rejected"
    MERGED = "merged"


class AssetFamilyStatus(str, enum.Enum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    REJECTED = "rejected"
    MERGED = "merged"


class AssetDNAStatus(str, enum.Enum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    ACTIVE = "active"
    DEPRECATED = "deprecated"


class AssetAttributeDataType(str, enum.Enum):
    STRING = "string"
    NUMBER = "number"
    BOOLEAN = "boolean"
    ENUM = "enum"
    DATE = "date"


class AssetAttributeScope(str, enum.Enum):
    CANONICAL = "canonical"
    VARIANT = "variant"
    BOTH = "both"


class TaxonomyChangeRequestStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class TaxonomyNode(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Represents a node in the hierarchical equipment/asset taxonomy."""
    __tablename__ = "taxonomy_nodes"

    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("taxonomy_nodes.id", ondelete="CASCADE"),
        nullable=True
    )
    level: Mapped[TaxonomyNodeLevel] = mapped_column(String(50), nullable=False)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name_vi: Mapped[str] = mapped_column(String(255), nullable=False)
    name_en: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[TaxonomyStatus] = mapped_column(
        String(50),
        nullable=False,
        default=TaxonomyStatus.DRAFT
    )
    is_system_seed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    merged_into_node_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("taxonomy_nodes.id"),
        nullable=True
    )
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id"),
        nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id"),
        nullable=False
    )

    # Relationships
    parent: Mapped[Optional["TaxonomyNode"]] = relationship(
        "TaxonomyNode",
        remote_side="TaxonomyNode.id",
        back_populates="children",
        foreign_keys=[parent_id]
    )
    children: Mapped[List["TaxonomyNode"]] = relationship(
        "TaxonomyNode",
        back_populates="parent",
        foreign_keys=[parent_id],
        cascade="all, delete-orphan"
    )
    creator: Mapped["User"] = relationship("User", foreign_keys=[created_by])
    approver: Mapped[Optional["User"]] = relationship("User", foreign_keys=[approved_by])


class AssetFamily(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Represents a logical grouping of canonical assets within a taxonomy group."""
    __tablename__ = "asset_families"

    taxonomy_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("taxonomy_nodes.id", ondelete="RESTRICT"),
        nullable=False
    )
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name_vi: Mapped[str] = mapped_column(String(255), nullable=False)
    default_unit_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("units.id", ondelete="SET NULL"),
        nullable=True
    )
    status: Mapped[AssetFamilyStatus] = mapped_column(
        String(50),
        nullable=False,
        default=AssetFamilyStatus.DRAFT
    )
    is_system_seed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id"),
        nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    # Relationships
    taxonomy_node: Mapped["TaxonomyNode"] = relationship("TaxonomyNode")
    default_unit: Mapped[Optional["Unit"]] = relationship("Unit")
    dna_schemas: Mapped[List["AssetDNA"]] = relationship(
        "AssetDNA",
        back_populates="asset_family",
        cascade="all, delete-orphan"
    )


class AssetDNA(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Represents a versioned schema template mapping technical attributes to a family."""
    __tablename__ = "asset_dna"

    asset_family_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("asset_families.id", ondelete="CASCADE"),
        nullable=False
    )
    version: Mapped[int] = mapped_column(nullable=False, default=1)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[AssetDNAStatus] = mapped_column(
        String(50),
        nullable=False,
        default=AssetDNAStatus.DRAFT
    )
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id"),
        nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    # Relationships
    asset_family: Mapped["AssetFamily"] = relationship("AssetFamily", back_populates="dna_schemas")
    attributes: Mapped[List["AssetAttributeDefinition"]] = relationship(
        "AssetAttributeDefinition",
        back_populates="asset_dna",
        cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index(
            "uq_active_dna_per_family",
            "asset_family_id",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'")
        ),
    )


class AssetAttributeDefinition(Base, UUIDMixin, TimestampMixin):
    """Represents a schema validation rule for individual characteristics inside a DNA template."""
    __tablename__ = "asset_attribute_definitions"

    asset_dna_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("asset_dna.id", ondelete="CASCADE"),
        nullable=False
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    label_vi: Mapped[str] = mapped_column(String(255), nullable=False)
    data_type: Mapped[AssetAttributeDataType] = mapped_column(String(50), nullable=False)
    unit_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("units.id", ondelete="SET NULL"),
        nullable=True
    )
    scope: Mapped[AssetAttributeScope] = mapped_column(
        String(50),
        nullable=False,
        default=AssetAttributeScope.BOTH
    )
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_variant_defining: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_searchable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    enum_values: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    validation_rule: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    # Relationships
    asset_dna: Mapped["AssetDNA"] = relationship("AssetDNA", back_populates="attributes")
    unit: Mapped[Optional["Unit"]] = relationship("Unit")

    __table_args__ = (
        UniqueConstraint("asset_dna_id", "key", name="uq_attribute_definition_dna_key"),
    )


class TaxonomyChangeRequest(Base, UUIDMixin, TimestampMixin):
    """Represents a user-proposed taxonomy node change request requiring review."""
    __tablename__ = "taxonomy_change_requests"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="CASCADE"),
        nullable=False
    )
    change_type: Mapped[str] = mapped_column(String(50), nullable=False)
    node_level: Mapped[str] = mapped_column(String(50), nullable=False)
    parent_node_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("taxonomy_nodes.id"),
        nullable=True
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name_vi: Mapped[str] = mapped_column(String(255), nullable=False)
    name_en: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[TaxonomyChangeRequestStatus] = mapped_column(
        String(50),
        nullable=False,
        default=TaxonomyChangeRequestStatus.PENDING
    )
    review_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id"),
        nullable=True
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id"),
        nullable=False
    )

    # Relationships
    organization: Mapped["OrganizationProfile"] = relationship("OrganizationProfile")
    creator: Mapped["User"] = relationship("User", foreign_keys=[created_by])
    reviewer: Mapped[Optional["User"]] = relationship("User", foreign_keys=[reviewed_by])


# ==================================================
# CANONICAL ASSET ENUMS & MODELS
# ==================================================

class CanonicalAssetStatus(str, enum.Enum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    MERGED = "merged"
    REJECTED = "rejected"


class CanonicalAssetMaturity(str, enum.Enum):
    DRAFT = "draft"
    OBSERVED = "observed"
    REVIEWED = "reviewed"
    VALIDATED = "validated"
    CANONICAL = "canonical"
    DEPRECATED = "deprecated"


class AttributeValueSource(str, enum.Enum):
    MANUAL = "manual"
    AI = "ai"
    IMPORT = "import"
    KNOWLEDGE = "knowledge"


class CanonicalAsset(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Represents a master/canonical asset record in the catalog."""
    __tablename__ = "canonical_assets"

    asset_family_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("asset_families.id", ondelete="RESTRICT"),
        nullable=False
    )
    primary_taxonomy_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("taxonomy_nodes.id", ondelete="RESTRICT"),
        nullable=False
    )
    standard_name: Mapped[str] = mapped_column(String(255), nullable=False)
    short_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    brand_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("brands.id", ondelete="SET NULL"),
        nullable=True
    )
    manufacturer_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("manufacturers.id", ondelete="SET NULL"),
        nullable=True
    )
    country_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("countries.id", ondelete="SET NULL"),
        nullable=True
    )
    model_code: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    maturity_level: Mapped[CanonicalAssetMaturity] = mapped_column(
        String(50),
        nullable=False,
        default=CanonicalAssetMaturity.DRAFT
    )
    status: Mapped[CanonicalAssetStatus] = mapped_column(
        String(50),
        nullable=False,
        default=CanonicalAssetStatus.DRAFT
    )
    merged_into_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("canonical_assets.id"),
        nullable=True
    )
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id"),
        nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    # Relationships
    asset_family: Mapped["AssetFamily"] = relationship("AssetFamily")
    primary_taxonomy_node: Mapped["TaxonomyNode"] = relationship("TaxonomyNode")
    brand: Mapped[Optional["Brand"]] = relationship("Brand")
    manufacturer: Mapped[Optional["Manufacturer"]] = relationship("Manufacturer")
    country: Mapped[Optional["Country"]] = relationship("Country")
    attributes: Mapped[List["CanonicalAssetAttributeValue"]] = relationship(
        "CanonicalAssetAttributeValue",
        back_populates="canonical_asset",
        cascade="all, delete-orphan"
    )


class CanonicalAssetAttributeValue(Base, UUIDMixin):
    """Stores common, identity-level attribute values for CanonicalAsset."""
    __tablename__ = "canonical_asset_attribute_values"

    canonical_asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="CASCADE"),
        nullable=False
    )
    attribute_definition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("asset_attribute_definitions.id", ondelete="CASCADE"),
        nullable=False
    )
    value_string: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    value_number: Mapped[Optional[float]] = mapped_column(Numeric(18, 6), nullable=True)
    value_boolean: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    value_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    normalized_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    source: Mapped[AttributeValueSource] = mapped_column(
        String(50),
        nullable=False,
        default=AttributeValueSource.MANUAL
    )
    confidence_score: Mapped[Optional[float]] = mapped_column(Numeric(5, 4), nullable=True)

    # Relationships
    canonical_asset: Mapped["CanonicalAsset"] = relationship("CanonicalAsset", back_populates="attributes")
    attribute_definition: Mapped["AssetAttributeDefinition"] = relationship("AssetAttributeDefinition")


# ==================================================
# ASSET VARIANT ENUMS & MODELS
# ==================================================

class AssetVariantStatus(str, enum.Enum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    ACTIVE = "active"
    REJECTED = "rejected"
    DEPRECATED = "deprecated"


class AssetVariant(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Represents a specific configuration/variant of an asset family (e.g. power, capacity details)."""
    __tablename__ = "asset_variants"

    asset_family_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("asset_families.id", ondelete="RESTRICT"),
        nullable=False
    )
    canonical_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=True
    )
    code: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[AssetVariantStatus] = mapped_column(
        String(50),
        nullable=False,
        default=AssetVariantStatus.DRAFT
    )
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id"),
        nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    # Relationships
    asset_family: Mapped["AssetFamily"] = relationship("AssetFamily")
    canonical_asset: Mapped[Optional["CanonicalAsset"]] = relationship("CanonicalAsset")
    attributes: Mapped[List["AssetVariantAttributeValue"]] = relationship(
        "AssetVariantAttributeValue",
        back_populates="asset_variant",
        cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("canonical_asset_id", "code", name="uq_asset_variant_canonical_code"),
    )


class AssetVariantAttributeValue(Base, UUIDMixin):
    """Stores variant-specific technical attributes for AssetVariant."""
    __tablename__ = "asset_variant_attribute_values"

    asset_variant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("asset_variants.id", ondelete="CASCADE"),
        nullable=False
    )
    attribute_definition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("asset_attribute_definitions.id", ondelete="CASCADE"),
        nullable=False
    )
    value_string: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    value_number: Mapped[Optional[float]] = mapped_column(Numeric(18, 6), nullable=True)
    value_boolean: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    value_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    normalized_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    source: Mapped[AttributeValueSource] = mapped_column(
        String(50),
        nullable=False,
        default=AttributeValueSource.MANUAL
    )
    confidence_score: Mapped[Optional[float]] = mapped_column(Numeric(5, 4), nullable=True)

    # Relationships
    asset_variant: Mapped["AssetVariant"] = relationship("AssetVariant", back_populates="attributes")
    attribute_definition: Mapped["AssetAttributeDefinition"] = relationship("AssetAttributeDefinition")


# ==================================================
# ALIAS & IDENTITY CANDIDATE ENUMS & MODELS
# ==================================================

class AssetAliasScope(str, enum.Enum):
    CANONICAL = "canonical"
    VARIANT = "variant"


class AssetAliasStatus(str, enum.Enum):
    ACTIVE = "active"
    DEPRECATED = "deprecated"


class IdentityCandidateStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    IGNORED = "ignored"


def normalize_alias_helper(raw: str) -> str:
    import re
    if not raw:
        return ""
    # Downcase, strip special chars, collapse spaces
    s = raw.lower()
    s = re.sub(r'[^\w\s]', '', s)
    s = re.sub(r'\s+', ' ', s)
    return s.strip()


class AssetAlias(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Maps variation names or historical catalog labels to canonical assets or variants."""
    __tablename__ = "asset_aliases"

    alias_scope: Mapped[AssetAliasScope] = mapped_column(String(50), nullable=False)
    canonical_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=True
    )
    asset_variant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("asset_variants.id", ondelete="RESTRICT"),
        nullable=True
    )
    raw_alias: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_alias: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    status: Mapped[AssetAliasStatus] = mapped_column(
        String(50),
        nullable=False,
        default=AssetAliasStatus.ACTIVE
    )

    # Relationships
    canonical_asset: Mapped[Optional["CanonicalAsset"]] = relationship("CanonicalAsset")
    asset_variant: Mapped[Optional["AssetVariant"]] = relationship("AssetVariant")

    __table_args__ = (
        UniqueConstraint("normalized_alias", "canonical_asset_id", name="uq_alias_normalized_canonical"),
        UniqueConstraint("normalized_alias", "asset_variant_id", name="uq_alias_normalized_variant"),
    )


class IdentityCandidate(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Holds deterministic or AI suggested target proposals for raw project asset lines."""
    __tablename__ = "identity_candidates"

    project_asset_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_asset_lines.id", ondelete="RESTRICT"),
        nullable=False
    )
    proposed_canonical_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=True
    )
    proposed_asset_variant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("asset_variants.id", ondelete="RESTRICT"),
        nullable=True
    )
    proposed_taxonomy_node_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("taxonomy_nodes.id", ondelete="RESTRICT"),
        nullable=True
    )
    status: Mapped[IdentityCandidateStatus] = mapped_column(
        String(50),
        nullable=False,
        default=IdentityCandidateStatus.PENDING
    )
    confidence_score: Mapped[Optional[float]] = mapped_column(Numeric(5, 4), nullable=True)
    match_method: Mapped[str] = mapped_column(String(50), nullable=False)

    # Relationships
    project_asset_line: Mapped["ProjectAssetLine"] = relationship("ProjectAssetLine")
    proposed_canonical_asset: Mapped[Optional["CanonicalAsset"]] = relationship("CanonicalAsset")
    proposed_asset_variant: Mapped[Optional["AssetVariant"]] = relationship("AssetVariant")
    proposed_taxonomy_node: Mapped[Optional["TaxonomyNode"]] = relationship("TaxonomyNode")
    similarity_scores: Mapped[List["SimilarityScore"]] = relationship(
        "SimilarityScore",
        back_populates="identity_candidate",
        cascade="all, delete-orphan"
    )


class SimilarityScore(Base, UUIDMixin):
    """Stores detailed scoring breakdowns for an IdentityCandidate."""
    __tablename__ = "similarity_scores"

    identity_candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("identity_candidates.id", ondelete="CASCADE"),
        nullable=False
    )
    component: Mapped[str] = mapped_column(String(64), nullable=False)
    score: Mapped[float] = mapped_column(Numeric(5, 4), nullable=False)
    metadata_info: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    # Relationships
    identity_candidate: Mapped["IdentityCandidate"] = relationship("IdentityCandidate", back_populates="similarity_scores")


# ==================================================
# DUPLICATE, MERGE & REVIEW ENUMS & MODELS
# ==================================================

class DuplicateCandidateStatus(str, enum.Enum):
    PENDING = "pending"
    IGNORED = "ignored"
    RESOLVED = "resolved"


class MergeDecisionStatus(str, enum.Enum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    APPLIED = "applied"


class IdentityReviewStatus(str, enum.Enum):
    PENDING = "pending"
    REVIEWED = "reviewed"
    SKIPPED = "skipped"


class IdentityDecisionType(str, enum.Enum):
    APPROVE_CANDIDATE = "approve_candidate"
    MERGE_ASSETS = "merge_assets"
    IGNORE_CANDIDATE = "ignore_candidate"
    CREATE_NEW = "create_new"


class DuplicateCandidate(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Holds duplicate similarity proposals between two Canonical Assets."""
    __tablename__ = "duplicate_candidates"

    source_asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=False
    )
    target_asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=False
    )
    confidence_score: Mapped[float] = mapped_column(Numeric(5, 4), nullable=False)
    status: Mapped[DuplicateCandidateStatus] = mapped_column(
        String(50),
        nullable=False,
        default=DuplicateCandidateStatus.PENDING
    )
    metadata_info: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    # Relationships
    source_asset: Mapped["CanonicalAsset"] = relationship("CanonicalAsset", foreign_keys=[source_asset_id])
    target_asset: Mapped["CanonicalAsset"] = relationship("CanonicalAsset", foreign_keys=[target_asset_id])

    __table_args__ = (
        CheckConstraint("source_asset_id <> target_asset_id", name="chk_duplicate_diff_assets"),
    )


class MergeDecision(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Auditable log of canonical asset merge resolutions."""
    __tablename__ = "merge_decisions"

    source_asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=False
    )
    target_asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=False
    )
    status: Mapped[MergeDecisionStatus] = mapped_column(
        String(50),
        nullable=False,
        default=MergeDecisionStatus.PROPOSED
    )
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    configuration_flags: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    executed_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True
    )
    executed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    # Relationships
    source_asset: Mapped["CanonicalAsset"] = relationship("CanonicalAsset", foreign_keys=[source_asset_id])
    target_asset: Mapped["CanonicalAsset"] = relationship("CanonicalAsset", foreign_keys=[target_asset_id])
    executor: Mapped[Optional["User"]] = relationship("User")

    __table_args__ = (
        CheckConstraint("source_asset_id <> target_asset_id", name="chk_merge_diff_assets"),
    )


class IdentityReviewItem(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Proposals assigned to a human reviewer for asset line verification."""
    __tablename__ = "identity_review_items"

    project_asset_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_asset_lines.id", ondelete="RESTRICT"),
        nullable=False
    )
    identity_candidate_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("identity_candidates.id", ondelete="RESTRICT"),
        nullable=True
    )
    review_status: Mapped[IdentityReviewStatus] = mapped_column(
        String(50),
        nullable=False,
        default=IdentityReviewStatus.PENDING
    )
    reviewer_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    assigned_to: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True
    )
    reviewed_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    # Relationships
    project_asset_line: Mapped["ProjectAssetLine"] = relationship("ProjectAssetLine")
    identity_candidate: Mapped[Optional["IdentityCandidate"]] = relationship("IdentityCandidate")
    assignee: Mapped[Optional["User"]] = relationship("User", foreign_keys=[assigned_to])
    reviewer: Mapped[Optional["User"]] = relationship("User", foreign_keys=[reviewed_by])


class IdentityDecisionLog(Base, UUIDMixin):
    """Append-only audit trail of identity decision approvals or merges."""
    __tablename__ = "identity_decision_logs"

    project_asset_line_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_asset_lines.id", ondelete="RESTRICT"),
        nullable=False
    )
    decision_type: Mapped[IdentityDecisionType] = mapped_column(String(50), nullable=False)
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )
    details: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    # Relationships
    project_asset_line: Mapped["ProjectAssetLine"] = relationship("ProjectAssetLine")
    actor: Mapped[Optional["User"]] = relationship("User")


class EvidenceSourceType(str, enum.Enum):
    CATALOGUE = "catalogue"
    SUPPLIER = "supplier"
    INTERNET = "internet"
    MANUAL = "manual"
    AI = "ai"
    SYSTEM = "system"


class EvidenceFileStatus(str, enum.Enum):
    PENDING = "pending"
    ACTIVE = "active"
    ARCHIVED = "archived"


class EvidenceSensitivityLevel(str, enum.Enum):
    NORMAL = "normal"
    SENSITIVE = "sensitive"
    RESTRICTED = "restricted"


class EvidenceAccessType(str, enum.Enum):
    VIEW = "view"
    DOWNLOAD = "download"
    METADATA = "metadata"


class EvidenceSource(Base, UUIDMixin, TimestampMixin):
    """Tracks source providers or catalogue origins of evidence."""
    __tablename__ = "evidence_sources"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_type: Mapped[EvidenceSourceType] = mapped_column(
        String(50),
        nullable=False,
        default=EvidenceSourceType.MANUAL
    )
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class EvidenceFile(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Container for uploaded document files and metadata."""
    __tablename__ = "evidence_files"

    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    file_size: Mapped[int] = mapped_column(nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    checksum: Mapped[str] = mapped_column(String(255), nullable=False)
    sensitivity_level: Mapped[EvidenceSensitivityLevel] = mapped_column(
        String(50),
        nullable=False,
        default=EvidenceSensitivityLevel.NORMAL
    )
    status: Mapped[EvidenceFileStatus] = mapped_column(
        String(50),
        nullable=False,
        default=EvidenceFileStatus.ACTIVE
    )
    uploaded_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )

    uploader: Mapped["User"] = relationship("User")


class EvidenceLink(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Associates an EvidenceFile with a target domain entity (soft-deletable)."""
    __tablename__ = "evidence_links"

    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"),
        nullable=False
    )
    target_type: Mapped[str] = mapped_column(String(128), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    deleted_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    deleted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    delete_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )

    evidence_file: Mapped["EvidenceFile"] = relationship("EvidenceFile")
    creator: Mapped["User"] = relationship("User", foreign_keys=[created_by])
    deleter: Mapped[Optional["User"]] = relationship("User", foreign_keys=[deleted_by])

    __table_args__ = (
        Index("idx_evidence_link_target", "target_type", "target_id"),
    )


class EvidenceAccessLog(Base, UUIDMixin):
    """Append-only audit log tracking accesses to sensitive/restricted evidence files."""
    __tablename__ = "evidence_access_logs"

    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"),
        nullable=False
    )
    accessed_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    access_type: Mapped[EvidenceAccessType] = mapped_column(String(50), nullable=False)
    access_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    accessed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )

    evidence_file: Mapped["EvidenceFile"] = relationship("EvidenceFile")
    accessor: Mapped["User"] = relationship("User")


class EvidenceExtractionStatus(str, enum.Enum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"


class EvidenceReviewDecisionStatus(str, enum.Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class SupplierQuoteEvidence(Base, UUIDMixin, TimestampMixin):
    """Specialized context details for vendor/supplier quotes."""
    __tablename__ = "supplier_quote_evidences"

    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"),
        nullable=False
    )
    supplier_name: Mapped[str] = mapped_column(String(255), nullable=False)
    quote_number: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    quote_date: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    total_amount: Mapped[Optional[float]] = mapped_column(nullable=True)
    currency: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)

    evidence_file: Mapped["EvidenceFile"] = relationship("EvidenceFile")


class CatalogueEvidence(Base, UUIDMixin, TimestampMixin):
    """Specialized details for product catalogues/pamphlets."""
    __tablename__ = "catalogue_evidences"

    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"),
        nullable=False
    )
    manufacturer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    catalogue_name: Mapped[str] = mapped_column(String(255), nullable=False)
    page_number: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    product_code: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)

    evidence_file: Mapped["EvidenceFile"] = relationship("EvidenceFile")


class InternetEvidence(Base, UUIDMixin, TimestampMixin):
    """Captured web links/pages serving as pricing or specification reference."""
    __tablename__ = "internet_evidences"

    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"),
        nullable=False
    )
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now
    )
    site_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    evidence_file: Mapped["EvidenceFile"] = relationship("EvidenceFile")


class ImageEvidence(Base, UUIDMixin, TimestampMixin):
    """Photo and imaging metadata context."""
    __tablename__ = "image_evidences"

    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"),
        nullable=False
    )
    resolution: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    captured_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    camera_metadata: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    evidence_file: Mapped["EvidenceFile"] = relationship("EvidenceFile")


class EmailEvidence(Base, UUIDMixin, TimestampMixin):
    """Email correspondence records context."""
    __tablename__ = "email_evidences"

    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"),
        nullable=False
    )
    sender: Mapped[str] = mapped_column(String(255), nullable=False)
    recipient: Mapped[str] = mapped_column(String(255), nullable=False)
    subject: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    evidence_file: Mapped["EvidenceFile"] = relationship("EvidenceFile")


class EvidenceExtractionResult(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Holds parsed results generated by automated scanning/extraction routines."""
    __tablename__ = "evidence_extraction_results"

    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"),
        nullable=False
    )
    status: Mapped[EvidenceExtractionStatus] = mapped_column(
        String(50),
        nullable=False,
        default=EvidenceExtractionStatus.PENDING
    )
    confidence_score: Mapped[Optional[float]] = mapped_column(nullable=True)
    extracted_payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    evidence_file: Mapped["EvidenceFile"] = relationship("EvidenceFile")


class EvidenceReviewDecision(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Records audit decisions concerning parses and evidence authenticity reviews."""
    __tablename__ = "evidence_review_decisions"

    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"),
        nullable=False
    )
    status: Mapped[EvidenceReviewDecisionStatus] = mapped_column(
        String(50),
        nullable=False,
        default=EvidenceReviewDecisionStatus.PENDING
    )
    reviewer_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    review_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    evidence_file: Mapped["EvidenceFile"] = relationship("EvidenceFile")
    reviewer: Mapped[Optional["User"]] = relationship("User")


class TechnicalSpecificationVersionStatus(str, enum.Enum):
    DRAFT = "draft"
    CANDIDATE = "candidate"
    ACTIVE = "active"
    SUPERSEDED = "superseded"


class KnowledgeVersionStatus(str, enum.Enum):
    DRAFT = "draft"
    CANDIDATE = "candidate"
    ACTIVE = "active"
    SUPERSEDED = "superseded"


class KnowledgeType(str, enum.Enum):
    TECHNICAL_SPEC = "technical_spec"
    QUOTE_BATCH = "quote_batch"
    APPRAISED_PRICE = "appraised_price"
    HISTORICAL_SUPPLIER_PRICE = "historical_supplier_price"


class TechnicalSpecification(Base, UUIDMixin, TimestampMixin):
    """Catalog folder mapping technical specifications to canonical assets or variants."""
    __tablename__ = "technical_specifications"

    canonical_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=True
    )
    asset_variant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("asset_variants.id", ondelete="RESTRICT"),
        nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )

    canonical_asset: Mapped[Optional["CanonicalAsset"]] = relationship("CanonicalAsset")
    asset_variant: Mapped[Optional["AssetVariant"]] = relationship("AssetVariant")
    creator: Mapped["User"] = relationship("User")


class TechnicalSpecificationVersion(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Stores the concrete technical specifications payload attributes and lineage source links."""
    __tablename__ = "technical_specification_versions"

    technical_specification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("technical_specifications.id", ondelete="RESTRICT"),
        nullable=False
    )
    version_number: Mapped[int] = mapped_column(nullable=False)
    attribute_values: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    source_evidence_ids: Mapped[list[uuid.UUID]] = mapped_column(JSON, nullable=False, default=list)
    source_project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=True
    )
    confidence_score: Mapped[Optional[float]] = mapped_column(nullable=True)
    status: Mapped[TechnicalSpecificationVersionStatus] = mapped_column(
        String(50),
        nullable=False,
        default=TechnicalSpecificationVersionStatus.DRAFT
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    technical_specification: Mapped["TechnicalSpecification"] = relationship("TechnicalSpecification")
    source_project: Mapped[Optional["Project"]] = relationship("Project")
    creator: Mapped["User"] = relationship("User", foreign_keys=[created_by])
    approver: Mapped[Optional["User"]] = relationship("User", foreign_keys=[approved_by])

    __table_args__ = (
        UniqueConstraint("technical_specification_id", "version_number", name="uq_tech_spec_version_num"),
    )


class KnowledgeVersion(Base, UUIDMixin, TimestampMixin):
    """Generic indexing registry mapping active version indicators across catalog entities."""
    __tablename__ = "knowledge_versions"

    knowledge_type: Mapped[KnowledgeType] = mapped_column(String(50), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    concrete_version_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    version_number: Mapped[int] = mapped_column(nullable=False)
    canonical_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=True
    )
    asset_variant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("asset_variants.id", ondelete="RESTRICT"),
        nullable=True
    )
    source_project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=True
    )
    source_evidence_ids: Mapped[list[uuid.UUID]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[KnowledgeVersionStatus] = mapped_column(
        String(50),
        nullable=False,
        default=KnowledgeVersionStatus.DRAFT
    )
    confidence_score: Mapped[Optional[float]] = mapped_column(nullable=True)

    canonical_asset: Mapped[Optional["CanonicalAsset"]] = relationship("CanonicalAsset")
    asset_variant: Mapped[Optional["AssetVariant"]] = relationship("AssetVariant")
    source_project: Mapped[Optional["Project"]] = relationship("Project")

    __table_args__ = (
        Index("idx_knowledge_version_active", "canonical_asset_id", "asset_variant_id", "knowledge_type", "status"),
    )


class KnowledgeLineage(Base, UUIDMixin):
    """Append-only audit trail logging transitions, imports, and approval context events."""
    __tablename__ = "knowledge_lineage"

    knowledge_type: Mapped[KnowledgeType] = mapped_column(String(50), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    concrete_version_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    source_project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=True
    )
    source_evidence_ids: Mapped[list[uuid.UUID]] = mapped_column(JSON, nullable=False, default=list)
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    source_project: Mapped[Optional["Project"]] = relationship("Project")
    actor: Mapped[Optional["User"]] = relationship("User")


class QuoteBatchStatus(str, enum.Enum):
    DRAFT = "draft"
    CANDIDATE = "candidate"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    REJECTED = "rejected"


class QuoteLineStatus(str, enum.Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    REJECTED = "rejected"


class QuoteBatch(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Aggregation folder for vendor/market pricing quotes relating to canonical assets or variants."""
    __tablename__ = "quote_batches"

    organization_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="RESTRICT"),
        nullable=True,
    )

    canonical_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=True
    )
    asset_variant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("asset_variants.id", ondelete="RESTRICT"),
        nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    status: Mapped[QuoteBatchStatus] = mapped_column(
        String(50),
        nullable=False,
        default=QuoteBatchStatus.DRAFT
    )
    revision_number: Mapped[int] = mapped_column(nullable=False, default=1)
    previous_quote_batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("quote_batches.id", ondelete="RESTRICT"),
        nullable=True
    )
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    override_blocking_conflict_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    organization: Mapped[Optional["OrganizationProfile"]] = relationship("OrganizationProfile")
    canonical_asset: Mapped[Optional["CanonicalAsset"]] = relationship("CanonicalAsset")
    asset_variant: Mapped[Optional["AssetVariant"]] = relationship("AssetVariant")
    creator: Mapped["User"] = relationship("User", foreign_keys=[created_by])
    approver: Mapped[Optional["User"]] = relationship("User", foreign_keys=[approved_by])
    previous_quote_batch: Mapped[Optional["QuoteBatch"]] = relationship("QuoteBatch", remote_side="QuoteBatch.id")
    quote_lines: Mapped[list["QuoteLine"]] = relationship("QuoteLine", back_populates="quote_batch")

    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_quote_batches_tenant_id"),
    )


class QuoteLine(Base, UUIDMixin, TimestampMixin):
    """Raw pricing detail entries extracted from evidence files or catalog sources."""
    __tablename__ = "quote_lines"

    organization_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="RESTRICT"),
        nullable=True,
    )

    quote_batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("quote_batches.id", ondelete="RESTRICT"),
        nullable=False
    )
    evidence_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"),
        nullable=True
    )
    supplier_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("suppliers.id", ondelete="RESTRICT"),
        nullable=True,
    )
    supplier_name: Mapped[str] = mapped_column(String(255), nullable=False)
    quoted_unit_price: Mapped[float] = mapped_column(nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False)
    quantity: Mapped[Optional[float]] = mapped_column(nullable=True)
    unit_of_measure: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    quote_label: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    quote_date: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    status: Mapped[QuoteLineStatus] = mapped_column(
        String(50),
        nullable=False,
        default=QuoteLineStatus.DRAFT
    )

    organization: Mapped[Optional["OrganizationProfile"]] = relationship("OrganizationProfile")
    quote_batch: Mapped["QuoteBatch"] = relationship("QuoteBatch", back_populates="quote_lines")
    evidence_file: Mapped[Optional["EvidenceFile"]] = relationship("EvidenceFile")
    supplier: Mapped[Optional["Supplier"]] = relationship("Supplier")

    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_quote_lines_tenant_id"),
    )


class AppraisedPriceDecisionStatus(str, enum.Enum):
    DRAFT = "draft"
    CANDIDATE = "candidate"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    REJECTED = "rejected"


class AppraisedPriceDecision(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Professional catalog price decision standard and appraiser rationale."""
    __tablename__ = "appraised_price_decisions"

    canonical_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("canonical_assets.id", ondelete="RESTRICT"),
        nullable=True
    )
    asset_variant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("asset_variants.id", ondelete="RESTRICT"),
        nullable=True
    )
    quote_batch_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("quote_batches.id", ondelete="RESTRICT"),
        nullable=True
    )
    final_unit_price: Mapped[float] = mapped_column(nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[AppraisedPriceDecisionStatus] = mapped_column(
        String(50),
        nullable=False,
        default=AppraisedPriceDecisionStatus.DRAFT
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    canonical_asset: Mapped[Optional["CanonicalAsset"]] = relationship("CanonicalAsset")
    asset_variant: Mapped[Optional["AssetVariant"]] = relationship("AssetVariant")
    quote_batch: Mapped[Optional["QuoteBatch"]] = relationship("QuoteBatch")
    creator: Mapped["User"] = relationship("User", foreign_keys=[created_by])
    approver: Mapped[Optional["User"]] = relationship("User", foreign_keys=[approved_by])


class KnowledgeQueueItemStatus(str, enum.Enum):
    PENDING = "pending"
    CLAIMED = "claimed"
    COMPLETED = "completed"
    REJECTED = "rejected"


class KnowledgeConflictStatus(str, enum.Enum):
    OPEN = "open"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class KnowledgeConflictSeverity(str, enum.Enum):
    WARNING = "warning"
    BLOCKING = "blocking"


class KnowledgeQueueItem(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Holds candidate suggestions and extraction queue records before approval workflows."""
    __tablename__ = "knowledge_queue_items"

    target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    status: Mapped[KnowledgeQueueItemStatus] = mapped_column(
        String(50),
        nullable=False,
        default=KnowledgeQueueItemStatus.PENDING
    )
    confidence_score: Mapped[Optional[float]] = mapped_column(nullable=True)
    auto_rejected: Mapped[bool] = mapped_column(nullable=False, default=False)
    auto_reject_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    reviewer_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    claimed_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    claimed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    is_manual: Mapped[bool] = mapped_column(nullable=False, default=False)
    is_pinned: Mapped[bool] = mapped_column(nullable=False, default=False)

    reviewer: Mapped[Optional["User"]] = relationship("User", foreign_keys=[reviewer_id])
    claimant: Mapped[Optional["User"]] = relationship("User", foreign_keys=[claimed_by])


class KnowledgeConfidence(Base, UUIDMixin):
    """Logs calculated metrics and metadata sources backing standard confidence scores."""
    __tablename__ = "knowledge_confidence"

    target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    confidence_score: Mapped[float] = mapped_column(nullable=False)
    confidence_source: Mapped[str] = mapped_column(String(100), nullable=False)
    source_metadata: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )


class KnowledgeConflict(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Tracks catalog price deviations, attribute misfits, and audit resolution logs."""
    __tablename__ = "knowledge_conflicts"

    target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    conflict_type: Mapped[str] = mapped_column(String(100), nullable=False)
    severity: Mapped[KnowledgeConflictSeverity] = mapped_column(
        String(50),
        nullable=False,
        default=KnowledgeConflictSeverity.WARNING
    )
    status: Mapped[KnowledgeConflictStatus] = mapped_column(
        String(50),
        nullable=False,
        default=KnowledgeConflictStatus.OPEN
    )
    calculated_value: Mapped[float] = mapped_column(nullable=False)
    threshold_value: Mapped[float] = mapped_column(nullable=False)
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    resolved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    resolver: Mapped[Optional["User"]] = relationship("User")


class WorkflowDefinitionStatus(str, enum.Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    DEPRECATED = "deprecated"


class WorkflowDefinition(Base, UUIDMixin, TimestampMixin):
    """Configuration definition specifying states and lifecycle rules."""
    __tablename__ = "workflow_definitions"

    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[int] = mapped_column(nullable=False, default=1)
    status: Mapped[WorkflowDefinitionStatus] = mapped_column(
        String(50),
        nullable=False,
        default=WorkflowDefinitionStatus.DRAFT
    )

    transitions: Mapped[List["WorkflowTransition"]] = relationship(
        "WorkflowTransition",
        back_populates="workflow_definition"
    )


class WorkflowInstanceStatus(str, enum.Enum):
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class WorkflowInstance(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Running execution tracker of a workflow lifecycle target."""
    __tablename__ = "workflow_instances"

    workflow_definition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflow_definitions.id", ondelete="RESTRICT"),
        nullable=False
    )
    target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    current_state: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[WorkflowInstanceStatus] = mapped_column(
        String(50),
        nullable=False,
        default=WorkflowInstanceStatus.ACTIVE
    )

    workflow_definition: Mapped["WorkflowDefinition"] = relationship("WorkflowDefinition")
    tasks: Mapped[List["WorkflowTask"]] = relationship("WorkflowTask", back_populates="workflow_instance")


class WorkflowTransition(Base, UUIDMixin):
    """Authorized paths linking lifecycle states together."""
    __tablename__ = "workflow_transitions"

    workflow_definition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflow_definitions.id", ondelete="RESTRICT"),
        nullable=False
    )
    from_state: Mapped[str] = mapped_column(String(100), nullable=False)
    to_state: Mapped[str] = mapped_column(String(100), nullable=False)
    command_name: Mapped[str] = mapped_column(String(100), nullable=False)
    required_permission: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    guard_expression: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    is_active: Mapped[bool] = mapped_column(nullable=False, default=True)

    workflow_definition: Mapped["WorkflowDefinition"] = relationship(
        "WorkflowDefinition",
        back_populates="transitions"
    )


class WorkflowTaskStatus(str, enum.Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class WorkflowTaskPriority(str, enum.Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class WorkflowTask(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Curation task checklist record associated with workflow instances."""
    __tablename__ = "workflow_tasks"

    workflow_instance_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflow_instances.id", ondelete="RESTRICT"),
        nullable=False
    )
    task_type: Mapped[str] = mapped_column(String(100), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[WorkflowTaskStatus] = mapped_column(
        String(50),
        nullable=False,
        default=WorkflowTaskStatus.OPEN
    )
    priority: Mapped[WorkflowTaskPriority] = mapped_column(
        String(50),
        nullable=False,
        default=WorkflowTaskPriority.NORMAL
    )
    assigned_to: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    due_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    workflow_instance: Mapped["WorkflowInstance"] = relationship(
        "WorkflowInstance",
        back_populates="tasks"
    )
    assignee: Mapped[Optional["User"]] = relationship("User")


class ReviewDecisionChoice(str, enum.Enum):
    APPROVE = "approve"
    REJECT = "reject"
    DEFER = "defer"
    REQUEST_CHANGES = "request_changes"
    OVERRIDE = "override"


class ReviewDecision(Base, UUIDMixin):
    """Append-only audit record detailing human curator review gates."""
    __tablename__ = "review_decisions"

    target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    decision: Mapped[ReviewDecisionChoice] = mapped_column(
        String(50),
        nullable=False
    )
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    decided_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )
    evidence_ids: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    previous_state: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    new_state: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    decider: Mapped["User"] = relationship("User")


class ApprovalGateStatus(str, enum.Enum):
    PASS = "pass"
    FAIL = "fail"
    WARNING = "warning"
    NOT_APPLICABLE = "not_applicable"


class ApprovalGate(Base, UUIDMixin):
    """Consolidated gates evaluating checklist status constraints."""
    __tablename__ = "approval_gates"

    gate_code: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    gate_status: Mapped[ApprovalGateStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ApprovalGateStatus.NOT_APPLICABLE
    )
    blocking_issue_count: Mapped[int] = mapped_column(nullable=False, default=0)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )


class ValidationRuleCategory(str, enum.Enum):
    IDENTITY = "identity"
    TAXONOMY = "taxonomy"
    TECHNICAL_SPEC = "technical_spec"
    EVIDENCE = "evidence"
    QUOTE = "quote"


class ValidationRule(Base, UUIDMixin):
    """Declarative check validation constraints definition library."""
    __tablename__ = "validation_rules"

    rule_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    category: Mapped[ValidationRuleCategory] = mapped_column(
        String(50),
        nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_blocking: Mapped[bool] = mapped_column(nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(nullable=False, default=True)


class ValidationIssueSeverity(str, enum.Enum):
    WARNING = "warning"
    BLOCKING = "blocking"


class ValidationIssueStatus(str, enum.Enum):
    OPEN = "open"
    RESOLVED = "resolved"
    IGNORED = "ignored"


class ValidationIssue(Base, UUIDMixin, OptimisticLockingMixin):
    """Anomalies flagged by rule checker running against assets or data batches."""
    __tablename__ = "validation_issues"

    validation_rule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("validation_rules.id", ondelete="RESTRICT"),
        nullable=False
    )
    target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    severity: Mapped[ValidationIssueSeverity] = mapped_column(
        String(50),
        nullable=False,
        default=ValidationIssueSeverity.WARNING
    )
    status: Mapped[ValidationIssueStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ValidationIssueStatus.OPEN
    )
    issue_message: Mapped[str] = mapped_column(Text, nullable=False)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )
    resolved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    resolved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    validation_rule: Mapped["ValidationRule"] = relationship("ValidationRule")
    resolver: Mapped[Optional["User"]] = relationship("User")


class UserActionLog(Base, UUIDMixin):
    """Append-only timeline events detailing human curation workspace history."""
    __tablename__ = "user_action_logs"

    session_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    action_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    action_payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )

    user: Mapped["User"] = relationship("User")


class WorkbenchSessionStatus(str, enum.Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    CLOSED = "closed"


class WorkbenchSession(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Active curation session linking curators to specific projects."""
    __tablename__ = "workbench_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False
    )
    status: Mapped[WorkbenchSessionStatus] = mapped_column(
        String(50),
        nullable=False,
        default=WorkbenchSessionStatus.ACTIVE
    )
    current_selection: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )
    last_active_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )

    user: Mapped["User"] = relationship("User")
    project: Mapped["Project"] = relationship("Project")

    __table_args__ = (
        UniqueConstraint("project_id", "user_id", "id", name="uq_ar_session_scope"),
        Index(
            "uq_active_session_per_user_project",
            "user_id",
            "project_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'")
        ),
    )


class WorkbenchLayout(Base, UUIDMixin, TimestampMixin):
    """User-specific customization details for panel configurations."""
    __tablename__ = "workbench_layouts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    layout_name: Mapped[str] = mapped_column(String(255), nullable=False)
    layout_payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    is_default: Mapped[bool] = mapped_column(nullable=False, default=False)

    user: Mapped["User"] = relationship("User")


class AssetGridView(Base, UUIDMixin, TimestampMixin):
    """User grid workspace view profiles specifying columns and filters."""
    __tablename__ = "asset_grid_views"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=True
    )
    view_name: Mapped[str] = mapped_column(String(255), nullable=False)
    columns: Mapped[dict] = mapped_column(JSON, nullable=False)
    filters: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    sort: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    is_default: Mapped[bool] = mapped_column(nullable=False, default=False)

    user: Mapped["User"] = relationship("User")
    project: Mapped[Optional["Project"]] = relationship("Project")


class WorkbenchSelection(Base, UUIDMixin):
    """Ephemeral selection state cached for multi-select workflows."""
    __tablename__ = "workbench_selections"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workbench_sessions.id", ondelete="CASCADE"),
        nullable=False
    )
    selected_target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    selected_target_ids: Mapped[dict] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )

    session: Mapped["WorkbenchSession"] = relationship("WorkbenchSession")


class InlineEditDraftStatus(str, enum.Enum):
    DRAFT = "draft"
    VALIDATED = "validated"
    COMMITTED = "committed"
    DISCARDED = "discarded"
    CONFLICTED = "conflicted"


class InlineEditDraft(Base, UUIDMixin):
    """Pending attributes modified in-place before final database execution."""
    __tablename__ = "inline_edit_drafts"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workbench_sessions.id", ondelete="CASCADE"),
        nullable=False
    )
    target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    field_key: Mapped[str] = mapped_column(String(255), nullable=False)
    draft_value: Mapped[dict] = mapped_column(JSON, nullable=False)
    base_value: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    base_row_version: Mapped[Optional[int]] = mapped_column(nullable=True)
    status: Mapped[InlineEditDraftStatus] = mapped_column(
        String(50),
        nullable=False,
        default=InlineEditDraftStatus.DRAFT
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )

    session: Mapped["WorkbenchSession"] = relationship("WorkbenchSession")


class AutosaveCheckpoint(Base, UUIDMixin):
    """Periodic backup snapshots containing workbench draft payloads."""
    __tablename__ = "autosave_checkpoints"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workbench_sessions.id", ondelete="CASCADE"),
        nullable=False
    )
    checkpoint_payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )
    expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    session: Mapped["WorkbenchSession"] = relationship("WorkbenchSession")


class UndoRedoActionType(str, enum.Enum):
    EDIT = "edit"
    APPLY_SUGGESTION = "apply_suggestion"
    DISCARD = "discard"


class UndoRedoStackEntry(Base, UUIDMixin):
    """Session stack tracing editor events for local undo/redo actions."""
    __tablename__ = "undo_redo_stack_entries"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workbench_sessions.id", ondelete="CASCADE"),
        nullable=False
    )
    sequence_no: Mapped[int] = mapped_column(nullable=False)
    target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    field_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    before_value: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    after_value: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    action_type: Mapped[UndoRedoActionType] = mapped_column(
        String(50),
        nullable=False
    )
    is_undone: Mapped[bool] = mapped_column(nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )

    session: Mapped["WorkbenchSession"] = relationship("WorkbenchSession")


class WorkbenchPanelType(str, enum.Enum):
    KNOWLEDGE_PANEL = "knowledge_panel"
    PRICE_EVIDENCE_PANEL = "price_evidence_panel"
    LINEAGE_VIEWER = "lineage_viewer"


class PanelState(Base, UUIDMixin):
    """Client panel layout attributes cached inside specific workspaces."""
    __tablename__ = "panel_states"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workbench_sessions.id", ondelete="CASCADE"),
        nullable=False
    )
    panel_type: Mapped[WorkbenchPanelType] = mapped_column(
        String(50),
        nullable=False
    )
    is_expanded: Mapped[bool] = mapped_column(nullable=False, default=False)
    width: Mapped[Optional[int]] = mapped_column(nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )

    session: Mapped["WorkbenchSession"] = relationship("WorkbenchSession")


class ReviewQueueView(Base, UUIDMixin, TimestampMixin):
    """User review candidate queue sorting filter structures."""
    __tablename__ = "review_queue_views"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    filter_payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    sort_payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    user: Mapped["User"] = relationship("User")


class WorkbenchNotificationType(str, enum.Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    SUCCESS = "success"


class WorkbenchNotification(Base, UUIDMixin):
    """Curator notifications detailing job issues or layout updates."""
    __tablename__ = "workbench_notifications"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    session_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("workbench_sessions.id", ondelete="CASCADE"),
        nullable=True
    )
    notification_type: Mapped[WorkbenchNotificationType] = mapped_column(
        String(50),
        nullable=False,
        default=WorkbenchNotificationType.INFO
    )
    message: Mapped[str] = mapped_column(Text, nullable=False)
    is_read: Mapped[bool] = mapped_column(nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )

    user: Mapped["User"] = relationship("User")
    session: Mapped[Optional["WorkbenchSession"]] = relationship("WorkbenchSession")


class ChangeRequestStatus(str, enum.Enum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
    CANCELLED = "cancelled"


class ChangeRequestType(str, enum.Enum):
    CORRECTION = "correction"
    REOPEN = "reopen"
    REVERSE_REVIEW_DECISION = "reverse_review_decision"
    OVERRIDE_GATE = "override_gate"
    UPDATE_LOCKED_DATA = "update_locked_data"


class ChangeRequestPriority(str, enum.Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class ChangeRequest(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    """Formal request logs documenting updates requested against approved assets."""
    __tablename__ = "change_requests"

    request_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    target_type: Mapped[str] = mapped_column(String(100), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    change_type: Mapped[ChangeRequestType] = mapped_column(
        String(50),
        nullable=False
    )
    requested_payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[ChangeRequestStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ChangeRequestStatus.DRAFT
    )
    priority: Mapped[ChangeRequestPriority] = mapped_column(
        String(50),
        nullable=False,
        default=ChangeRequestPriority.NORMAL
    )
    requested_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    reviewed_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    review_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    executed_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    executed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    requester: Mapped["User"] = relationship("User", foreign_keys=[requested_by])
    reviewer: Mapped[Optional["User"]] = relationship("User", foreign_keys=[reviewed_by])
    executor: Mapped[Optional["User"]] = relationship("User", foreign_keys=[executed_by])


class ReviewDecisionReversal(Base, UUIDMixin):
    """Correlation log linking a decision reversal back to the original review."""
    __tablename__ = "review_decision_reversals"

    change_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("change_requests.id", ondelete="RESTRICT"),
        nullable=False
    )
    original_review_decision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("review_decisions.id", ondelete="RESTRICT"),
        nullable=False
    )
    reversal_review_decision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("review_decisions.id", ondelete="RESTRICT"),
        nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )

    change_request: Mapped["ChangeRequest"] = relationship("ChangeRequest")
    original_decision: Mapped["ReviewDecision"] = relationship("ReviewDecision", foreign_keys=[original_review_decision_id])
    reversal_decision: Mapped["ReviewDecision"] = relationship("ReviewDecision", foreign_keys=[reversal_review_decision_id])
    creator: Mapped["User"] = relationship("User")


# ==========================================
# SPRINT 5 - DOCUMENT ENGINE ENUMS
# ==========================================

class DocumentTemplateStatus(str, enum.Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    ARCHIVED = "archived"


class TemplateVersionStatus(str, enum.Enum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    REJECTED = "rejected"


class PlaceholderDataType(str, enum.Enum):
    SCALAR = "scalar"
    DATE = "date"
    NUMBER = "number"
    CURRENCY = "currency"
    BOOLEAN = "boolean"
    LIST = "list"
    TABLE = "table"
    IMAGE = "image"
    RICH_TEXT = "rich_text"
    COMPUTED = "computed"


class PlaceholderSourceContext(str, enum.Enum):
    PROJECT = "project"
    ASSET = "asset"
    CUSTOM = "custom"


class ComputedExpressionType(str, enum.Enum):
    VALORA_EXPR = "valora_expr"


class ComputedExpressionStatus(str, enum.Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    DEPRECATED = "deprecated"


class PlaceholderBindingType(str, enum.Enum):
    DIRECT = "direct"
    COMPUTED = "computed"
    REPEATING = "repeating"
    IMAGE = "image"


class RenderJobStatus(str, enum.Enum):
    QUEUED = "queued"
    VALIDATING_TEMPLATE = "validating_template"
    BUILDING_DATA_SNAPSHOT = "building_data_snapshot"
    BINDING_PLACEHOLDERS = "binding_placeholders"
    RENDERING_DOCX = "rendering_docx"
    RENDERING_PDF = "rendering_pdf"
    STORING_OUTPUT = "storing_output"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"


class GeneratedDocumentStatus(str, enum.Enum):
    DRAFT = "draft"
    OFFICIAL = "official"
    SUPERSEDED = "superseded"
    REJECTED = "rejected"
    ARCHIVED = "archived"


class DocumentPackageType(str, enum.Enum):
    CONTRACT = "contract"
    REPORT = "report"
    QC = "qc"
    CLIENT_DELIVERY = "client_delivery"
    ARCHIVE = "archive"


class DocumentPackageStatus(str, enum.Enum):
    DRAFT = "draft"
    READY = "ready"
    EXPORTED = "exported"
    DELIVERED = "delivered"
    ARCHIVED = "archived"


# ==========================================
# SPRINT 5 - DOCUMENT ENGINE MODELS
# ==========================================

class DocumentTemplate(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    __tablename__ = "document_templates"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="RESTRICT"),
        nullable=False
    )
    document_type: Mapped[str] = mapped_column(String(50), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    current_version_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    replacement_template_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("document_templates.id", ondelete="SET NULL"),
        nullable=True
    )
    status: Mapped[DocumentTemplateStatus] = mapped_column(
        String(50),
        nullable=False,
        default=DocumentTemplateStatus.DRAFT
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )

    organization: Mapped["OrganizationProfile"] = relationship("OrganizationProfile")
    creator: Mapped["User"] = relationship("User", foreign_keys=[created_by])
    replacement_template: Mapped[Optional["DocumentTemplate"]] = relationship(
        "DocumentTemplate",
        remote_side="DocumentTemplate.id",
        foreign_keys=[replacement_template_id]
    )

    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_document_templates_org_code"),
    )


class TemplateVersion(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    __tablename__ = "template_versions"

    document_template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_templates.id", ondelete="RESTRICT"),
        nullable=False
    )
    version_number: Mapped[int] = mapped_column(nullable=False)
    source_file_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"),
        nullable=True
    )
    template_format: Mapped[str] = mapped_column(String(50), nullable=False)
    placeholder_manifest: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    status: Mapped[TemplateVersionStatus] = mapped_column(
        String(50),
        nullable=False,
        default=TemplateVersionStatus.DRAFT
    )
    deprecation_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    replacement_version_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("template_versions.id", ondelete="SET NULL"),
        nullable=True
    )
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    document_template: Mapped["DocumentTemplate"] = relationship("DocumentTemplate", foreign_keys=[document_template_id])
    replacement_version: Mapped[Optional["TemplateVersion"]] = relationship(
        "TemplateVersion",
        remote_side="TemplateVersion.id",
        foreign_keys=[replacement_version_id]
    )
    approver: Mapped[Optional["User"]] = relationship("User", foreign_keys=[approved_by])

    __table_args__ = (
        UniqueConstraint("document_template_id", "version_number", name="uq_template_version_no"),
    )


class ComputedPlaceholderExpression(Base, UUIDMixin):
    __tablename__ = "computed_placeholder_expressions"

    template_version_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey(
            "template_versions.id",
            name="fk_computed_placeholder_expressions_template_version",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )

    placeholder_key: Mapped[str] = mapped_column(String(255), nullable=False)
    expression_type: Mapped[ComputedExpressionType] = mapped_column(
        String(50),
        nullable=False,
        default=ComputedExpressionType.VALORA_EXPR
    )
    inputs: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    expression: Mapped[str] = mapped_column(Text, nullable=False)
    output_data_type: Mapped[PlaceholderDataType] = mapped_column(
        String(50),
        nullable=False
    )
    status: Mapped[ComputedExpressionStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ComputedExpressionStatus.DRAFT
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )

    creator: Mapped["User"] = relationship("User")

    __table_args__ = (
        Index("ix_computed_placeholder_expressions_template_version_id", "template_version_id"),
    )


class TemplatePlaceholder(Base, UUIDMixin):
    __tablename__ = "template_placeholders"

    template_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("template_versions.id", ondelete="RESTRICT"),
        nullable=False
    )
    placeholder_key: Mapped[str] = mapped_column(String(255), nullable=False)
    label_vi: Mapped[str] = mapped_column(String(255), nullable=False)
    data_type: Mapped[PlaceholderDataType] = mapped_column(
        String(50),
        nullable=False
    )
    source_context: Mapped[PlaceholderSourceContext] = mapped_column(
        String(50),
        nullable=False
    )
    source_path: Mapped[str] = mapped_column(String(255), nullable=False)
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    default_value: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    format_rule: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    validation_rule: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    computed_expression_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("computed_placeholder_expressions.id", ondelete="SET NULL"),
        nullable=True
    )
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="active")

    template_version: Mapped["TemplateVersion"] = relationship("TemplateVersion")
    computed_expression: Mapped[Optional["ComputedPlaceholderExpression"]] = relationship("ComputedPlaceholderExpression")


class PlaceholderBinding(Base, UUIDMixin):
    __tablename__ = "placeholder_bindings"

    template_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("template_versions.id", ondelete="RESTRICT"),
        nullable=False
    )
    template_placeholder_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("template_placeholders.id", ondelete="RESTRICT"),
        nullable=False
    )
    binding_path: Mapped[str] = mapped_column(String(255), nullable=False)
    binding_type: Mapped[PlaceholderBindingType] = mapped_column(
        String(50),
        nullable=False
    )
    fallback_value: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    template_version: Mapped["TemplateVersion"] = relationship("TemplateVersion")
    template_placeholder: Mapped["TemplatePlaceholder"] = relationship("TemplatePlaceholder")


class RenderJob(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    __tablename__ = "render_jobs"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False
    )
    template_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("template_versions.id", ondelete="RESTRICT"),
        nullable=False
    )
    render_mode: Mapped[str] = mapped_column(String(50), nullable=False, default="draft")
    output_formats: Mapped[dict] = mapped_column(JSON, nullable=False, default=list)
    data_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    data_snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[RenderJobStatus] = mapped_column(
        String(50),
        nullable=False,
        default=RenderJobStatus.QUEUED
    )
    error_code: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    failed_step: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    retry_count: Mapped[int] = mapped_column(nullable=False, default=0)
    timeout_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    project: Mapped["Project"] = relationship("Project")
    template_version: Mapped["TemplateVersion"] = relationship("TemplateVersion")
    creator: Mapped["User"] = relationship("User")


class GeneratedDocument(Base, UUIDMixin):
    __tablename__ = "generated_documents"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False
    )
    render_job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("render_jobs.id", ondelete="RESTRICT"),
        nullable=False
    )
    document_type: Mapped[str] = mapped_column(String(50), nullable=False)
    output_format: Mapped[str] = mapped_column(String(10), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), nullable=False
    )
    template_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("template_versions.id", ondelete="RESTRICT"),
        nullable=False
    )
    data_snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[GeneratedDocumentStatus] = mapped_column(
        String(50),
        nullable=False,
        default=GeneratedDocumentStatus.DRAFT
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )
    archived_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True
    )
    archived_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    project: Mapped["Project"] = relationship("Project")
    render_job: Mapped["RenderJob"] = relationship("RenderJob")
    template_version: Mapped["TemplateVersion"] = relationship("TemplateVersion")
    archiver: Mapped[Optional["User"]] = relationship("User", foreign_keys=[archived_by])


class DocumentPackage(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    __tablename__ = "document_packages"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False
    )
    package_type: Mapped[DocumentPackageType] = mapped_column(
        String(50),
        nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[DocumentPackageStatus] = mapped_column(
        String(50),
        nullable=False,
        default=DocumentPackageStatus.DRAFT
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )

    project: Mapped["Project"] = relationship("Project")
    creator: Mapped["User"] = relationship("User")


class DocumentPackageItem(Base, UUIDMixin):
    __tablename__ = "document_package_items"

    document_package_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_packages.id", ondelete="RESTRICT"),
        nullable=False
    )
    generated_document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("generated_documents.id", ondelete="RESTRICT"),
        nullable=False
    )
    sort_order: Mapped[int] = mapped_column(nullable=False)

    document_package: Mapped["DocumentPackage"] = relationship("DocumentPackage")
    generated_document: Mapped["GeneratedDocument"] = relationship("GeneratedDocument")


# ==========================================
# SPRINT 5 - DOCUMENT INTELLIGENCE ENUMS
# ==========================================

class ParsedDocumentStatus(str, enum.Enum):
    CANDIDATE = "candidate"
    PARSED = "parsed"
    FAILED = "failed"
    REVIEWED = "reviewed"


class ExtractedFieldStatus(str, enum.Enum):
    CANDIDATE = "candidate"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    CORRECTED = "corrected"


class DocumentDiffType(str, enum.Enum):
    GENERATED_VS_EDITED = "generated_vs_edited"
    DOCUMENT_VS_VALORA = "document_vs_valora"


class DocumentDiffStatus(str, enum.Enum):
    CANDIDATE = "candidate"
    REVIEW_READY = "review_ready"
    REVIEWED = "reviewed"
    RESOLVED = "resolved"


class DocumentCorrectionDecision(str, enum.Enum):
    ACCEPT = "accept"
    REJECT = "reject"
    REQUEST_CHANGE = "request_change"


class DocumentCorrectionStatus(str, enum.Enum):
    DRAFT = "draft"
    REVIEWED = "reviewed"
    COMMITTED = "committed"


# ==========================================
# SPRINT 5 - DOCUMENT INTELLIGENCE MODELS
# ==========================================

class ParsedDocument(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    __tablename__ = "parsed_documents"

    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"),
        nullable=False
    )
    document_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    page_count: Mapped[Optional[int]] = mapped_column(nullable=True)
    text_content_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    parse_status: Mapped[ParsedDocumentStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ParsedDocumentStatus.CANDIDATE
    )
    confidence_score: Mapped[Optional[float]] = mapped_column(Numeric(5, 4), nullable=True)

    evidence_file: Mapped["EvidenceFile"] = relationship("EvidenceFile")


class ExtractedField(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    __tablename__ = "extracted_fields"

    parsed_document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parsed_documents.id", ondelete="RESTRICT"),
        nullable=False
    )
    field_key: Mapped[str] = mapped_column(String(255), nullable=False)
    field_label: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    extracted_value: Mapped[dict] = mapped_column(JSON, nullable=False)
    normalized_value: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    confidence_score: Mapped[Optional[float]] = mapped_column(Numeric(5, 4), nullable=True)
    source_page_number: Mapped[Optional[int]] = mapped_column(nullable=True)
    status: Mapped[ExtractedFieldStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ExtractedFieldStatus.CANDIDATE
    )

    parsed_document: Mapped["ParsedDocument"] = relationship("ParsedDocument")


class DocumentDiff(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    __tablename__ = "document_diffs"

    source_document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("generated_documents.id", ondelete="RESTRICT"),
        nullable=False
    )
    target_document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parsed_documents.id", ondelete="RESTRICT"),
        nullable=False
    )
    diff_type: Mapped[DocumentDiffType] = mapped_column(
        String(50),
        nullable=False
    )
    status: Mapped[DocumentDiffStatus] = mapped_column(
        String(50),
        nullable=False,
        default=DocumentDiffStatus.CANDIDATE
    )
    diff_payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    source_document: Mapped["GeneratedDocument"] = relationship("GeneratedDocument")
    target_document: Mapped["ParsedDocument"] = relationship("ParsedDocument")


class DocumentCorrection(Base, UUIDMixin, TimestampMixin, OptimisticLockingMixin):
    __tablename__ = "document_corrections"

    parsed_document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parsed_documents.id", ondelete="RESTRICT"),
        nullable=False
    )
    target_type: Mapped[str] = mapped_column(String(50), nullable=False) # e.g. extracted_field
    target_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    affects_approved_data: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    correction_payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    decision: Mapped[DocumentCorrectionDecision] = mapped_column(
        String(50),
        nullable=False,
        default=DocumentCorrectionDecision.REQUEST_CHANGE
    )
    decided_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now()
    )
    status: Mapped[DocumentCorrectionStatus] = mapped_column(
        String(50),
        nullable=False,
        default=DocumentCorrectionStatus.DRAFT
    )

    parsed_document: Mapped["ParsedDocument"] = relationship("ParsedDocument")
    decider: Mapped["User"] = relationship("User")


class ImportBatchStatus(str, enum.Enum):
    CREATED = "created"
    PARSING = "parsing"
    PARSED = "parsed"
    VALIDATION_FAILED = "validation_failed"
    READY_FOR_REVIEW = "ready_for_review"
    APPLIED = "applied"
    FAILED = "failed"


class ImportRowValidationStatus(str, enum.Enum):
    PENDING = "pending"
    VALID = "valid"
    INVALID = "invalid"
    WARNING = "warning"


class ProjectAssetImportBatch(Base, UUIDMixin, TimestampMixin):
    """Represents an upload batch of asset list from an Excel sheet."""
    __tablename__ = "project_asset_import_batches"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="CASCADE"),
        nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False
    )
    source_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    source_sheet_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    status: Mapped[ImportBatchStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ImportBatchStatus.CREATED
    )
    total_rows: Mapped[int] = mapped_column(nullable=False, default=0)
    valid_rows: Mapped[int] = mapped_column(nullable=False, default=0)
    invalid_rows: Mapped[int] = mapped_column(nullable=False, default=0)
    warning_rows: Mapped[int] = mapped_column(nullable=False, default=0)
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False
    )
    # S13-PR-002: current successful source generation (same-batch enforced via composite FK).
    current_source_artifact_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)

    project: Mapped["Project"] = relationship("Project", foreign_keys=[project_id])
    creator: Mapped["User"] = relationship("User")

    __table_args__ = (
        Index("idx_import_batch_org", "organization_id"),
        Index("idx_import_batch_project", "project_id"),
        UniqueConstraint(
            "organization_id",
            "project_id",
            "id",
            name="uq_import_batch_tenant_id",
        ),
        # Same-batch pointer: batch.id must equal artifact.import_batch_id
        ForeignKeyConstraint(
            ["id", "current_source_artifact_id"],
            ["import_source_artifacts.import_batch_id", "import_source_artifacts.id"],
            name="fk_batch_current_artifact_same_batch",
            ondelete="RESTRICT",
            use_alter=True,
        ),
    )


class ProjectAssetImportStagingRow(Base, UUIDMixin, TimestampMixin):
    """Represents a single staged row from an imported Excel sheet before applying it."""
    __tablename__ = "project_asset_import_staging_rows"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="CASCADE"),
        nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False
    )
    import_batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_asset_import_batches.id", ondelete="CASCADE"),
        nullable=False
    )
    source_row_number: Mapped[int] = mapped_column(nullable=False)
    raw_values: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    mapped_values: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    normalized_preview: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    validation_status: Mapped[ImportRowValidationStatus] = mapped_column(
        String(50),
        nullable=False,
        default=ImportRowValidationStatus.PENDING
    )
    validation_errors: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    validation_warnings: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    proposed_asset_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    proposed_description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    proposed_quantity: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    proposed_unit: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    proposed_raw_price: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    proposed_currency: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    proposed_appraised_unit_price: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    proposed_review_status: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    proposed_validation_status: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    import_batch: Mapped["ProjectAssetImportBatch"] = relationship("ProjectAssetImportBatch")

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "project_id",
            "import_batch_id",
            "id",
            name="uq_staging_row_tenant_batch_id",
        ),
        Index("idx_staging_row_org", "organization_id"),
        Index("idx_staging_row_project", "project_id"),
        Index("idx_staging_row_batch", "import_batch_id"),
        Index("idx_staging_row_validation", "validation_status"),
    )


class NccSelectionRevision(Base, UUIDMixin):
    """Immutable revision of a confirmed NCC selection for a project asset line."""

    __tablename__ = "ncc_selection_revisions"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    project_asset_line_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    selection_revision: Mapped[int] = mapped_column(nullable=False)
    quote_batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    quote_line_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    supplier_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    evidence_file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_files.id", ondelete="RESTRICT"), nullable=False
    )
    supplier_name_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    quoted_unit_price_snapshot: Mapped[float] = mapped_column(Numeric(15, 2), nullable=False)
    currency_snapshot: Mapped[str] = mapped_column(String(10), nullable=False)
    quantity_snapshot: Mapped[Optional[float]] = mapped_column(Numeric(15, 4), nullable=True)
    unit_of_measure_snapshot: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    quote_date_snapshot: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    quote_batch_revision_number_snapshot: Mapped[int] = mapped_column(nullable=False)
    current_unit_price_snapshot: Mapped[Optional[float]] = mapped_column(Numeric(15, 2), nullable=True)
    current_unit_price_currency_id_snapshot: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("currencies.id", ondelete="RESTRICT"), nullable=True
    )
    difference_amount: Mapped[Optional[float]] = mapped_column(Numeric(15, 2), nullable=True)
    difference_percent: Mapped[Optional[float]] = mapped_column(Numeric(15, 6), nullable=True)
    warning_codes: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=list
    )
    acknowledged_warning_codes: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=list
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_digest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    confirmed_by_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default=func.now()
    )

    project: Mapped["Project"] = relationship("Project", foreign_keys=[project_id])
    asset_line: Mapped["ProjectAssetLine"] = relationship(
        "ProjectAssetLine", foreign_keys=[project_asset_line_id]
    )
    quote_batch: Mapped["QuoteBatch"] = relationship("QuoteBatch", foreign_keys=[quote_batch_id])
    quote_line: Mapped["QuoteLine"] = relationship("QuoteLine", foreign_keys=[quote_line_id])
    supplier: Mapped["Supplier"] = relationship("Supplier", foreign_keys=[supplier_id])
    evidence_file: Mapped["EvidenceFile"] = relationship("EvidenceFile", foreign_keys=[evidence_file_id])
    current_unit_price_currency: Mapped[Optional["Currency"]] = relationship(
        "Currency", foreign_keys=[current_unit_price_currency_id_snapshot]
    )
    confirmer: Mapped["User"] = relationship("User", foreign_keys=[confirmed_by_user_id])

    __table_args__ = (
        UniqueConstraint(
            "organization_id", "project_id", "project_asset_line_id", "selection_revision",
            name="uq_ncc_selection_revision",
        ),
        UniqueConstraint("organization_id", "idempotency_key", name="uq_ncc_rev_idempotency_org"),
        UniqueConstraint("organization_id", "id", name="uq_ncc_selection_revisions_tenant_id"),
        Index("idx_ncc_rev_project_line", "organization_id", "project_id", "project_asset_line_id"),
        ForeignKeyConstraint(
            ["organization_id", "project_id"], ["projects.organization_id", "projects.id"],
            name="fk_ncc_rev_project_tenant", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["project_id", "project_asset_line_id"],
            ["project_asset_lines.project_id", "project_asset_lines.id"],
            name="fk_ncc_rev_asset_line_tenant", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "quote_batch_id"],
            ["quote_batches.organization_id", "quote_batches.id"],
            name="fk_ncc_rev_quote_batch_tenant", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "quote_line_id"],
            ["quote_lines.organization_id", "quote_lines.id"],
            name="fk_ncc_rev_quote_line_tenant", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "supplier_id"], ["suppliers.organization_id", "suppliers.id"],
            name="fk_ncc_rev_supplier_tenant", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["current_unit_price_currency_id_snapshot"], ["currencies.id"],
            name="fk_ncc_rev_current_currency", ondelete="RESTRICT",
        ),
        CheckConstraint("selection_revision > 0", name="chk_ncc_rev_selection_revision"),
        CheckConstraint("length(trim(idempotency_key)) > 0", name="chk_ncc_rev_idempotency_trim"),
        CheckConstraint(
            "length(request_digest_sha256) = 64 "
            "AND request_digest_sha256 = lower(request_digest_sha256) "
            "AND request_digest_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_ncc_rev_request_digest",
        ),
    )


class NccSelectionCurrentHead(Base):
    """One current NCC selection head per project asset line."""

    __tablename__ = "ncc_selection_current_heads"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_profiles.id", ondelete="RESTRICT"), nullable=False, primary_key=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, primary_key=True)
    project_asset_line_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, primary_key=True)
    current_revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    selection_revision: Mapped[int] = mapped_column(nullable=False)

    project: Mapped["Project"] = relationship("Project", foreign_keys=[project_id])
    asset_line: Mapped["ProjectAssetLine"] = relationship(
        "ProjectAssetLine", foreign_keys=[project_asset_line_id]
    )
    current_revision: Mapped["NccSelectionRevision"] = relationship(
        "NccSelectionRevision", foreign_keys=[current_revision_id]
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "project_id"], ["projects.organization_id", "projects.id"],
            name="fk_ncc_head_project_tenant", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["project_id", "project_asset_line_id"],
            ["project_asset_lines.project_id", "project_asset_lines.id"],
            name="fk_ncc_head_asset_line_tenant", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "current_revision_id"],
            ["ncc_selection_revisions.organization_id", "ncc_selection_revisions.id"],
            name="fk_ncc_head_revision_tenant", ondelete="RESTRICT",
        ),
        CheckConstraint("selection_revision > 0", name="chk_ncc_head_selection_revision"),
    )

from app.modules.project_master_data.asset_review_line_models import (  # noqa: E402
    AssetReviewCommandReceipt as AssetReviewCommandReceipt,
    AssetLineValidationGeneration as AssetLineValidationGeneration,
    AssetLineHumanDecision as AssetLineHumanDecision,
    AssetLineDecisionReversal as AssetLineDecisionReversal,
)

from app.modules.project_master_data.asset_workbench_models import (  # noqa: E402
    AssetWorkbenchCommandReceipt as AssetWorkbenchCommandReceipt,
    ProjectAssetWorkbenchConfirmation as ProjectAssetWorkbenchConfirmation,
    ProjectAssetWorkbenchWithdrawal as ProjectAssetWorkbenchWithdrawal,
)
from app.modules.project_master_data.case_policy_models import (  # noqa: E402
    ProjectCaseCutoverAdmission as ProjectCaseCutoverAdmission,
    ProjectCasePolicy as ProjectCasePolicy,
    ProjectCasePolicyJournal as ProjectCasePolicyJournal,
)
from app.modules.project_master_data.price_work_receipt_models import (  # noqa: E402
    PriceWorkCommandReceipt as PriceWorkCommandReceipt,
)
from app.modules.project_master_data.price_evidence_models import (  # noqa: E402
    PriceEvidenceReceipt as PriceEvidenceReceipt,
    ProjectPriceEvidenceSource as ProjectPriceEvidenceSource,
    ProjectPriceEvidenceDecision as ProjectPriceEvidenceDecision,
    ProjectPriceEvidenceConfirmation as ProjectPriceEvidenceConfirmation,
    ProjectPriceEvidenceWithdrawal as ProjectPriceEvidenceWithdrawal,
)





















# Internal Price Work fact metadata is imported with the registered project models.
from app.modules.project_master_data.price_work_models import (  # noqa: E402, F401
    PriceWorkBusinessCommandReceipt,
    PriceWorkConfirmation,
    PriceWorkConfirmationLine,
    PriceWorkConfirmationPair,
    PriceWorkConfirmationWithdrawal,
    PriceWorkSelection,
    PriceWorkSourceInput,
    PriceWorkSourceRetirement,
    PriceWorkSourceRevision,
)

from app.modules.project_master_data.supplier_group_models import GROUP_FACTS as GROUP_FACTS  # noqa: E402
from app.modules.project_master_data.nccq_history_models import HISTORY_FACTS as HISTORY_FACTS  # noqa: E402
from app.modules.project_master_data.nccq_proposal_models import PROPOSAL_FACTS as PROPOSAL_FACTS  # noqa: E402
