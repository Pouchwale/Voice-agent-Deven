"""SQLAlchemy models. Mirrored 1:1 in frontend/prisma/schema.prisma."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, Date, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base, JSONText, UTCDateTime, utcnow

# Lead pipeline values
LEAD_STATUSES = ("new", "queued", "calling", "called", "failed", "dnc")
INTERESTS = ("unknown", "cold", "warm", "hot")
# Kanban board columns (derived from interest + attempts, see schemas.lead_stage)
STAGES = ("new", "no_answer", "cold", "warm", "hot")
CALL_STATUSES = (
    "queued", "initiated", "ringing", "in_progress", "completed",
    "no_answer", "busy", "failed", "canceled",
)
ACTIVE_CALL_STATUSES = ("queued", "initiated", "ringing", "in_progress")


class Lead(Base):
    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    company: Mapped[str | None] = mapped_column(String(200), nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)
    interest: Mapped[str] = mapped_column(String(20), default="unknown", index=True)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_called_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)
    last_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    extra: Mapped[Any] = mapped_column(JSONText, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    # consent to be called (audit T-12): where it came from and when; checked only while Settings require_consent is on
    consent_source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    consent_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # a team member's own number, used for test calls (roadmap H-A): left out of the dashboard, PDF and CSVs, and so
    # are its calls. NULL on rows from before the column (read as "not a test"; main._migrate fills in False).
    is_test: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=False)
    # when a person last set the interest (the edit form or the lead board): the scoring of a call that began before
    # that never overwrites it (roadmap H-A, R7)
    interest_set_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    calls: Mapped[list["Call"]] = relationship(back_populates="lead", order_by="desc(Call.id)")


class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft|running|paused|completed
    concurrency: Mapped[int] = mapped_column(Integer, default=2)
    max_attempts: Mapped[int] = mapped_column(Integer, default=4)  # the team: 4 tries per number (2026-11-30)
    retry_delay_min: Mapped[int] = mapped_column(Integer, default=30)
    respect_call_window: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    items: Mapped[list["CampaignLead"]] = relationship(back_populates="campaign", cascade="all, delete-orphan")


class CampaignLead(Base):
    __tablename__ = "campaign_leads"
    __table_args__ = (
        UniqueConstraint("campaign_id", "lead_id", name="uq_campaign_lead"),
        Index("ix_campaign_leads_campaign_status", "campaign_id", "status"),
        Index("ix_campaign_leads_last_call_uuid", "last_call_uuid"),
        Index("ix_campaign_leads_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"))
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|dialing|done|failed|skipped
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_call_uuid: Mapped[str | None] = mapped_column(String(40), nullable=True)
    skip_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)  # why it was skipped: dnc, no_consent, ...

    campaign: Mapped[Campaign] = relationship(back_populates="items")
    lead: Mapped[Lead] = relationship()


class Call(Base):
    __tablename__ = "calls"
    __table_args__ = (
        Index("ix_calls_created", "created_at"),
        # At most ONE live PHONE call per lead, enforced by SQLite itself (no double-dial race). Browser
        # test calls are excluded so a test run never blocks a real customer call (or vice versa).
        # Also (re)created by main._migrate for databases that existed before this index.
        Index("uq_calls_active_lead", "lead_id", unique=True,
              sqlite_where=text("lead_id IS NOT NULL AND channel = 'phone' "
                                "AND status IN ('queued','initiated','ringing','in_progress')")),
        # One row per provider inbound call: answer-webhook retries can never create a second row.
        Index("uq_calls_inbound_provider", "provider_call_id", unique=True,
              sqlite_where=text("direction = 'inbound' AND provider_call_id IS NOT NULL AND provider_call_id <> ''")),
        Index("ix_calls_direction", "direction", "id"),
        Index("ix_calls_from_number", "from_number"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    provider_call_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    lead_id: Mapped[int | None] = mapped_column(ForeignKey("leads.id", ondelete="SET NULL"), nullable=True, index=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True, index=True)
    channel: Mapped[str] = mapped_column(String(16), default="phone")  # phone|browser
    direction: Mapped[str] = mapped_column(String(16), default="outbound")  # outbound|inbound
    # inbound only: returning (spoke with us before) | known (lead existed, never spoke) | new (lead created by
    # this call) | international (foreign number, no lead) | anonymous (hidden / unusable number)
    caller_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    end_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    from_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    recording_path: Mapped[str | None] = mapped_column(String(300), nullable=True)
    recording_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # --- post-call analysis ---
    analysis_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|done|failed|skipped
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    interest: Mapped[str] = mapped_column(String(20), default="unknown", index=True)
    qualified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    sentiment: Mapped[str | None] = mapped_column(String(20), nullable=True)
    next_action: Mapped[str | None] = mapped_column(Text, nullable=True)
    callback_time: Mapped[str | None] = mapped_column(String(120), nullable=True)
    qualification: Mapped[Any] = mapped_column(JSONText, nullable=True)
    key_points: Mapped[Any] = mapped_column(JSONText, nullable=True)
    objections: Mapped[Any] = mapped_column(JSONText, nullable=True)
    metrics: Mapped[Any] = mapped_column(JSONText, nullable=True)
    # Which versions made this call (roadmap H-C, services/stamp.py): the settings revision read with the settings when
    # it was dialled, the release and its content hash, the AI, speech and voice models, the caller-memory switch and
    # the prompt's hash; then the scoring's rules version, with every earlier score kept.
    stamp: Mapped[Any] = mapped_column(JSONText, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # a team test call (roadmap H-A), marked on its own: a call whose lead is a test lead counts as one without it
    # (services/reporting.test_call). NULL on rows from before the column, read as "not a test".
    is_test: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=False)

    lead: Mapped[Lead | None] = relationship(back_populates="calls")
    turns: Mapped[list["TranscriptTurn"]] = relationship(
        back_populates="call", order_by="TranscriptTurn.id", cascade="all, delete-orphan"
    )


class TranscriptTurn(Base):
    __tablename__ = "transcript_turns"
    __table_args__ = (Index("ix_turns_call", "call_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(10))  # agent|user|system
    text: Mapped[str] = mapped_column(Text)
    offset_ms: Mapped[int] = mapped_column(Integer, default=0)  # ms since call start
    interrupted: Mapped[bool] = mapped_column(Boolean, default=False)
    # agent: speech recognition's end of speech -> first audio sent (the old measure, kept for older calls)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # agent: the customer's voice ended -> her answer starts playing (what they wait; cut-off replies included)
    heard_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # roadmap D1: the customer line (message id, 1 = their first) a customer row is, or an agent row answers
    line_n: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    call: Mapped[Call] = relationship(back_populates="turns")


class AgentSettings(Base):
    """Single-row table (id=1) holding the agent's editable configuration."""

    __tablename__ = "agent_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    data: Mapped[Any] = mapped_column(JSONText)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class SettingsChange(Base):
    """One saved change of the agent settings (Settings page, an approved review suggestion, an undo or a
    reset), with the old and new value of every setting it changed and the name of the person who made it.
    Kept forever (never deleted); any entry can be undone from the Settings page."""

    __tablename__ = "settings_changes"
    __table_args__ = (Index("ix_settings_changes_created", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    source: Mapped[str] = mapped_column(String(20), default="settings")  # settings|review|undo|reset|upgrade
    label: Mapped[str] = mapped_column(String(300), default="")
    changes: Mapped[Any] = mapped_column(JSONText)  # {key: {"old": value, "new": value}}
    ref_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # review suggestion / undone change id
    undone_by: Mapped[int | None] = mapped_column(Integer, nullable=True)  # the undo entry, once undone
    actor: Mapped[str | None] = mapped_column(String(80), nullable=True)  # the name given in the dashboard


class ActivityLog(Base):
    """One change a person made through the dashboard: who (the name they gave), when, what, and where it
    applies the old and new values. Append-only: an entry is never edited and never deleted.
    Written by services/audit.py (settings changes add theirs in the same transaction as the change)."""

    __tablename__ = "activity_log"
    __table_args__ = (Index("ix_activity_log_created", "created_at"), Index("ix_activity_log_area", "area", "id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    actor: Mapped[str] = mapped_column(String(80), default="")  # "" = no name was given
    area: Mapped[str] = mapped_column(String(20), default="other")  # settings|leads|campaigns|calls|inbound|review|other
    action: Mapped[str] = mapped_column(String(40), default="")  # e.g. lead.update, campaign.start, settings.save
    summary: Mapped[str] = mapped_column(String(400), default="")
    target_type: Mapped[str | None] = mapped_column(String(20), nullable=True)  # lead|campaign|call|...
    target_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # {"changes": [{key,label,old,new}]} | {"data": {label: value}} | {"items": [...]} | {"change_id": n}
    details: Mapped[Any] = mapped_column(JSONText, nullable=True)


class ReviewRun(Base):
    """One run of the call-review agent over a batch of calls (automatic every N calls, or started by hand)."""

    __tablename__ = "review_runs"
    __table_args__ = (Index("ix_review_runs_created", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    trigger: Mapped[str] = mapped_column(String(10), default="auto")  # auto|manual
    status: Mapped[str] = mapped_column(String(10), default="running", index=True)  # running|done|failed
    stage: Mapped[str] = mapped_column(String(200), default="")  # progress, e.g. "Reviewing call 3 of 5"
    model: Mapped[str] = mapped_column(String(80), default="")
    call_count: Mapped[int] = mapped_column(Integer, default=0)
    report: Mapped[Any] = mapped_column(JSONText, nullable=True)  # summary, stats, patterns, team notes
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ReviewCallReport(Base):
    """The review agent's verdict on one call of a run: outcome, where (and why) the customer was lost,
    and the agent's mistakes, each backed by a verified quote and/or a timing fact from the recording."""

    __tablename__ = "review_call_reports"
    __table_args__ = (UniqueConstraint("run_id", "call_id", name="uq_review_call_reports_run_call"),
                      Index("ix_review_call_reports_call", "call_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("review_runs.id", ondelete="CASCADE"))
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"))
    evidence: Mapped[Any] = mapped_column(JSONText, nullable=True)  # timing analysis + numbered transcript
    evaluation: Mapped[Any] = mapped_column(JSONText, nullable=True)  # the validated verdict
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ReviewSuggestion(Base):
    """A change the review agent proposes to one setting. Nothing is applied until a person approves it."""

    __tablename__ = "review_suggestions"
    __table_args__ = (Index("ix_review_suggestions_status", "status", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("review_runs.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    field: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(300), default="")
    rationale: Mapped[str] = mapped_column(Text, default="")
    expected_effect: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[Any] = mapped_column(JSONText, nullable=True)  # [{call_uuid, turn, quote, timing}]
    base_value: Mapped[Any] = mapped_column(JSONText, nullable=True)  # the setting when it was proposed
    proposed_value: Mapped[Any] = mapped_column(JSONText, nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|approved|rejected|superseded
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    applied_value: Mapped[Any] = mapped_column(JSONText, nullable=True)  # what was saved (may be edited)
    change_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # the settings history entry


class ReviewRejection(Base):
    """A change the team rejected, kept for good (roadmap G1): the same change is never suggested again. No foreign
    key: deleting a review run (which takes its suggestions with it) can't take this away."""

    __tablename__ = "review_rejections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    field: Mapped[str] = mapped_column(String(60), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64))  # review.agent.change_fingerprint: what it added / removed
    suggestion_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(300), default="")


class Alert(Base):
    """A message sent to the team about something that needs a person (services/alerts.py), kept for the record:
    what, when, through which channels, and whether it arrived."""

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    kind: Mapped[str] = mapped_column(String(40))               # openai_down, sarvam_down, campaign_paused, ...
    severity: Mapped[str] = mapped_column(String(10), default="error")  # error | warning | info
    text: Mapped[str] = mapped_column(Text)
    channels: Mapped[str] = mapped_column(String(60), default="")  # the channels tried, e.g. "email,webhook"
    delivered: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)  # why a channel failed, or no channel set


class AiUsage(Base):
    """One paid AI request (roadmap F1): what it was for, its tokens and what it cost, failed and stopped ones too. A
    call's requests are written when the call ends; the others as soon as they are over (services/metering.py). No
    foreign keys: the record of what was spent outlives a deleted call or review run."""

    __tablename__ = "ai_usage"
    __table_args__ = (Index("ix_ai_usage_at", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)  # when the request was sent
    kind: Mapped[str] = mapped_column(String(30))  # reply, line_reader, ..., analysis, review, provider_check
    model: Mapped[str] = mapped_column(String(80), default="")
    status: Mapped[str] = mapped_column(String(10), default="ok")  # ok | failed | stopped (metering.STATUSES)
    error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None: OpenAI never said (stopped)
    cached_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ms: Mapped[int | None] = mapped_column(Integer, nullable=True)  # from sending to the answer (or the failure)
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)  # ai_prices on the day; None: no price
    call_uuid: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    review_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)


class Outcome(Base):
    """One sales result of a lead (roadmap H-B, services/outcomes.py), in an append-only ledger: a row is never changed
    or removed. A correction is a new row naming the one it replaces (corrects_id); a row goes only with its lead."""

    __tablename__ = "outcomes"
    __table_args__ = (Index("ix_outcomes_lead", "lead_id", "happened_on"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"))
    stage: Mapped[str] = mapped_column(String(20))  # outcomes.STAGES, or "withdrawn" (a correction only)
    happened_on: Mapped[date] = mapped_column(Date)  # the day it happened (India time), not the day it was entered
    value_inr: Mapped[int | None] = mapped_column(Integer, nullable=True)  # rupees: a quote, an order
    lost_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    entered_by: Mapped[str] = mapped_column(String(60))  # whoever entered it (typed in the form, or the sheet's "by")
    source: Mapped[str] = mapped_column(String(10), default="manual")  # manual | import
    corrects_id: Mapped[int | None] = mapped_column(ForeignKey("outcomes.id", ondelete="CASCADE"), nullable=True,
                                                    index=True)
    # the conversation it followed: the lead's newest phone call with the customer speaking, on or before its day
    # (that call's stamp, roadmap H-C, names the versions that made it)
    call_id: Mapped[int | None] = mapped_column(ForeignKey("calls.id", ondelete="SET NULL"), nullable=True, index=True)
    import_key: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)  # a sheet row's fingerprint
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class CallStateRecord(Base):
    """What a call knew when it ended (roadmap D1, services/call_state.py): its typed state, written once, in shadow.
    Additive: nothing reads it to decide anything yet."""

    __tablename__ = "call_states"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"), index=True)
    version: Mapped[str] = mapped_column(String(10), default="v1")
    data: Mapped[Any] = mapped_column(JSONText)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class DataRequest(Base):
    """A fact customers asked for that Heer's knowledge doesn't have, for management to supply (roadmap F3,
    services/review/data_requests.py). One row per fact, however many calls and reviews asked for it."""

    __tablename__ = "data_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(200), unique=True)  # the topic's meaning words, sorted (the dedupe key)
    topic: Mapped[str] = mapped_column(String(200))             # as the reviewer first named it
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)  # open | answered | dismissed
    asks: Mapped[int] = mapped_column(Integer, default=0)       # calls that asked for it (each call counted once)
    calls: Mapped[Any] = mapped_column(JSONText, default=list)  # those calls' uuids (the newest 50)
    examples: Mapped[Any] = mapped_column(JSONText, default=list)  # up to 5: {call_uuid, lead, quote, at, run_id}
    last_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(60), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ValidationSet(Base):
    """A frozen set of transcripts for checking the review agent (roadmap F4, services/review/validation.py): rehearsal
    calls copied as they were, planted-mistake transcripts and clean ones. Never used to tune the reviewer."""

    __tablename__ = "validation_sets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120))
    created_by: Mapped[str] = mapped_column(String(60), default="")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ValidationItem(Base):
    """One transcript of a validation set, frozen: its turns are a copy, so later edits to the call change nothing."""

    __tablename__ = "validation_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    set_id: Mapped[int] = mapped_column(ForeignKey("validation_sets.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)  # the order labellers see (shuffled, not by source)
    source: Mapped[str] = mapped_column(String(10))            # call | planted | clean
    call_uuid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    turns: Mapped[Any] = mapped_column(JSONText)               # [{role, text}] (agent | user)
    planted: Mapped[Any] = mapped_column(JSONText, default=list)  # planted mistakes [{turn: "T#", category}]: hidden


class ValidationLabel(Base):
    """One person's blind labels for one transcript: for each agent turn ("moment"), the mistakes they see (none =
    fine). Labellers never see the reviewer's findings or each other's labels."""

    __tablename__ = "validation_labels"
    __table_args__ = (UniqueConstraint("item_id", "labeller", name="uq_validation_label"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("validation_items.id", ondelete="CASCADE"), index=True)
    labeller: Mapped[str] = mapped_column(String(60))
    moments: Mapped[Any] = mapped_column(JSONText)  # {"T3": ["too_long"], "T5": []}
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ValidationRun(Base):
    """The review agent's judge run over a validation set (paid: started only by a person, after its estimate):
    primary, a re-run of the same model (test-retest), or a blind second model."""

    __tablename__ = "validation_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    set_id: Mapped[int] = mapped_column(ForeignKey("validation_sets.id", ondelete="CASCADE"), index=True)
    model: Mapped[str] = mapped_column(String(60))
    role: Mapped[str] = mapped_column(String(10), default="primary")  # primary | retest | second
    status: Mapped[str] = mapped_column(String(10), default="running")  # running | done | failed
    started_by: Mapped[str] = mapped_column(String(60), default="")
    results: Mapped[Any] = mapped_column(JSONText, default=dict)  # {item id: [{turn, category, severity, cause}]}
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class FindingFeedback(Base):
    """A person's agree / disagree on one finding of a review (roadmap F4): the live check on the reviewer."""

    __tablename__ = "finding_feedback"
    __table_args__ = (UniqueConstraint("report_id", "turn", "category", "by", name="uq_finding_feedback"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("review_call_reports.id", ondelete="CASCADE"), index=True)
    turn: Mapped[str] = mapped_column(String(10))
    category: Mapped[str] = mapped_column(String(40))
    verdict: Mapped[str] = mapped_column(String(10))  # agree | disagree
    by: Mapped[str] = mapped_column(String(60))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ChangeProposal(Base):
    """A change to what Heer is told, on its governed path (roadmap G2, services/review/proposals.py): drafted from a
    finding, a review suggestion, feedback on a call or a data answer; free checks; a named approver (two for a fact);
    the paid gate (or an override with a reason); applied with history and undo. Lessons and code tickets are never
    applied by the system."""

    __tablename__ = "change_proposals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(20))             # finding | suggestion | call_feedback | data_answer
    source_ref: Mapped[Any] = mapped_column(JSONText, default=dict)
    target_kind: Mapped[str] = mapped_column(String(20))        # setting | kb_section | lesson | code_ticket
    target_key: Mapped[str] = mapped_column(String(60), default="")
    title: Mapped[str] = mapped_column(String(300), default="")
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_value: Mapped[Any] = mapped_column(JSONText, nullable=True)
    proposed_value: Mapped[Any] = mapped_column(JSONText, nullable=True)
    case: Mapped[Any] = mapped_column(JSONText, nullable=True)   # the regression case {history, line, must, must_not}
    drafted_by: Mapped[str] = mapped_column(String(60), default="")
    status: Mapped[str] = mapped_column(String(12), default="draft", index=True)
    checks: Mapped[Any] = mapped_column(JSONText, nullable=True)
    gate: Mapped[Any] = mapped_column(JSONText, nullable=True)
    approvals: Mapped[Any] = mapped_column(JSONText, default=list)
    change_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # the settings history entry it made
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

class TeamLabel(Base):
    """One person's label for one item (SUPER wave 3, W3-2.1, services/labels.py): a customer line's real words or what
    it asks / tells / pushes back on, a call's right lead priority and real outcome, or an STT bench line's real words.
    Append-only: a save is a new row; a person's newest row for an item is their label; another person's rows are never
    changed. The frozen evaluation sets are built from these (tools/eval_labels.py freeze)."""

    __tablename__ = "team_labels"
    __table_args__ = (Index("ix_team_labels_item", "kind", "item", "labeller"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(12))        # transcript | reading | lead | stt
    item: Mapped[str] = mapped_column(String(40))        # turn:<id> | call:<id> | stt:<n>
    call_id: Mapped[int | None] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"), nullable=True, index=True)
    turn_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    labeller: Mapped[str] = mapped_column(String(60))
    data: Mapped[Any] = mapped_column(JSONText)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
