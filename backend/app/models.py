from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, JSON, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class Record:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Record, Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('customer', 'staff', 'admin')", name="ck_users_role"),)

    login_name: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(16))
    is_active: Mapped[bool] = mapped_column(default=True)


class Product(Record, Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("price_cents >= 0 AND stock_qty >= 0", name="ck_products_values"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_products_status"),
    )

    sku: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(150))
    category: Mapped[str] = mapped_column(String(64))
    brand: Mapped[str | None] = mapped_column(String(80))
    attributes_json: Mapped[dict] = mapped_column(JSON, default=dict)
    price_cents: Mapped[int]
    stock_qty: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Order(Record, Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("total_cents >= 0", name="ck_orders_total"),
        CheckConstraint("status IN ('processing', 'shipped', 'delivered', 'cancelled')", name="ck_orders_status"),
        Index("ix_orders_customer_placed", "customer_id", "placed_at"),
    )

    order_no: Mapped[str] = mapped_column(String(40), unique=True)
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(16))
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    total_cents: Mapped[int]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    customer: Mapped[User] = relationship()
    items: Mapped[list["OrderItem"]] = relationship(order_by="OrderItem.sku_snapshot")
    shipment: Mapped["Shipment | None"] = relationship()


class OrderItem(Record, Base):
    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0 AND unit_price_cents >= 0", name="ck_order_items_values"),
    )

    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    product_id: Mapped[UUID] = mapped_column(ForeignKey("products.id"))
    sku_snapshot: Mapped[str] = mapped_column(String(40))
    name_snapshot: Mapped[str] = mapped_column(String(150))
    quantity: Mapped[int]
    unit_price_cents: Mapped[int]


class Shipment(Record, Base):
    __tablename__ = "shipments"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'in_transit', 'delivered', 'exception')", name="ck_shipments_status"),
    )

    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"), unique=True)
    carrier: Mapped[str] = mapped_column(String(100))
    tracking_no: Mapped[str] = mapped_column(String(60), unique=True)
    status: Mapped[str] = mapped_column(String(16))
    last_location: Mapped[str | None] = mapped_column(String(150))
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    eta_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(30))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Article(Record, Base):
    __tablename__ = "kb_articles"

    article_key: Mapped[str] = mapped_column(String(80), unique=True)
    topic: Mapped[str] = mapped_column(String(24), index=True)


live_version = text("status = 'published' AND effective_to IS NULL")


class ArticleVersion(Record, Base):
    __tablename__ = "kb_article_versions"
    __table_args__ = (
        UniqueConstraint("article_id", "version_no", name="uq_kb_article_version"),
        CheckConstraint("version_no > 0", name="ck_kb_version_number"),
        CheckConstraint(
            "(status = 'draft' AND published_at IS NULL AND effective_from IS NULL AND effective_to IS NULL) "
            "OR (status = 'published' AND published_at IS NOT NULL AND effective_from IS NOT NULL "
            "AND (effective_to IS NULL OR effective_to > effective_from))",
            name="ck_kb_version_lifecycle",
        ),
        Index("uq_kb_current_version", "article_id", unique=True, postgresql_where=live_version, sqlite_where=live_version),
    )

    article_id: Mapped[UUID] = mapped_column(ForeignKey("kb_articles.id"))
    version_no: Mapped[int]
    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(Text)
    aliases_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    scope_json: Mapped[dict] = mapped_column(JSON, default=dict)
    return_rule_json: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    status: Mapped[str] = mapped_column(String(16), default="draft")
    editor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Conversation(Record, Base):
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_customer_activity", "customer_id", "last_message_at"),)

    customer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(80), default="新对话")
    context_json: Mapped[dict] = mapped_column(JSON, default=dict)
    next_message_seq: Mapped[int] = mapped_column(default=1)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ImageAttachment(Record, Base):
    __tablename__ = "image_attachments"
    __table_args__ = (UniqueConstraint("conversation_id", "content_hash", name="uq_conversation_image_hash"),)

    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id"))
    content_hash: Mapped[str] = mapped_column(String(64))
    content: Mapped[bytes]
    width: Mapped[int]
    height: Mapped[int]


