"""Phase 5 comprehensive RBAC, employee invitation, join-flow, and revocation tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from backend.auth.config import get_auth_config
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.db.config import get_database_config
from backend.db.models import EmployeeInvitation, ShopMembership, utc_now
from backend.db.session import create_db_engine, create_session_factory
from backend.main import create_app


def _build_app(tmp_path: Path):
    db_file = tmp_path / "r3_team.db"
    db_cfg = get_database_config(env="test", sqlite_path=str(db_file), seed_demo=False)
    auth_cfg = get_auth_config(
        env="test",
        auth_secret="test-auth-secret-32-chars-minimum-01",
        otp_secret="test-otp-secret-32-chars-minimum-002",
        refresh_secret="test-refresh-secret-32-chars-min-003",
        allow_simulated_otp=True,
        legacy_routes_enabled=False,
    )
    provider = SimulatedDevOtpProvider(expose_preview=False)
    app = create_app(
        db_path=str(tmp_path / "unused_legacy.db"),
        seed_demo=False,
        r3_sqlite_path=str(db_file),
        auth_config=auth_cfg,
        otp_provider=provider,
    )
    factory = create_session_factory(create_db_engine(db_cfg))
    return app, factory, provider


def _ctx_headers(token: str, shop_id: int, scv: int = 1) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "X-Shop-Id": str(shop_id),
        "X-Shop-Context-Version": str(scv),
    }


def _register_shop(client: TestClient, provider: SimulatedDevOtpProvider, *, phone: str, shop_name: str):
    req = client.post(
        "/api/auth/register/request-otp",
        json={
            "phone": phone,
            "shop_name": shop_name,
            "location": "Hyderabad",
            "preferred_language": "en-IN",
            "terms_accepted": True,
        },
    )
    assert req.status_code == 200
    cid = req.json()["challenge_id"]
    otp = provider.get_latest_for_test("+91" + phone[-10:], "REGISTER")
    assert otp is not None
    ver = client.post(
        "/api/auth/register/verify-otp",
        json={"challenge_id": cid, "phone": phone, "otp": otp},
    )
    assert ver.status_code in (200, 201)
    data = ver.json()
    return data["access_token"], data["user"]["id"], data["active_shop_id"]


def test_invitation_lifecycle_join_flow_and_rbac_enforcement(tmp_path: Path) -> None:
    app, factory, provider = _build_app(tmp_path)
    with TestClient(app) as owner_client, TestClient(app) as emp_client, TestClient(app) as other_client:
        tok_owner, owner_uid, shop_id = _register_shop(
            owner_client, provider, phone="9876501001", shop_name="Sri Sai Kirana"
        )
        owner_hdr = _ctx_headers(tok_owner, shop_id, 1)

        # Uninvited phone cannot request join OTP
        assert (
            emp_client.post("/api/auth/join/request-otp", json={"phone": "9876501002"}).status_code
            == 404
        )

        # Invalid mobile rejected
        assert (
            owner_client.post(
                "/api/r3/team/invitations",
                headers=owner_hdr,
                json={"employee_name": "Ravi", "phone": "12345"},
            ).status_code
            == 422
        )

        # Owner creates invitation
        inv_resp = owner_client.post(
            "/api/r3/team/invitations",
            headers=owner_hdr,
            json={"employee_name": "Ravi Kumar", "phone": "9876501002", "intended_role": "EMPLOYEE"},
        )
        assert inv_resp.status_code == 201
        inv_id = inv_resp.json()["id"]

        # Duplicate active pending invitation prevented (409)
        dup_inv = owner_client.post(
            "/api/r3/team/invitations",
            headers=owner_hdr,
            json={"employee_name": "Ravi Duplicate", "phone": "9876501002"},
        )
        assert dup_inv.status_code == 409

        # Other user cannot accept Ravi's invitation
        tok_other, _other_uid, _other_shop = _register_shop(
            other_client, provider, phone="9876501003", shop_name="Other Shop"
        )
        assert (
            other_client.post(
                f"/api/r3/invitations/{inv_id}/accept",
                headers={"Authorization": f"Bearer {tok_other}"},
            ).status_code
            == 403
        )

        # New employee joins via OTP without creating any shop
        jreq = emp_client.post("/api/auth/join/request-otp", json={"phone": "9876501002"})
        assert jreq.status_code == 200
        jotp = provider.get_latest_for_test("+919876501002", "JOIN_INVITE")
        assert jotp is not None
        jver = emp_client.post(
            "/api/auth/join/verify-otp",
            json={"challenge_id": jreq.json()["challenge_id"], "phone": "9876501002", "otp": jotp},
        )
        assert jver.status_code == 200
        assert jver.json()["shops"] == []
        assert jver.json()["active_shop_id"] is None
        emp_tok = jver.json()["access_token"]

        # Employee sees pending invitation and accepts it concurrently (only 1 succeeds)
        mine = emp_client.get(
            "/api/r3/invitations/mine",
            headers={"Authorization": f"Bearer {emp_tok}"},
        )
        assert mine.status_code == 200
        assert len(mine.json()) == 1
        assert mine.json()[0]["id"] == inv_id

        def _accept():
            with TestClient(app) as c:
                return c.post(
                    f"/api/r3/invitations/{inv_id}/accept",
                    headers={"Authorization": f"Bearer {emp_tok}"},
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            acc_resps = list(pool.map(lambda _: _accept(), range(2)))
        assert sorted(r.status_code for r in acc_resps) == [200, 409]

        # Inviting an already active member is rejected (409)
        assert (
            owner_client.post(
                "/api/r3/team/invitations",
                headers=owner_hdr,
                json={"employee_name": "Ravi Again", "phone": "9876501002"},
            ).status_code
            == 409
        )

        # Employee selects shop
        sel = emp_client.post(
            "/api/auth/select-shop",
            headers={"Authorization": f"Bearer {emp_tok}"},
            json={"shop_id": shop_id},
        )
        assert sel.status_code == 200
        emp_hdr = _ctx_headers(
            sel.json()["access_token"],
            shop_id,
            sel.json()["shop_context_version"],
        )

        # Employee permitted operations: dashboard, create/update customer, credit/payment, voice
        assert emp_client.get("/api/r3/dashboard", headers=emp_hdr).status_code == 200
        c_emp = emp_client.post(
            "/api/r3/customers",
            headers=emp_hdr,
            json={"name": "Suresh Rao", "phone": "9876590001"},
        )
        assert c_emp.status_code == 201
        cid = c_emp.json()["id"]
        assert (
            emp_client.patch(
                f"/api/r3/customers/{cid}",
                headers=emp_hdr,
                json={"address": "Main Road"},
            ).status_code
            == 200
        )

        prev = emp_client.post(
            "/api/r3/transactions/preview",
            headers=emp_hdr,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": 200},
        ).json()
        commit = emp_client.post(
            "/api/r3/transactions",
            headers=emp_hdr,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 20000,
                "source": "MANUAL",
                "client_tx_id": prev["client_tx_id"],
                "confirmation_token": prev["confirmation_token"],
            },
        )
        assert commit.status_code == 201
        assert commit.json()["created_by_name"] == "Ravi Kumar"

        vp = emp_client.post(
            "/api/r3/voice/parse",
            headers=emp_hdr,
            json={"transcript": "Add 50 credit to Suresh Rao", "language": "en-IN"},
        )
        assert vp.status_code == 200

        # Employee forbidden operations (403)
        assert emp_client.post(f"/api/r3/customers/{cid}/archive", headers=emp_hdr).status_code == 403
        assert (
            emp_client.patch(
                f"/api/r3/customers/{cid}/consents",
                headers=emp_hdr,
                json={"whatsapp_opted_in": True},
            ).status_code
            == 403
        )
        assert emp_client.get("/api/r3/reminders/preview", headers=emp_hdr).status_code == 403
        assert (
            emp_client.post(
                "/api/r3/reminders/dispatch",
                headers=emp_hdr,
                json={"channel": "WHATSAPP"},
            ).status_code
            == 403
        )
        assert emp_client.get("/api/r3/reminders/logs", headers=emp_hdr).status_code == 403
        assert (
            emp_client.patch(
                "/api/r3/settings",
                headers=emp_hdr,
                json={"name": "Hacked Name"},
            ).status_code
            == 403
        )
        assert emp_client.get("/api/r3/team", headers=emp_hdr).status_code == 403
        assert emp_client.get("/api/r3/team/activity", headers=emp_hdr).status_code == 403
        assert (
            emp_client.post(
                "/api/r3/team/invitations",
                headers=emp_hdr,
                json={"employee_name": "Emp Test", "phone": "9876501099"},
            ).status_code
            == 403
        )


def test_expired_revoked_invitations_and_deactivation_concurrency(tmp_path: Path) -> None:
    app, factory, provider = _build_app(tmp_path)
    with TestClient(app) as owner_client, TestClient(app) as emp_client:
        tok_owner, owner_uid, shop_id = _register_shop(
            owner_client, provider, phone="9876502001", shop_name="Owner Mart"
        )
        owner_hdr = _ctx_headers(tok_owner, shop_id, 1)

        # Existing user with their own shop
        tok_emp, emp_uid, emp_own_shop = _register_shop(
            emp_client, provider, phone="9876502002", shop_name="Emp Personal Shop"
        )

        # Revoked invitation cannot be accepted
        inv_rev = owner_client.post(
            "/api/r3/team/invitations",
            headers=owner_hdr,
            json={"employee_name": "Emp One", "phone": "9876502002"},
        ).json()
        assert (
            owner_client.post(
                f"/api/r3/team/invitations/{inv_rev['id']}/revoke",
                headers=owner_hdr,
            ).status_code
            == 200
        )
        assert (
            emp_client.post(
                f"/api/r3/invitations/{inv_rev['id']}/accept",
                headers={"Authorization": f"Bearer {tok_emp}"},
            ).status_code
            == 409
        )

        # Expired invitation cannot be accepted
        inv_exp = owner_client.post(
            "/api/r3/team/invitations",
            headers=owner_hdr,
            json={"employee_name": "Emp One", "phone": "9876502002"},
        ).json()
        with factory() as s:
            row = s.get(EmployeeInvitation, inv_exp["id"])
            row.expires_at = utc_now() - timedelta(hours=1)
            s.commit()
        assert (
            emp_client.post(
                f"/api/r3/invitations/{inv_exp['id']}/accept",
                headers={"Authorization": f"Bearer {tok_emp}"},
            ).status_code
            == 400
        )

        # Valid invitation accepted by existing user; retains emp_own_shop
        inv_ok = owner_client.post(
            "/api/r3/team/invitations",
            headers=owner_hdr,
            json={"employee_name": "Emp One", "phone": "9876502002"},
        ).json()
        acc = emp_client.post(
            f"/api/r3/invitations/{inv_ok['id']}/accept",
            headers={"Authorization": f"Bearer {tok_emp}"},
        )
        assert acc.status_code == 200
        emp_mem_id = acc.json()["membership_id"]

        sel_emp = emp_client.post(
            "/api/auth/select-shop",
            headers={"Authorization": f"Bearer {tok_emp}"},
            json={"shop_id": shop_id},
        )
        emp_hdr = _ctx_headers(
            sel_emp.json()["access_token"],
            shop_id,
            sel_emp.json()["shop_context_version"],
        )

        # Create customer & preview transaction before racing deactivation vs commit
        cid = emp_client.post(
            "/api/r3/customers",
            headers=emp_hdr,
            json={"name": "Mohan", "phone": "9876502099"},
        ).json()["id"]
        prev = emp_client.post(
            "/api/r3/transactions/preview",
            headers=emp_hdr,
            json={"customer_id": cid, "tx_type": "CREDIT", "amount_rupees": 100},
        ).json()

        def _deactivate():
            with TestClient(app) as c:
                return c.post(
                    f"/api/r3/team/members/{emp_mem_id}/deactivate",
                    headers=owner_hdr,
                )

        def _commit():
            with TestClient(app) as c:
                return c.post(
                    "/api/r3/transactions",
                    headers=emp_hdr,
                    json={
                        "customer_id": cid,
                        "tx_type": "CREDIT",
                        "amount_paise": 10000,
                        "client_tx_id": prev["client_tx_id"],
                        "confirmation_token": prev["confirmation_token"],
                    },
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            fd = pool.submit(_deactivate)
            fc = pool.submit(_commit)
            rd = fd.result()
            rc = fc.result()

        assert rd.status_code == 200
        assert rc.status_code in (201, 403, 409)

        # Deactivated employee immediately loses shop access & cannot select shop
        assert emp_client.get("/api/r3/dashboard", headers=emp_hdr).status_code == 403
        assert (
            emp_client.post(
                "/api/auth/select-shop",
                headers={"Authorization": f"Bearer {tok_emp}"},
                json={"shop_id": shop_id},
            ).status_code
            == 403
        )
        # Employee's own shop membership remains intact!
        assert (
            emp_client.post(
                "/api/auth/select-shop",
                headers={"Authorization": f"Bearer {tok_emp}"},
                json={"shop_id": emp_own_shop},
            ).status_code
            == 200
        )

        # Owner cannot deactivate final active owner
        with factory() as s:
            owner_mem = s.query(ShopMembership).filter_by(shop_id=shop_id, user_id=owner_uid).one()
            owner_mem_id = owner_mem.id
        assert (
            owner_client.post(
                f"/api/r3/team/members/{owner_mem_id}/deactivate",
                headers=owner_hdr,
            ).status_code
            == 400
        )

        # Owner can reactivate employee and inspect audit activity
        assert (
            owner_client.post(
                f"/api/r3/team/members/{emp_mem_id}/reactivate",
                headers=owner_hdr,
            ).status_code
            == 200
        )
        # Re-selecting shop after reactivation must NOT make old confirmation tokens valid again
        sel_after = emp_client.post(
            "/api/auth/select-shop",
            headers={"Authorization": f"Bearer {tok_emp}"},
            json={"shop_id": shop_id},
        )
        assert sel_after.status_code == 200
        emp_hdr_after = _ctx_headers(
            sel_after.json()["access_token"],
            shop_id,
            sel_after.json()["shop_context_version"],
        )
        old_token_replay = emp_client.post(
            "/api/r3/transactions",
            headers=emp_hdr_after,
            json={
                "customer_id": cid,
                "tx_type": "CREDIT",
                "amount_paise": 10000,
                "client_tx_id": prev["client_tx_id"],
                "confirmation_token": prev["confirmation_token"],
            },
        )
        assert old_token_replay.status_code in (400, 409)
        activity = owner_client.get("/api/r3/team/activity", headers=owner_hdr).json()
        actions = {a["action"] for a in activity}
        assert {"INVITATION_CREATED", "INVITATION_REVOKED", "INVITATION_ACCEPTED", "EMPLOYEE_DEACTIVATED", "EMPLOYEE_REACTIVATED"}.issubset(actions)
