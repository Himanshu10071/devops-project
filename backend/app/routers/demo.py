"""Public guest endpoints. All records and reference data are synthetic or session-local."""
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ..config import settings
from ..demo_models import DemoCheckIn, DemoIP, DemoMember, DemoSession
from ..demo_sessions import HOUR, GuestRequest, guest_request, lock_ip, now_seconds, rate_error
from ..demo_sessions import recent_actions, session_state, start_session
from ..schemas import CheckInOut, DashboardStats, Gender, MemberOut, MembershipState, MemberStatus, PlanOut, TrainerOut
from ..services import add_months, membership_state

router = APIRouter(prefix="/api/demo", tags=["guest demo"])
Guest = Annotated[GuestRequest, Depends(guest_request)]
RecordID = Annotated[int, Path(ge=1, le=2147483647)]
CATALOG_DATE = datetime(2024, 1, 1, tzinfo=timezone.utc)
PLANS = {
    1: PlanOut(id=1, name="Demo Monthly", duration_months=1, price=1500,
               description="Sample gym floor membership", created_at=CATALOG_DATE),
    2: PlanOut(id=2, name="Demo Quarterly", duration_months=3, price=4000,
               description="Sample gym and group classes membership", created_at=CATALOG_DATE),
}
TRAINERS = {
    1: TrainerOut(id=1, name="Coach Avery", specialization="Strength", experience_years=5, created_at=CATALOG_DATE),
    2: TrainerOut(id=2, name="Coach Jordan", specialization="Mobility", experience_years=4, created_at=CATALOG_DATE),
}


class GuestMemberInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    full_name: str = Field(min_length=1, max_length=120)
    gender: Gender = "OTHER"
    status: MemberStatus = "ACTIVE"
    plan_id: int
    trainer_id: int | None = None
    start_date: date | None = None


class GuestCheckInInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    member_id: int = Field(ge=1, le=2147483647)


class SessionState(BaseModel):
    active: bool
    limit: int
    remaining: int
    expires_at: datetime | None
    resets_at: datetime | None


class MutationResult[T](BaseModel):
    record: T
    session: SessionState


def as_member(member: DemoMember) -> MemberOut:
    trainer = TRAINERS.get(member.trainer_id)
    return MemberOut(
        id=member.id, full_name=member.full_name, email="", phone="", gender=member.gender,
        status=member.status, membership_state=membership_state(member),
        plan_id=member.plan_id, plan_name=PLANS[member.plan_id].name,
        trainer_id=member.trainer_id, trainer_name=trainer.name if trainer else None,
        start_date=member.start_date, end_date=member.end_date, created_at=member.created_at,
        days_left=max(0, (member.end_date - date.today()).days),
    )


def member_query(session: DemoSession):
    return select(DemoMember).where(DemoMember.session_key == session.token_hash)


def own_member(guest: GuestRequest, session: DemoSession, member_id: int) -> DemoMember:
    member = guest.db.scalar(member_query(session).where(DemoMember.id == member_id))
    if member is None:
        raise HTTPException(404, "Demo member not found.")
    return member


def member_fields(payload: GuestMemberInput):
    if payload.plan_id not in PLANS or (payload.trainer_id is not None and payload.trainer_id not in TRAINERS):
        raise HTTPException(422, "Choose a demo plan and trainer from the list.")
    start = payload.start_date or date.today()
    if abs((start - date.today()).days) > 366:
        raise HTTPException(422, "Choose a start date within one year of today.")
    return payload.model_dump() | {"start_date": start, "end_date": add_months(start, PLANS[payload.plan_id].duration_months)}


def begin_mutation(guest: GuestRequest):
    ip = lock_ip(guest.db, guest.ip_key)
    session = guest.session(lock=True)
    now = now_seconds()
    actions = recent_actions(ip, now)
    if len(actions) >= settings.demo_action_limit:
        retry = actions[len(actions) - settings.demo_action_limit] + HOUR - now
        raise rate_error("Demo action limit reached. You can keep browsing.", retry)
    return ip, session, actions


def finish_mutation(guest, ip, session, actions, record):
    now = now_seconds()
    ip.actions = [*actions, now]
    ip.expires_at = now + HOUR
    result = {"record": record, "session": session_state(ip, session)}
    guest.db.commit()
    return result


@router.get("/session", response_model=SessionState)
def get_session(guest: Guest):
    return session_state(guest.db.get(DemoIP, guest.ip_key), guest.session(required=False))


