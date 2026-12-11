"""FastAPI router for Round 3 Team Management and Employee Invitations."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response

from backend.auth.dependencies import AuthContext, ShopContext

from .schemas import (
    R3AcceptInvitationIn,
    R3AcceptInvitationOut,
    R3InvitationOut,
    R3InviteCreateIn,
    R3TeamActivityOut,
    R3TeamMemberOut,
    R3TeamOverviewOut,
    R3UserInvitationOut,
)
from .service import R3TeamError, R3TeamService


def create_r3_team_router(
    *,
    service: R3TeamService,
    get_current_auth,
    get_current_shop,
    get_current_shop_mutation,
) -> APIRouter:
    router = APIRouter(prefix="/api/r3", tags=["r3-team"])

    @router.get("/team", response_model=R3TeamOverviewOut)
    def get_team_overview(ctx: ShopContext = Depends(get_current_shop)) -> R3TeamOverviewOut:
        try:
            return service.get_team_overview(ctx)
        except R3TeamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/team/invitations", response_model=R3InvitationOut, status_code=201)
    def create_invitation(
        payload: R3InviteCreateIn,
        response: Response,
        ctx: ShopContext = Depends(get_current_shop_mutation),
    ) -> R3InvitationOut:
        try:
            out = service.create_invitation(ctx, payload)
        except R3TeamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        return out

    @router.post("/team/invitations/{invitation_id}/revoke", response_model=R3InvitationOut)
    def revoke_invitation(
        invitation_id: int,
        ctx: ShopContext = Depends(get_current_shop_mutation),
    ) -> R3InvitationOut:
        try:
            return service.revoke_invitation(ctx, invitation_id)
        except R3TeamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/team/members/{membership_id}/deactivate", response_model=R3TeamMemberOut)
    def deactivate_member(
        membership_id: int,
        ctx: ShopContext = Depends(get_current_shop_mutation),
    ) -> R3TeamMemberOut:
        try:
            return service.deactivate_member(ctx, membership_id)
        except R3TeamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/team/members/{membership_id}/reactivate", response_model=R3TeamMemberOut)
    def reactivate_member(
        membership_id: int,
        ctx: ShopContext = Depends(get_current_shop_mutation),
    ) -> R3TeamMemberOut:
        try:
            return service.reactivate_member(ctx, membership_id)
        except R3TeamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/team/activity", response_model=list[R3TeamActivityOut])
    def list_team_activity(
        limit: int = Query(default=30, ge=1, le=100),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> list[R3TeamActivityOut]:
        try:
            return service.list_team_activity(ctx, limit=limit)
        except R3TeamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/invitations/mine", response_model=list[R3UserInvitationOut])
    def list_my_invitations(
        auth_ctx: AuthContext = Depends(get_current_auth),
    ) -> list[R3UserInvitationOut]:
        try:
            return service.list_my_invitations(auth_ctx)
        except R3TeamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/invitations/{invitation_id}/accept", response_model=R3AcceptInvitationOut)
    def accept_invitation(
        invitation_id: int,
        payload: Optional[R3AcceptInvitationIn] = Body(default=None),
        auth_ctx: AuthContext = Depends(get_current_auth),
    ) -> R3AcceptInvitationOut:
        try:
            return service.accept_invitation(
                auth_ctx,
                invitation_id,
                invitation_secret=payload.invitation_secret if payload is not None else None,
            )
        except R3TeamError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return router
