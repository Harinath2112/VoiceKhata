"""Team management, employee invitation, and membership revocation services."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import desc, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.auth.dependencies import AuthContext, ShopContext
from backend.auth.permissions import PERM_AUDIT_VIEW, PERM_TEAM_MANAGE, assert_shop_permission
from backend.auth.security import mask_indian_mobile
from backend.db.models import (
    AuditEvent,
    AuthSession,
    EmployeeInvitation,
    Shop,
    ShopMembership,
    User,
    utc_now,
)

from .schemas import (
    R3AcceptInvitationOut,
    R3InvitationOut,
    R3InviteCreateIn,
    R3TeamActivityOut,
    R3TeamMemberOut,
    R3TeamOverviewOut,
    R3UserInvitationOut,
)


class R3TeamError(Exception):
    """Domain error for team and invitation operations."""

    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class R3TeamService:
    """Handles owner-controlled invitations, employee acceptance, and membership revocation."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        invitation_ttl_days: int = 7,
        invite_secret_key: Optional[str] = None,
        env: str = "development",
    ) -> None:
        dev_fallback = "voicekhata-dev-only-auth-secret-do-not-use-in-prod-32bytes"
        if env == "production" and (not invite_secret_key or invite_secret_key == dev_fallback):
            raise ValueError("Production R3TeamService requires an explicit invite_secret_key.")
        self.session_factory = session_factory
        self.invitation_ttl_days = invitation_ttl_days
        self.invite_secret_key = invite_secret_key or dev_fallback

    def _log_audit(
        self,
        session: Session,
        *,
        shop_id: Optional[int],
        actor_user_id: int,
        action: str,
        entity_type: str,
        entity_id: str,
        metadata: Optional[dict] = None,
    ) -> None:
        session.add(
            AuditEvent(
                shop_id=shop_id,
                actor_user_id=actor_user_id,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                metadata_json=json.dumps(metadata or {}),
                created_at=utc_now(),
            )
        )

    def _expire_stale_invitations(
        self, session: Session, *, shop_id: Optional[int] = None, phone: Optional[str] = None
    ) -> None:
        now = utc_now()
        stmt = (
            update(EmployeeInvitation)
            .where(
                EmployeeInvitation.status == "PENDING",
                EmployeeInvitation.expires_at <= now,
            )
            .values(status="EXPIRED", updated_at=now)
        )
        if shop_id is not None:
            stmt = stmt.where(EmployeeInvitation.shop_id == shop_id)
        if phone is not None:
            stmt = stmt.where(EmployeeInvitation.invited_phone == phone)
        session.execute(stmt)

    def get_team_overview(self, ctx: ShopContext) -> R3TeamOverviewOut:
        assert_shop_permission(ctx, PERM_TEAM_MANAGE)
        session = self.session_factory()
        try:
            self._expire_stale_invitations(session, shop_id=ctx.shop_id)
            session.commit()

            rows = session.execute(
                select(ShopMembership, User)
                .join(User, User.id == ShopMembership.user_id)
                .where(ShopMembership.shop_id == ctx.shop_id)
                .order_by(ShopMembership.role.desc(), ShopMembership.id.asc())
            ).all()

            members = [
                R3TeamMemberOut(
                    membership_id=m.id,
                    user_id=u.id,
                    display_name=u.display_name,
                    masked_phone=mask_indian_mobile(u.phone),
                    role=m.role,
                    status=m.status,
                    created_at=_ensure_utc(m.created_at).isoformat(),
                    updated_at=_ensure_utc(m.updated_at).isoformat(),
                )
                for m, u in rows
            ]

            invs = session.scalars(
                select(EmployeeInvitation)
                .where(EmployeeInvitation.shop_id == ctx.shop_id)
                .order_by(desc(EmployeeInvitation.created_at), desc(EmployeeInvitation.id))
            ).all()

            inv_outs = [
                R3InvitationOut(
                    id=inv.id,
                    shop_id=inv.shop_id,
                    shop_name=ctx.shop_name,
                    employee_name=inv.employee_name,
                    masked_phone=mask_indian_mobile(inv.invited_phone),
                    intended_role=inv.intended_role,
                    status=inv.status,
                    expires_at=_ensure_utc(inv.expires_at).isoformat(),
                    created_at=_ensure_utc(inv.created_at).isoformat(),
                )
                for inv in invs
            ]

            return R3TeamOverviewOut(
                shop_id=ctx.shop_id,
                shop_name=ctx.shop_name,
                total_members=len(members),
                active_members=sum(1 for m in members if m.status == "ACTIVE"),
                pending_invitations=sum(1 for i in inv_outs if i.status == "PENDING"),
                members=members,
                invitations=inv_outs,
            )
        finally:
            session.close()

    def create_invitation(self, ctx: ShopContext, payload: R3InviteCreateIn) -> R3InvitationOut:
        assert_shop_permission(ctx, PERM_TEAM_MANAGE)
        now = utc_now()
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            self._expire_stale_invitations(
                session, shop_id=ctx.shop_id, phone=payload.phone
            )

            existing_user = session.scalar(select(User).where(User.phone == payload.phone))
            if existing_user is not None:
                active_mem = session.scalar(
                    select(ShopMembership).where(
                        ShopMembership.shop_id == ctx.shop_id,
                        ShopMembership.user_id == existing_user.id,
                        ShopMembership.status == "ACTIVE",
                    )
                )
                if active_mem is not None:
                    raise R3TeamError(
                        "This mobile number is already an active member of this shop.",
                        status_code=409,
                    )

            existing_inv = session.scalar(
                select(EmployeeInvitation).where(
                    EmployeeInvitation.shop_id == ctx.shop_id,
                    EmployeeInvitation.invited_phone == payload.phone,
                    EmployeeInvitation.status == "PENDING",
                )
            )
            if existing_inv is not None:
                raise R3TeamError(
                    "An active pending invitation already exists for this mobile number.",
                    status_code=409,
                )

            from backend.auth.passwords import (
                compute_invite_secret_digest,
                generate_high_entropy_secret,
            )

            raw_invite_secret = generate_high_entropy_secret()
            invite_secret_digest = compute_invite_secret_digest(
                secret=self.invite_secret_key,
                shop_id=ctx.shop_id,
                phone=payload.phone,
                invite_secret=raw_invite_secret,
            )
            inv = EmployeeInvitation(
                shop_id=ctx.shop_id,
                invited_phone=payload.phone,
                employee_name=payload.employee_name,
                intended_role="EMPLOYEE",
                invited_by_user_id=ctx.user_id,
                invite_secret_digest=invite_secret_digest,
                status="PENDING",
                expires_at=now + timedelta(days=self.invitation_ttl_days),
                created_at=now,
                updated_at=now,
            )
            session.add(inv)
            try:
                session.flush()
            except IntegrityError as exc:
                session.rollback()
                raise R3TeamError(
                    "An active pending invitation already exists for this mobile number.",
                    status_code=409,
                ) from exc

            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="INVITATION_CREATED",
                entity_type="employee_invitation",
                entity_id=str(inv.id),
                metadata={
                    "employee_name": inv.employee_name,
                    "intended_role": inv.intended_role,
                },
            )
            session.commit()
            return R3InvitationOut(
                id=inv.id,
                shop_id=inv.shop_id,
                shop_name=ctx.shop_name,
                employee_name=inv.employee_name,
                masked_phone=mask_indian_mobile(inv.invited_phone),
                intended_role=inv.intended_role,
                status=inv.status,
                expires_at=_ensure_utc(inv.expires_at).isoformat(),
                created_at=_ensure_utc(inv.created_at).isoformat(),
                invitation_secret=raw_invite_secret,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def revoke_invitation(self, ctx: ShopContext, invitation_id: int) -> R3InvitationOut:
        assert_shop_permission(ctx, PERM_TEAM_MANAGE)
        now = utc_now()
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            stmt = select(EmployeeInvitation).where(
                EmployeeInvitation.id == invitation_id,
                EmployeeInvitation.shop_id == ctx.shop_id,
            )
            if dialect_name == "postgresql":
                stmt = stmt.with_for_update()
            inv = session.scalar(stmt)
            if inv is None:
                raise R3TeamError("Invitation not found.", status_code=404)
            if inv.status != "PENDING":
                raise R3TeamError(
                    f"Cannot revoke invitation in '{inv.status}' status.",
                    status_code=409,
                )

            inv.status = "REVOKED"
            inv.revoked_at = now
            inv.updated_at = now
            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="INVITATION_REVOKED",
                entity_type="employee_invitation",
                entity_id=str(inv.id),
            )
            session.commit()
            return R3InvitationOut(
                id=inv.id,
                shop_id=inv.shop_id,
                shop_name=ctx.shop_name,
                employee_name=inv.employee_name,
                masked_phone=mask_indian_mobile(inv.invited_phone),
                intended_role=inv.intended_role,
                status=inv.status,
                expires_at=_ensure_utc(inv.expires_at).isoformat(),
                created_at=_ensure_utc(inv.created_at).isoformat(),
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def deactivate_member(self, ctx: ShopContext, membership_id: int) -> R3TeamMemberOut:
        assert_shop_permission(ctx, PERM_TEAM_MANAGE)
        now = utc_now()
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            # Lock order: AuthSession (ORDER BY id) -> ShopMembership (ORDER BY id)
            pre_target = session.scalar(
                select(ShopMembership.user_id).where(
                    ShopMembership.id == membership_id,
                    ShopMembership.shop_id == ctx.shop_id,
                )
            )
            if pre_target is None:
                raise R3TeamError("Team member not found.", status_code=404)

            sess_stmt = (
                select(AuthSession)
                .where(
                    AuthSession.user_id == pre_target,
                    AuthSession.revoked_at.is_(None),
                )
                .order_by(AuthSession.id.asc())
            )
            if dialect_name == "postgresql":
                sess_stmt = sess_stmt.with_for_update()
            active_sessions = session.scalars(sess_stmt).all()

            mem_stmt = select(ShopMembership).where(
                ShopMembership.id == membership_id,
                ShopMembership.shop_id == ctx.shop_id,
            )
            if dialect_name == "postgresql":
                mem_stmt = mem_stmt.with_for_update()
            target = session.scalar(mem_stmt)
            if target is None:
                raise R3TeamError("Team member not found.", status_code=404)

            if target.role == "OWNER":
                active_owners = session.scalars(
                    select(ShopMembership).where(
                        ShopMembership.shop_id == ctx.shop_id,
                        ShopMembership.role == "OWNER",
                        ShopMembership.status == "ACTIVE",
                    )
                ).all()
                if len(active_owners) <= 1 and target.status == "ACTIVE":
                    raise R3TeamError(
                        "Cannot deactivate the final active shop owner.",
                        status_code=400,
                    )

            if target.status == "REVOKED":
                raise R3TeamError("Member is already deactivated.", status_code=409)

            target.status = "REVOKED"
            target.updated_at = now

            # Invalidate active shop context on target's sessions
            for sess in active_sessions:
                if sess.active_shop_id == ctx.shop_id:
                    sess.active_shop_id = None
                sess.shop_context_version = (sess.shop_context_version or 1) + 1

            user = session.get(User, target.user_id)
            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="EMPLOYEE_DEACTIVATED",
                entity_type="shop_membership",
                entity_id=str(target.id),
                metadata={"target_user_id": target.user_id, "role": target.role},
            )
            session.commit()
            return R3TeamMemberOut(
                membership_id=target.id,
                user_id=target.user_id,
                display_name=user.display_name if user else "Member",
                masked_phone=mask_indian_mobile(user.phone) if user else "",
                role=target.role,
                status=target.status,
                created_at=_ensure_utc(target.created_at).isoformat(),
                updated_at=_ensure_utc(target.updated_at).isoformat(),
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def reactivate_member(self, ctx: ShopContext, membership_id: int) -> R3TeamMemberOut:
        assert_shop_permission(ctx, PERM_TEAM_MANAGE)
        now = utc_now()
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            # Lock order: AuthSession (ORDER BY id) -> ShopMembership (ORDER BY id)
            pre_target = session.scalar(
                select(ShopMembership.user_id).where(
                    ShopMembership.id == membership_id,
                    ShopMembership.shop_id == ctx.shop_id,
                )
            )
            if pre_target is None:
                raise R3TeamError("Team member not found.", status_code=404)

            sess_stmt = (
                select(AuthSession)
                .where(
                    AuthSession.user_id == pre_target,
                    AuthSession.revoked_at.is_(None),
                )
                .order_by(AuthSession.id.asc())
            )
            if dialect_name == "postgresql":
                sess_stmt = sess_stmt.with_for_update()
            active_sessions = session.scalars(sess_stmt).all()

            mem_stmt = select(ShopMembership).where(
                ShopMembership.id == membership_id,
                ShopMembership.shop_id == ctx.shop_id,
            )
            if dialect_name == "postgresql":
                mem_stmt = mem_stmt.with_for_update()
            target = session.scalar(mem_stmt)
            if target is None:
                raise R3TeamError("Team member not found.", status_code=404)
            if target.role != "EMPLOYEE":
                raise R3TeamError("Only employee memberships can be reactivated here.", status_code=403)
            if target.status == "ACTIVE":
                raise R3TeamError("Member is already active.", status_code=409)

            target.status = "ACTIVE"
            target.updated_at = now
            for sess in active_sessions:
                sess.shop_context_version = (sess.shop_context_version or 1) + 1
            user = session.get(User, target.user_id)
            self._log_audit(
                session,
                shop_id=ctx.shop_id,
                actor_user_id=ctx.user_id,
                action="EMPLOYEE_REACTIVATED",
                entity_type="shop_membership",
                entity_id=str(target.id),
                metadata={"target_user_id": target.user_id},
            )
            session.commit()
            return R3TeamMemberOut(
                membership_id=target.id,
                user_id=target.user_id,
                display_name=user.display_name if user else "Member",
                masked_phone=mask_indian_mobile(user.phone) if user else "",
                role=target.role,
                status=target.status,
                created_at=_ensure_utc(target.created_at).isoformat(),
                updated_at=_ensure_utc(target.updated_at).isoformat(),
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def list_team_activity(self, ctx: ShopContext, *, limit: int = 30) -> list[R3TeamActivityOut]:
        assert_shop_permission(ctx, PERM_AUDIT_VIEW)
        session = self.session_factory()
        try:
            events = session.scalars(
                select(AuditEvent)
                .where(AuditEvent.shop_id == ctx.shop_id)
                .order_by(desc(AuditEvent.created_at), desc(AuditEvent.id))
                .limit(limit)
            ).all()
            actor_ids = sorted({e.actor_user_id for e in events if e.actor_user_id is not None})
            actors = (
                {
                    u.id: u.display_name
                    for u in session.scalars(select(User).where(User.id.in_(actor_ids))).all()
                }
                if actor_ids
                else {}
            )
            return [
                R3TeamActivityOut(
                    id=e.id,
                    action=e.action,
                    entity_type=e.entity_type,
                    entity_id=e.entity_id,
                    actor_name=actors.get(e.actor_user_id, "System") if e.actor_user_id else "System",
                    metadata_json=e.metadata_json,
                    created_at=_ensure_utc(e.created_at).isoformat(),
                )
                for e in events
            ]
        finally:
            session.close()

    def list_my_invitations(self, auth_ctx: AuthContext) -> list[R3UserInvitationOut]:
        from backend.auth.dependencies import is_user_credential_active

        session = self.session_factory()
        try:
            user = session.get(User, auth_ctx.user_id)
            if not is_user_credential_active(user):
                raise R3TeamError("User account is unavailable.", status_code=403)
            if not (user.phone_verified or user.is_verified):
                # Unverified-phone password accounts must never enumerate invitations by phone
                return []
            self._expire_stale_invitations(session, phone=user.phone)
            session.commit()

            rows = session.execute(
                select(EmployeeInvitation, Shop)
                .join(Shop, Shop.id == EmployeeInvitation.shop_id)
                .where(
                    EmployeeInvitation.invited_phone == user.phone,
                    EmployeeInvitation.status == "PENDING",
                    Shop.status == "ACTIVE",
                )
                .order_by(desc(EmployeeInvitation.created_at), desc(EmployeeInvitation.id))
            ).all()
            return [
                R3UserInvitationOut(
                    id=inv.id,
                    shop_id=inv.shop_id,
                    shop_name=shop.name,
                    shop_location=shop.location,
                    employee_name=inv.employee_name,
                    intended_role=inv.intended_role,
                    status=inv.status,
                    expires_at=_ensure_utc(inv.expires_at).isoformat(),
                    created_at=_ensure_utc(inv.created_at).isoformat(),
                )
                for inv, shop in rows
            ]
        finally:
            session.close()

    def accept_invitation(
        self,
        auth_ctx: AuthContext,
        invitation_id: int,
        *,
        invitation_secret: Optional[str] = None,
    ) -> R3AcceptInvitationOut:
        import hmac
        from backend.auth.dependencies import is_user_credential_active
        from backend.auth.passwords import compute_invite_secret_digest

        now = utc_now()
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            user = session.get(User, auth_ctx.user_id)
            if not is_user_credential_active(user):
                raise R3TeamError("Active authenticated account required.", status_code=403)

            inv_stmt = select(EmployeeInvitation).where(EmployeeInvitation.id == invitation_id)
            if dialect_name == "postgresql":
                inv_stmt = inv_stmt.with_for_update()
            inv = session.scalar(inv_stmt)
            now = utc_now()
            if inv is None:
                raise R3TeamError("Invitation not found.", status_code=404)
            if inv.invited_phone != user.phone:
                raise R3TeamError(
                    "This invitation is not addressed to your verified mobile number.",
                    status_code=403,
                )
            phone_is_verified = bool(user.phone_verified or user.is_verified)
            if not phone_is_verified or invitation_secret is not None:
                if not invitation_secret or not inv.invite_secret_digest:
                    raise R3TeamError(
                        "Valid invitation secret is required to accept this invitation.",
                        status_code=403,
                    )
                expected_digest = compute_invite_secret_digest(
                    secret=self.invite_secret_key,
                    shop_id=inv.shop_id,
                    phone=user.phone,
                    invite_secret=invitation_secret,
                )
                if not hmac.compare_digest(expected_digest, inv.invite_secret_digest):
                    raise R3TeamError(
                        "Invalid invitation secret for this shop invitation.",
                        status_code=403,
                    )
            if inv.status == "PENDING" and _ensure_utc(inv.expires_at) <= now:
                inv.status = "EXPIRED"
                inv.updated_at = now
                session.commit()
                raise R3TeamError("Invitation has expired.", status_code=400)
            if inv.status != "PENDING":
                raise R3TeamError(
                    f"Invitation is no longer valid (status: {inv.status}).",
                    status_code=409,
                )

            shop = session.get(Shop, inv.shop_id)
            if shop is None or shop.status != "ACTIVE":
                raise R3TeamError("Target shop is inactive or unavailable.", status_code=403)

            mem_stmt = select(ShopMembership).where(
                ShopMembership.shop_id == inv.shop_id,
                ShopMembership.user_id == user.id,
            )
            if dialect_name == "postgresql":
                mem_stmt = mem_stmt.with_for_update()
            membership = session.scalar(mem_stmt)
            now = utc_now()
            if inv.status == "PENDING" and _ensure_utc(inv.expires_at) <= now:
                inv.status = "EXPIRED"
                inv.updated_at = now
                session.commit()
                raise R3TeamError("Invitation has expired.", status_code=400)
            if membership is None:
                membership = ShopMembership(
                    shop_id=inv.shop_id,
                    user_id=user.id,
                    role="EMPLOYEE",
                    status="ACTIVE",
                    created_at=now,
                    updated_at=now,
                )
                session.add(membership)
                session.flush()
            else:
                if membership.status == "ACTIVE":
                    raise R3TeamError("You already have an active membership in this shop.", status_code=409)
                membership.role = "EMPLOYEE"
                membership.status = "ACTIVE"
                membership.updated_at = now

            inv.status = "ACCEPTED"
            inv.accepted_by_user_id = user.id
            inv.accepted_at = now
            inv.updated_at = now

            self._log_audit(
                session,
                shop_id=inv.shop_id,
                actor_user_id=user.id,
                action="INVITATION_ACCEPTED",
                entity_type="employee_invitation",
                entity_id=str(inv.id),
                metadata={"membership_id": membership.id, "role": membership.role},
            )
            self._log_audit(
                session,
                shop_id=inv.shop_id,
                actor_user_id=user.id,
                action="EMPLOYEE_ACTIVATED",
                entity_type="shop_membership",
                entity_id=str(membership.id),
                metadata={"user_id": user.id},
            )
            session.commit()
            return R3AcceptInvitationOut(
                accepted=True,
                shop_id=inv.shop_id,
                shop_name=shop.name,
                role=membership.role,
                membership_id=membership.id,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