active_chat_turn = text("status IN ('queued', 'running')")


class ChatTurn(Record, Base):
    __tablename__ = "chat_turns"
    __table_args__ = (
        UniqueConstraint("conversation_id", "client_message_id", name="uq_turn_client_message"),
        CheckConstraint("status IN ('queued', 'running', 'completed', 'failed')", name="ck_chat_turn_status"),
        Index("uq_conversation_active_turn", "conversation_id", unique=True,
              postgresql_where=active_chat_turn, sqlite_where=active_chat_turn),
        Index("ix_chat_turn_queue", "status", "created_at"),
        Index("ix_chat_turn_lease", "status", "lease_until"),
    )

    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id"))
    client_message_id: Mapped[UUID]
    input_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    attempt_no: Mapped[int] = mapped_column(default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(32))


class Message(Record, Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "seq", name="uq_conversation_message_seq"),
        UniqueConstraint("turn_id", "role", name="uq_turn_message_role"),
        CheckConstraint("role IN ('customer', 'assistant', 'staff')", name="ck_message_role"),
    )

    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id"))
    seq: Mapped[int]
    turn_id: Mapped[UUID | None] = mapped_column(ForeignKey("chat_turns.id"))
    ticket_id: Mapped[UUID | None] = mapped_column(ForeignKey("tickets.id", name="fk_messages_ticket"), index=True)
    attachment_id: Mapped[UUID | None] = mapped_column(ForeignKey("image_attachments.id", name="fk_messages_attachment"))
    sender_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)


open_ticket = text("status IN ('pending', 'in_progress')")


class Ticket(Record, Base):
    __tablename__ = "tickets"
    __table_args__ = (
        CheckConstraint("kind IN ('general', 'after_sale', 'logistics')", name="ck_ticket_kind"),
        CheckConstraint("status IN ('pending', 'in_progress', 'resolved')", name="ck_ticket_status"),
        CheckConstraint("version > 0", name="ck_ticket_version"),
        Index("uq_ticket_open_case", "case_key", unique=True, postgresql_where=open_ticket, sqlite_where=open_ticket),
        Index("ix_ticket_queue", "status", "kind", "created_at"),
        Index("ix_ticket_customer", "customer_id", "ticket_no"),
        Index("ix_ticket_assignee", "assignee_id", "status"),
    )

    ticket_no: Mapped[str] = mapped_column(String(40), unique=True)
    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id"))
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    order_id: Mapped[UUID | None] = mapped_column(ForeignKey("orders.id"))
    source_turn_id: Mapped[UUID] = mapped_column(ForeignKey("chat_turns.id"), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    case_key: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    assignee_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    summary: Mapped[str] = mapped_column(Text)
    evidence_refs_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    version: Mapped[int] = mapped_column(default=1)
    resolution: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    order: Mapped[Order | None] = relationship()


reply_request = text("request_id IS NOT NULL")


class TicketEvent(Record, Base):
    __tablename__ = "ticket_events"
    __table_args__ = (
        CheckConstraint("event_type IN ('created', 'reused', 'assigned', 'replied', 'resolved')", name="ck_ticket_event_type"),
        Index("ix_ticket_events_time", "ticket_id", "created_at"),
        Index("uq_ticket_reply_request", "ticket_id", "actor_user_id", "request_id", unique=True,
              postgresql_where=reply_request, sqlite_where=reply_request),
    )

    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("tickets.id"))
    event_type: Mapped[str] = mapped_column(String(16))
    actor_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    old_status: Mapped[str | None] = mapped_column(String(16))
    new_status: Mapped[str | None] = mapped_column(String(16))
    message_id: Mapped[UUID | None] = mapped_column(ForeignKey("messages.id"))
    request_id: Mapped[UUID | None]
    details_json: Mapped[dict] = mapped_column(JSON, default=dict)
