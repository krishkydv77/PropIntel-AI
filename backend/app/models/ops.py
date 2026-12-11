from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimeMixin


def org_fk():
    return mapped_column(ForeignKey("organizations.id"), index=True)


class ReviewTask(Base, IdMixin, TimeMixin):
    __tablename__ = "review_tasks"
    org_id: Mapped[str] = org_fk()
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    task_type: Mapped[str] = mapped_column(String(30), default="general")  # conflict|match|extraction|general|mcp
    resource_type: Mapped[str] = mapped_column(String(40), default="")
    resource_id: Mapped[str] = mapped_column(String(40), default="")
    assignee_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open")  # pending_approval|open|in_progress|done|cancelled
    priority: Mapped[str] = mapped_column(String(10), default="medium")
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    escalated: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Comment(Base, IdMixin, TimeMixin):
    __tablename__ = "comments"
    org_id: Mapped[str] = org_fk()
    resource_type: Mapped[str] = mapped_column(String(30))  # task|conflict
    resource_id: Mapped[str] = mapped_column(String(32), index=True)
    author_id: Mapped[str] = mapped_column(String(32))
    body: Mapped[str] = mapped_column(Text)


class ApprovalRequest(Base, IdMixin, TimeMixin):
    __tablename__ = "approval_requests"
    org_id: Mapped[str] = org_fk()
    kind: Mapped[str] = mapped_column(String(40))  # conflict_resolution|merge|deletion|agent_merge_proposals|mcp_write
    resource_type: Mapped[str] = mapped_column(String(40), default="")
    resource_id: Mapped[str] = mapped_column(String(40), default="")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|approved|rejected
    requested_by: Mapped[str] = mapped_column(String(32))
    decided_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class Notification(Base, IdMixin, TimeMixin):
    __tablename__ = "notifications"
    org_id: Mapped[str] = org_fk()
    user_id: Mapped[str] = mapped_column(String(32), index=True)
    message: Mapped[str] = mapped_column(String(500))
    link: Mapped[str] = mapped_column(String(200), default="")
    read: Mapped[bool] = mapped_column(Boolean, default=False)


class AgentRun(Base, IdMixin, TimeMixin):
    __tablename__ = "agent_runs"
    org_id: Mapped[str] = org_fk()
    user_id: Mapped[str] = mapped_column(String(32))
    agent: Mapped[str] = mapped_column(String(40))
    thread_id: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(24), default="running")  # running|awaiting_approval|completed|failed|rejected
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    failed_node: Mapped[str | None] = mapped_column(String(60), nullable=True)
    approval_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AgentStep(Base, IdMixin, TimeMixin):
    """Execution history + telemetry (one row per node attempt)."""
    __tablename__ = "agent_steps"
    org_id: Mapped[str] = org_fk()
    run_id: Mapped[str] = mapped_column(ForeignKey("agent_runs.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    node: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20))  # ok|error|retry|waiting
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    duration_ms: Mapped[float] = mapped_column(Float, default=0)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)


class AgentCheckpoint(Base, IdMixin, TimeMixin):
    """Persistent LangGraph state snapshot after every node."""
    __tablename__ = "agent_checkpoints"
    __table_args__ = (UniqueConstraint("run_id", "seq", name="uq_ckpt"),)
    org_id: Mapped[str] = org_fk()
    run_id: Mapped[str] = mapped_column(ForeignKey("agent_runs.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    node: Mapped[str] = mapped_column(String(60))
    state: Mapped[dict] = mapped_column(JSON, default=dict)


class UsageCounter(Base, IdMixin, TimeMixin):
    __tablename__ = "usage_counters"
    __table_args__ = (UniqueConstraint("org_id", "metric", "period", name="uq_usage"),)
    org_id: Mapped[str] = org_fk()
    metric: Mapped[str] = mapped_column(String(30))  # api_calls|ai_tokens|documents|storage_bytes|imports
    period: Mapped[str] = mapped_column(String(7))  # YYYY-MM  (storage_bytes uses 'total')
    value: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), default=0)


class Plan(Base, IdMixin, TimeMixin):
    __tablename__ = "plans"
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    price_monthly: Mapped[float] = mapped_column(Float, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    limits: Mapped[dict] = mapped_column(JSON, default=dict)
    overage_per_1k_tokens: Mapped[float] = mapped_column(Float, default=0)
    is_custom: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Subscription(Base, IdMixin, TimeMixin):
    __tablename__ = "subscriptions"
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), unique=True)
    plan_code: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="trialing")  # trialing|active|past_due|cancelled|expired
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    period_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    custom_limits: Mapped[dict] = mapped_column(JSON, default=dict)
    gateway_customer_id: Mapped[str | None] = mapped_column(String(80), nullable=True)


class Invoice(Base, IdMixin, TimeMixin):
    __tablename__ = "invoices"
    org_id: Mapped[str] = org_fk()
    number: Mapped[str] = mapped_column(String(40), unique=True)
    amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    status: Mapped[str] = mapped_column(String(20), default="open")  # open|paid|failed|void
    period_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    lines: Mapped[list] = mapped_column(JSON, default=list)
    gateway_order_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    gateway_payment_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)


class WebhookEvent(Base, IdMixin, TimeMixin):
    __tablename__ = "webhook_events"
    event_id: Mapped[str] = mapped_column(String(100), unique=True)
    gateway: Mapped[str] = mapped_column(String(20))
    event_type: Mapped[str] = mapped_column(String(60))
    processed: Mapped[bool] = mapped_column(Boolean, default=False)
    result: Mapped[str | None] = mapped_column(String(200), nullable=True)


class AIConversation(Base, IdMixin, TimeMixin):
    __tablename__ = "ai_conversations"
    org_id: Mapped[str] = org_fk()
    user_id: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(200), default="")


class AIMessage(Base, IdMixin, TimeMixin):
    __tablename__ = "ai_messages"
    org_id: Mapped[str] = org_fk()
    conversation_id: Mapped[str] = mapped_column(ForeignKey("ai_conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(12))
    content: Mapped[str] = mapped_column(Text)
    citations: Mapped[list] = mapped_column(JSON, default=list)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class Report(Base, IdMixin, TimeMixin):
    __tablename__ = "reports"
    org_id: Mapped[str] = org_fk()
    kind: Mapped[str] = mapped_column(String(40))
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    content: Mapped[dict] = mapped_column(JSON, default=dict)


class DeletionRequest(Base, IdMixin, TimeMixin):
    __tablename__ = "deletion_requests"
    org_id: Mapped[str] = org_fk()
    target_type: Mapped[str] = mapped_column(String(30))  # document|import|property
    target_id: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(20), default="pending_approval")  # pending_approval|executed|rejected
    requested_by: Mapped[str] = mapped_column(String(32))
    approval_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reason: Mapped[str] = mapped_column(String(500), default="")