@router.post("/session", response_model=SessionState)
def open_session(guest: Guest, response: Response):
    ip, session, created = start_session(guest, response)
    if created:
        start = date.today() - timedelta(days=3)
        guest.db.add(DemoMember(
            session_key=session.token_hash, full_name="Sample Member", gender="OTHER", status="ACTIVE",
            plan_id=1, trainer_id=1, start_date=start, end_date=add_months(start, 1),
        ))
    result = session_state(ip, session)
    guest.db.commit()
    return result


@router.get("/members", response_model=list[MemberOut])
def members(guest: Guest, q: Annotated[str, Query(max_length=120)] = "", state: MembershipState | None = None):
    rows = guest.db.scalars(member_query(guest.session()).order_by(DemoMember.id.desc()))
    return [as_member(m) for m in rows if q.lower() in m.full_name.lower() and (not state or membership_state(m) == state)]


@router.get("/members/{member_id}", response_model=MemberOut)
def member(member_id: RecordID, guest: Guest):
    return as_member(own_member(guest, guest.session(), member_id))


@router.post("/members", status_code=201, response_model=MutationResult[MemberOut])
def create_member(payload: GuestMemberInput, guest: Guest):
    ip, session, actions = begin_mutation(guest)
    member = DemoMember(session_key=session.token_hash, **member_fields(payload))
    guest.db.add(member)
    guest.db.flush()
    return finish_mutation(guest, ip, session, actions, as_member(member))


@router.put("/members/{member_id}", response_model=MutationResult[MemberOut])
def update_member(member_id: RecordID, payload: GuestMemberInput, guest: Guest):
    ip, session, actions = begin_mutation(guest)
    member = own_member(guest, session, member_id)
    for key, value in member_fields(payload).items():
        setattr(member, key, value)
    guest.db.flush()
    return finish_mutation(guest, ip, session, actions, as_member(member))


@router.get("/plans", response_model=list[PlanOut])
def plans(guest: Guest):
    guest.session()
    return list(PLANS.values())


@router.get("/trainers", response_model=list[TrainerOut])
def trainers(guest: Guest):
    counts = Counter(m.trainer_id for m in guest.db.scalars(member_query(guest.session())))
    return [trainer.model_copy(update={"member_count": counts[trainer.id]}) for trainer in TRAINERS.values()]


def checkin_query(session: DemoSession):
    return select(DemoCheckIn, DemoMember.full_name).join(DemoMember).where(DemoMember.session_key == session.token_hash)


@router.get("/checkins", response_model=list[CheckInOut])
def checkins(guest: Guest, limit: Annotated[int, Query(ge=1, le=200)] = 20):
    rows = guest.db.execute(checkin_query(guest.session()).order_by(DemoCheckIn.id.desc()).limit(limit))
    return [CheckInOut(id=c.id, member_id=c.member_id, checked_in_at=c.checked_in_at, member_name=name) for c, name in rows]


@router.post("/checkins", status_code=201, response_model=MutationResult[CheckInOut])
def create_checkin(payload: GuestCheckInInput, guest: Guest):
    ip, session, actions = begin_mutation(guest)
    member = own_member(guest, session, payload.member_id)
    if membership_state(member) not in ("ACTIVE", "EXPIRING_SOON"):
        raise HTTPException(400, "Check-in is only available for an active demo membership.")
    checkin = DemoCheckIn(member_id=member.id)
    guest.db.add(checkin)
    guest.db.flush()
    record = CheckInOut(id=checkin.id, member_id=member.id, checked_in_at=checkin.checked_in_at, member_name=member.full_name)
    return finish_mutation(guest, ip, session, actions, record)


@router.get("/dashboard/stats", response_model=DashboardStats)
def stats(guest: Guest):
    session = guest.session()
    members = list(guest.db.scalars(member_query(session)))
    states = Counter(membership_state(member) for member in members)
    plan_counts = Counter(m.plan_id for m in members)
    today = datetime.combine(date.today(), time.min, tzinfo=timezone.utc)
    checkins_today = guest.db.execute(checkin_query(session).where(DemoCheckIn.checked_in_at >= today)).all()
    return DashboardStats(
        total_members=len(members), active_members=states["ACTIVE"] + states["EXPIRING_SOON"],
        expiring_soon=states["EXPIRING_SOON"], expired_members=states["EXPIRED"], frozen_members=states["FROZEN"],
        checkins_today=len(checkins_today), trainers=len(TRAINERS), plans=len(PLANS),
        monthly_revenue=sum(PLANS[m.plan_id].price // PLANS[m.plan_id].duration_months
                            for m in members if membership_state(m) in ("ACTIVE", "EXPIRING_SOON")),
        plan_breakdown=[{"plan": plan.name, "members": plan_counts[plan.id]} for plan in PLANS.values()],
    )
