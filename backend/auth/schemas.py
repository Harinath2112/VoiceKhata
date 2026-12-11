"""Pydantic v2 schemas for Round 3 mobile OTP authentication & shop selection."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from .security import normalize_indian_mobile

SUPPORTED_R3_LANGUAGES = ("en-IN", "hi-IN", "te-IN", "kn-IN", "ta-IN")


class RegisterRequestOtpIn(BaseModel):
    shop_name: str = Field(..., min_length=2, max_length=120)
    location: str = Field(..., min_length=2, max_length=200)
    phone: str = Field(..., min_length=10, max_length=20)
    preferred_language: Literal["en-IN", "hi-IN", "te-IN", "kn-IN", "ta-IN"] = "en-IN"
    terms_accepted: bool

    @field_validator("shop_name", "location")
    @classmethod
    def clean_text(cls, v: str) -> str:
        cleaned = " ".join(v.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Must be at least 2 characters.")
        return cleaned

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_indian_mobile(v)

    @field_validator("terms_accepted")
    @classmethod
    def must_accept_terms(cls, v: bool) -> bool:
        if not v:
            raise ValueError("You must acknowledge the draft Terms & Privacy notice to register.")
        return v


class RegisterVerifyOtpIn(BaseModel):
    challenge_id: int = Field(..., ge=1)
    phone: str = Field(..., min_length=10, max_length=20)
    otp: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_indian_mobile(v)


class LoginRequestOtpIn(BaseModel):
    phone: str = Field(..., min_length=10, max_length=20)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_indian_mobile(v)


class LoginVerifyOtpIn(BaseModel):
    challenge_id: int = Field(..., ge=0)
    phone: str = Field(..., min_length=10, max_length=20)
    otp: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_indian_mobile(v)


class JoinRequestOtpIn(BaseModel):
    phone: str = Field(..., min_length=10, max_length=20)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_indian_mobile(v)


class JoinVerifyOtpIn(BaseModel):
    challenge_id: int = Field(..., ge=1)
    phone: str = Field(..., min_length=10, max_length=20)
    otp: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_indian_mobile(v)


class SelectShopIn(BaseModel):
    shop_id: int = Field(..., ge=1)


class OtpRequestOut(BaseModel):
    challenge_id: int
    masked_phone: str
    expires_in_seconds: int
    resend_cooldown_seconds: int
    is_simulated: bool
    message: str
    dev_otp: Optional[str] = None


class UserOut(BaseModel):
    id: int
    phone: str
    masked_phone: str
    display_name: str
    preferred_language: str
    is_verified: bool
    phone_verified: bool = False
    has_password: bool = False
    status: str


class ShopSummaryOut(BaseModel):
    id: int
    name: str
    location: str
    default_language: str
    timezone: str
    role: str
    status: str


class AuthSessionOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int
    user: UserOut
    shops: list[ShopSummaryOut]
    active_shop_id: Optional[int] = None
    shop_context_version: int = 1


class EmptyShopSummaryOut(BaseModel):
    shop_id: int
    shop_name: str
    location: str
    role: str
    default_language: str
    total_customers: int
    total_transactions: int
    total_credit_paise: int
    total_credit_display: str
    total_repayments_paise: int
    total_repayments_display: str
    total_outstanding_paise: int
    total_outstanding_display: str
    total_reminders: int


class PasswordRegisterIn(BaseModel):
    shop_name: str = Field(..., min_length=2, max_length=120)
    location: str = Field(..., min_length=2, max_length=200)
    phone: str = Field(..., min_length=10, max_length=20)
    password: str = Field(..., min_length=1, max_length=256)
    confirm_password: str = Field(..., min_length=1, max_length=256)
    preferred_language: Literal["en-IN", "hi-IN", "te-IN", "kn-IN", "ta-IN"] = "en-IN"
    terms_accepted: bool
    registration_code: str = Field(..., min_length=8, max_length=128)

    @field_validator("shop_name", "location")
    @classmethod
    def clean_text(cls, v: str) -> str:
        cleaned = " ".join(v.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Must be at least 2 characters.")
        return cleaned

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_indian_mobile(v)

    @field_validator("terms_accepted")
    @classmethod
    def must_accept_terms(cls, v: bool) -> bool:
        if not v:
            raise ValueError("You must acknowledge the draft Terms & Privacy notice to register.")
        return v


class PasswordLoginIn(BaseModel):
    phone: str = Field(..., min_length=10, max_length=20)
    password: str = Field(..., min_length=1, max_length=256)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_indian_mobile(v)


class PasswordJoinIn(BaseModel):
    phone: str = Field(..., min_length=10, max_length=20)
    password: str = Field(..., min_length=1, max_length=256)
    confirm_password: str = Field(..., min_length=1, max_length=256)
    preferred_language: Literal["en-IN", "hi-IN", "te-IN", "kn-IN", "ta-IN"] = "en-IN"
    invitation_id: int = Field(..., ge=1)
    invitation_secret: str = Field(..., min_length=8, max_length=128)
    terms_accepted: bool

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_indian_mobile(v)

    @field_validator("terms_accepted")
    @classmethod
    def must_accept_terms(cls, v: bool) -> bool:
        if not v:
            raise ValueError("You must acknowledge the draft Terms & Privacy notice to register.")
        return v


class PasswordChangeIn(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=256)
    new_password: str = Field(..., min_length=1, max_length=256)
    confirm_password: str = Field(..., min_length=1, max_length=256)


class PasswordEnrollIn(BaseModel):
    new_password: str = Field(..., min_length=1, max_length=256)
    confirm_password: str = Field(..., min_length=1, max_length=256)
    otp_challenge_id: Optional[int] = Field(default=None, ge=1)
    otp: Optional[str] = Field(default=None, min_length=6, max_length=6, pattern=r"^\d{6}$")


class RecoveryRegenerateIn(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=256)


class RecoveryCodesOut(BaseModel):
    codes: list[str]
    message: str


class PasswordRecoverIn(BaseModel):
    phone: str = Field(..., min_length=10, max_length=20)
    recovery_code: str = Field(..., min_length=8, max_length=128)
    new_password: str = Field(..., min_length=1, max_length=256)
    confirm_password: str = Field(..., min_length=1, max_length=256)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_indian_mobile(v)


class StatusMessageOut(BaseModel):
    status: str = "ok"
    message: str
