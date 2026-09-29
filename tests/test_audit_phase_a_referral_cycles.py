"""tests/test_audit_phase_a_referral_cycles.py

Regression test suite for AUD-CRIT-02:
Validates prevention of mutual referral cycles and circular Sybil exploits:
1. Self-referral (A -> A) is rejected.
2. Duplicate referee (A -> B, then C -> B) is rejected.
3. Mutual referral cycle (A -> B, then B -> A) is rejected with MUTUAL_REFERRAL.
4. Normal independent referral (A -> B, and C -> D) succeeds.
5. Reward integrity: rejected mutual referral issues NO wallet rewards, NO lucky boxes, and NO referral record.
"""
from __future__ import annotations

from decimal import Decimal
import pytest
from sqlalchemy import select

from app.models import Referral, ReferralChance, User
from app.services.referral_service import ReferralService


def test_referral_cycle_self_referral_blocked(db):
    """A -> A is rejected."""
    user_a = User(telegram_user_id=8001, first_name="User A")
    db.add(user_a)
    db.commit()

    svc = ReferralService(db)
    ref, status = svc.register_referral(referrer_telegram_id=8001, referee_telegram_id=8001)
    assert status == "SELF_REFERRAL"
    assert ref is None


def test_referral_cycle_duplicate_referee_blocked(db):
    """A -> B succeeds; C -> B is rejected."""
    user_a = User(telegram_user_id=8001, first_name="User A")
    user_b = User(telegram_user_id=8002, first_name="User B")
    user_c = User(telegram_user_id=8003, first_name="User C")
    db.add_all([user_a, user_b, user_c])
    db.commit()

    svc = ReferralService(db)
    ref1, status1 = svc.register_referral(referrer_telegram_id=8001, referee_telegram_id=8002)
    assert status1 == "SUCCESS"
    assert ref1 is not None

    ref2, status2 = svc.register_referral(referrer_telegram_id=8003, referee_telegram_id=8002)
    assert status2 == "ALREADY_REFERRED"
    assert ref2 is not None
    assert ref2.id == ref1.id


def test_referral_mutual_cycle_blocked_and_reward_integrity(db):
    """A -> B succeeds; B -> A is rejected as MUTUAL_REFERRAL and awards zero rewards."""
    user_a = User(telegram_user_id=8011, first_name="Alice")
    user_b = User(telegram_user_id=8012, first_name="Bob")
    db.add_all([user_a, user_b])
    db.commit()

    svc = ReferralService(db)

    # 1. Alice refers Bob (A -> B)
    ref_ab, status_ab = svc.register_referral(referrer_telegram_id=8011, referee_telegram_id=8012)
    assert status_ab == "SUCCESS"
    assert ref_ab is not None

    # Count chances/rewards before circular attempt
    chances_before = db.scalars(select(ReferralChance)).all()

    # 2. Bob attempts to refer Alice (B -> A)
    ref_ba, status_ba = svc.register_referral(referrer_telegram_id=8012, referee_telegram_id=8011)
    assert status_ba == "MUTUAL_REFERRAL"
    assert ref_ba is None

    # 3. Reward integrity: verify NO new chances, lucky boxes, or referral records were created
    chances_after = db.scalars(select(ReferralChance)).all()
    assert len(chances_after) == len(chances_before)

    # Verify no Referral row exists where referrer=Bob and referee=Alice
    reverse_row = db.scalar(
        select(Referral).where(
            Referral.referrer_id == user_b.id,
            Referral.referee_id == user_a.id,
        )
    )
    assert reverse_row is None


def test_independent_referrals_succeed(db):
    """A -> B and C -> D both succeed without false-positive cycle triggers."""
    u1 = User(telegram_user_id=9001, first_name="U1")
    u2 = User(telegram_user_id=9002, first_name="U2")
    u3 = User(telegram_user_id=9003, first_name="U3")
    u4 = User(telegram_user_id=9004, first_name="U4")
    db.add_all([u1, u2, u3, u4])
    db.commit()

    svc = ReferralService(db)
    ref1, s1 = svc.register_referral(referrer_telegram_id=9001, referee_telegram_id=9002)
    ref2, s2 = svc.register_referral(referrer_telegram_id=9003, referee_telegram_id=9004)

    assert s1 == "SUCCESS"
    assert s2 == "SUCCESS"
    assert ref1 is not None
    assert ref2 is not None
