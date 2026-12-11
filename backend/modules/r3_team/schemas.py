"""Pydantic schemas for Round 3 Team Management and Employee Invitations."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from backend.auth.security import normalize_indian_mobile


class R3InviteCreateIn(BaseModel):
    employee_name: str = Field(..., min_length=2, max_length=120)
    phone: str = Field(..., min_length=10, max_length=20)
    intended_role: Literal["EMPLOYEE"] = "EMPLOYEE"

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_indian_mobile(v)

    @field_validator("employee_name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        cleaned = " ".join(v.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Employee name must be at least 2 characters.")
        return cleaned


class R3TeamMemberOut(BaseModel):
    membership_id: int
    user_id: int
    display_name: str
    masked_phone: str
    role: str
    status: str
    created_at: str
    updated_at: str


class R3InvitationOut(BaseModel):
    id: int
    shop_id: int
    shop_name: str
    employee_name: str
    masked_phone: str
    intended_role: str
    status: str
    expires_at: str
    created_at: str
    invitation_secret: Optional[str] = None


class R3UserInvitationOut(BaseModel):
    id: int
    shop_id: int
    shop_name: str
    shop_location: str
    employee_name: str
    intended_role: str
    status: str
    expires_at: str
    created_at: str
    invitation_secret: Optional[str] = None


class R3TeamActivityOut(BaseModel):
    id: int
    action: str
    entity_type: str
    entity_id: str
    actor_name: str
    metadata_json: str
    created_at: str


class R3AcceptInvitationIn(BaseModel):
    invitation_secret: Optional[str] = Field(default=None, min_length=8, max_length=128)


class R3TeamOverviewOut(BaseModel):
    shop_id: int
    shop_name: str
    total_members: int
    active_members: int
    pending_invitations: int
    members: list[R3TeamMemberOut]
    invitations: list[R3InvitationOut]


class R3AcceptInvitationOut(BaseModel):
    accepted: bool
    shop_id: int
    shop_name: str
    role: str
    membership_id: int
