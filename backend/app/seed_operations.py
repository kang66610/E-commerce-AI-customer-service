from datetime import UTC, datetime, time, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import random
from uuid import uuid4

import click
from flask.cli import with_appcontext
from PIL import Image, ImageDraw
from sqlalchemy import select, text

from .analytics import SHOP_TZ
from .chat.images import normalize_image
from .chat.storage import append_message
from .db import get_db
from .knowledge import evidence_reference
from .models import (Article, ArticleVersion, ChatTurn, Conversation, ImageAttachment, Order, OrderItem, Product,
                     ReturnCase, ReturnEvent, RETURN_STATES, Shipment, SupportEvaluation, Ticket, TicketEvent, User)
from .orders import serialize_shipment
from .returns import RETURN_LABELS
from .tickets.service import response_deadline, ticket_block


SCENARIOS = ("product", "tracking", "policy", "multi_intent", "handoff", "failure_recovery", "access_control", "image")
RETURN_PATH = ("requested", "approved", "return_shipped", "inspected", "refund_approved", "refund_pending", "refunded")
LOCATIONS = ("杭州集运中心", "上海分拨中心", "苏州配送站", "深圳转运中心", "广州末端网点", "南京配送站")


def keyboard_photo():
    path = Path(__file__).resolve().parents[2] / ".runtime" / "vision-samples" / "keyboard.jpg"
    if path.is_file():
        return normalize_image(path.read_bytes())
    image = Image.new("RGB", (560, 290), "#e1e7ec")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((34, 52, 526, 240), 20, fill="#253248")
    for row in range(5):
        for column in range(14):
            x, y = 51 + column * 33, 70 + row * 32
            draw.rounded_rectangle((x, y, x + 28, y + 25), 4, fill="#a9bacf" if column else "#70a7d6")
    draw.rounded_rectangle((187, 198, 365, 223), 4, fill="#e8eff6")
    output = BytesIO()
    image.save(output, format="PNG")
    return normalize_image(output.getvalue())


def seed_articles(db, editor, now):
    entries = (
        ("ops-delivery-weekend", "delivery", "周末配送和自提", "周末正常配送。自提时段以网点开放时间为准。", ["周末配送", "自提时间"]),
        ("ops-combo-offers", "promotion", "外设组合优惠", "指定键盘与配件套装享受组合优惠，以订单实付记录为准。", ["外设组合优惠", "键盘套装"]),
        ("ops-return-packaging", "return", "寄回商品如何打包", "请保留原包装、配件及附件，并在工单内填写寄回运单。", ["退货打包", "包装要求"]),
        ("ops-account-receipts", "account", "查看订单凭证", "打开我的订单，可核对所购商品、实付和优惠金额。", ["订单凭证", "购买记录"]),
        ("ops-catalog-stock", "general", "在售商品库存说明", "库存以商品详情页显示为准。部分规格会分批补货。", ["库存说明", "规格补货"]),
    )
    for key, topic, title, body, aliases in entries:
        if db.scalar(select(Article.id).where(Article.article_key == key)):
            continue
        article = Article(article_key=key, topic=topic, created_at=now - timedelta(days=32))
        db.add(article)
        db.flush()
        effective = now - timedelta(days=31)
        db.add(ArticleVersion(article_id=article.id, version_no=1, editor_id=editor.id, title=title, body=body,
                              aliases_json=aliases, status="published", effective_from=effective,
                              published_at=effective, created_at=effective))
        db.add(ArticleVersion(article_id=article.id, version_no=2, editor_id=editor.id, title=title, body=body,
                              aliases_json=aliases, status="draft", created_at=now - timedelta(days=2)))


def order_fixture(index, now, rng, customers, catalog):
    offset = rng.randrange(29) if index > 18 else (index * 5) % 25 + 1
    day = now.astimezone(SHOP_TZ).date() - timedelta(days=offset)
    placed = min(datetime.combine(day, time(rng.randrange(8, 22), rng.randrange(60)), SHOP_TZ).astimezone(UTC),
                 now - timedelta(hours=6))
    state = rng.choices(("processing", "shipped", "delivered", "cancelled"), (13, 26, 56, 5))[0]
    if index <= 18:
        state = "delivered"
    order = Order(order_no=f"ORDOPS{index:03d}", customer_id=customers[index % len(customers)].id,
                  placed_at=placed, created_at=placed, updated_at=placed, status=state, total_cents=0)
    for product in rng.sample(catalog, rng.choice((1, 1, 2, 2, 3))):
        order.items.append(OrderItem(product_id=product.id, sku_snapshot=product.sku, name_snapshot=product.name,
                                    category_snapshot=product.category, quantity=rng.choice((1, 1, 2)),
                                    unit_price_cents=product.price_cents, created_at=placed))
    order.total_cents = sum(item.unit_price_cents * item.quantity for item in order.items)
    if state != "cancelled":
        order.discount_cents = min(order.total_cents // 10, rng.choice((0, 1000, 2000, 3000)))
        order.paid_cents = order.total_cents - order.discount_cents
        order.payment_verified_at = placed + timedelta(minutes=1)
    mapping = {"processing": "pending", "shipped": ("exception" if index % 5 == 0 else "in_transit"),
               "delivered": "delivered"}
    if status := mapping.get(state):
        if status != "pending" or index % 2 == 0:
            scanned = placed + timedelta(hours=4 if status == "delivered" else 2)
            location = LOCATIONS[index % len(LOCATIONS)]
            order.shipment = Shipment(carrier=("顺丰速运", "中通快递", "京东物流")[index % 3],
                                      tracking_no=f"QJOPS{index:08d}", status=status, source="simulated",
                                      last_location=location, last_event_at=scanned, created_at=placed,
                                      delivered_at=scanned if status == "delivered" else None,
                                      eta_at=scanned + timedelta(days=2) if status == "in_transit" else None,
                                      synced_at=max(scanned, now - timedelta(minutes=rng.randrange(20, 360))),
                                      timeline_json=[{"at": scanned.isoformat(), "status": status, "location": location}])
    return order


def response_fixture(scenario, order, item, ref):
    product = {"type": "product", "sku": item.sku_snapshot, "name": item.name_snapshot,
               "category": item.category_snapshot, "price_cents": item.unit_price_cents, "in_stock": True}
    if scenario in {"product", "image"}:
        return "推荐同品类在售商品。", [product], [], ["product"]
    if scenario == "policy":
        return "签收后 7 天内可查询退货资格，请保留商品及包装。", [], [ref], ["faq"]
    shipment = serialize_shipment(order.shipment)
    if scenario in {"tracking", "multi_intent"}:
        blocks = [{"type": "tracking", "order_no": order.order_no, **shipment}] if shipment else []
        return ("已查询订单运单和商品目录。" if scenario == "multi_intent" else
                ("已查询到订单物流。" if shipment else "订单暂无运单。"),
                blocks + ([product] if scenario == "multi_intent" else []), [],
                ["order_tracking", "product"] if scenario == "multi_intent" else ["order_tracking"])
    if scenario == "after_sale":
        return "已提交退货申请，可在工单中查看进度。", [], [ref], ["return_policy", "return_request"]
    if scenario == "handoff":
        return "已为你转人工客服。", [], [], ["human_handoff"]
    if scenario == "failure_recovery":
        return "已恢复查询，请检查订单的最新状态。", [], [], ["order_tracking"]
    return "没有查到该订单，请核对订单号和下单账户。", [], [], ["order_tracking"]


def seed_return(db, ticket, item, state, at, operator):
    branch = RETURN_PATH[:RETURN_PATH.index(state) + 1] if state in RETURN_PATH else {
        "rejected": ("requested", "rejected"),
        "refund_failed": (*RETURN_PATH[:-1], "refund_failed"),
    }[state]
    case = ReturnCase(ticket=ticket, order_item_id=item.id, status=state, created_at=at,
                      updated_at=at + timedelta(minutes=5 * (len(branch) - 1)), version=len(branch),
                      tracking_no=f"RET{ticket.ticket_no[-6:]}" if "return_shipped" in branch else None,
                      amount_cents=min(item.unit_price_cents, 9900) if "refund_approved" in branch else None)
    db.add(case)
    db.flush()
    for offset, step in enumerate(branch[1:], start=1):
        db.add(ReturnEvent(case_id=case.id, request_id=uuid4(), actor_id=ticket.customer_id if step == "return_shipped" else operator.id,
                           input_hash=sha256(f"{case.id}:{step}".encode()).hexdigest(), status=step,
                           created_at=at + timedelta(minutes=5 * offset),
                           details_json={"action": step, "previous": branch[offset - 1], "origin": "seeded"}))
    return case


def seed_turn(db, index, order, now, rng, operator, photo, ref, keyboard):
    scenario = "after_sale" if index <= 18 else SCENARIOS[(index - 19) % len(SCENARIOS)]
    return_state = RETURN_STATES[(index - 1) % len(RETURN_STATES)] if scenario == "after_sale" else None
    at = min(order.placed_at + timedelta(hours=5), now - timedelta(minutes=90))
    item = order.items[0]
    request_text = {
        "product": f"推荐一款{item.category_snapshot}", "tracking": f"查一下 {order.order_no} 的物流",
        "policy": "签收后怎么退货？", "multi_intent": f"查 {order.order_no} 物流，顺便推荐同类商品",
        "after_sale": f"帮我给 {order.order_no} 的 {item.sku_snapshot} 申请退货",
        "handoff": "需要人工客服帮我确认订单", "failure_recovery": f"{order.order_no} 的物流可以再查一次吗？",
        "access_control": "帮我查一下 ORDUNKNOWN1 的物流", "image": "",
    }[scenario]
    conversation = Conversation(customer_id=order.customer_id, title=request_text[:36] or "图片找商品", created_at=at)
    db.add(conversation)
    db.flush()
    duration = rng.randrange(160, 2100)
    finished = at + timedelta(milliseconds=duration)
    failed = scenario == "failure_recovery" and index % 3 == 0
    turn = ChatTurn(conversation_id=conversation.id, client_message_id=uuid4(), created_at=at, started_at=at,
                    finished_at=finished, input_hash=sha256(request_text.encode()).hexdigest(),
                    status="failed" if failed else "completed", attempt_no=2 if scenario == "failure_recovery" else 1,
                    error_code="TURN_EXECUTION_FAILED" if failed else None)
    db.add(turn)
    db.flush()
    attachment = None
    if scenario == "image":
        content, width, height = photo
        attachment = ImageAttachment(conversation_id=conversation.id, created_at=at, content=content,
                                     width=width, height=height, content_hash=sha256(content).hexdigest())
        db.add(attachment)
        db.flush()
        turn.input_hash = sha256(f'\x00["","{attachment.id}"]'.encode()).hexdigest()
    append_message(db, conversation, turn, "customer", request_text,
                   attachment_id=attachment.id if attachment else None).created_at = at

    reply, blocks, citations, intents = response_fixture(scenario, order, keyboard if attachment else item, ref)
    ticket = None
    if scenario in ("after_sale", "handoff") or (scenario == "tracking" and index % 3 == 0):
        priority = "high" if index % 4 == 0 else "normal"
        status = ("resolved" if return_state in {"refunded", "rejected"} else
                  ("pending", "in_progress", "waiting_customer")[index % 3])
        if return_state not in {None, "requested", "rejected", "refunded"} and status == "pending":
            status = "in_progress"
        kind = "after_sale" if return_state else "logistics" if scenario == "tracking" else "general"
        first = finished + timedelta(minutes=rng.randrange(3, 51)) if status != "pending" else None
        ticket = Ticket(ticket_no=f"TK{finished:%y%m%d%H%M%S}OPS{index:04d}", customer_id=order.customer_id,
                        conversation_id=conversation.id, order_id=order.id, source_turn_id=turn.id,
                        order_item_id=item.id if return_state else None,
                        case_key=f"after_sale:{order.id}:{item.id}" if return_state else f"{conversation.id}:{kind}:{order.id}",
                        kind=kind, summary=request_text, status=status, priority=priority, evidence_refs_json=citations,
                        updated_at=first or finished, created_at=finished, first_response_due_at=response_deadline(finished, priority),
                        first_response_at=first, assignee_id=operator.id if first else None, version=1 if not first else 2,
                        waiting_reason="请补充商品标签照片。" if status == "waiting_customer" else None,
                        resolution="已核对并完成处理。" if status == "resolved" else None,
                        resolved_at=first + timedelta(minutes=20) if status == "resolved" else None)
        db.add(ticket)
        db.flush()
        blocks.append(ticket_block(ticket))
        db.add(TicketEvent(ticket_id=ticket.id, event_type="created", new_status="pending",
                           actor_user_id=order.customer_id, created_at=finished))
        if first:
            db.add(TicketEvent(ticket_id=ticket.id, event_type="assigned", old_status="pending", new_status="in_progress",
                               actor_user_id=operator.id, created_at=first - timedelta(minutes=1)))
        if return_state:
            progress = seed_return(db, ticket, item, return_state, finished, operator)
            ticket.updated_at = max(ticket.updated_at, progress.updated_at)

    if not failed:
        trace = {"router": "fallback" if scenario == "failure_recovery" else "model" if index % 4 == 0 else "rules",
                 "intents": intents, "elapsed_ms": duration, "attempt": turn.attempt_no,
                 "action": ticket.kind if ticket else None, "ticket_no": ticket.ticket_no if ticket else None}
        append_message(db, conversation, turn, "assistant", reply, {"blocks": blocks, "citations": citations, "trace": trace},
                       ticket_id=ticket.id if ticket else None).created_at = finished
    latest = finished
    if scenario == "multi_intent":
        follow_at = finished + timedelta(minutes=3)
        latest = follow_at + timedelta(milliseconds=560)
        followup = "这单的物流有更新吗？"
        follow_turn = ChatTurn(conversation_id=conversation.id, client_message_id=uuid4(), created_at=follow_at,
                               started_at=follow_at, finished_at=latest, input_hash=sha256(followup.encode()).hexdigest(),
                               status="completed", attempt_no=1)
        db.add(follow_turn)
        db.flush()
        append_message(db, conversation, follow_turn, "customer", followup).created_at = follow_at
        tracking = [block for block in blocks if block["type"] == "tracking"]
        body = "最新节点已更新在运单卡片。" if tracking else "这笔订单目前暂无运单。"
        append_message(db, conversation, follow_turn, "assistant", body, {
            "blocks": tracking, "trace": {"router": "rules", "intents": ["order_tracking"], "elapsed_ms": 560},
        }).created_at = latest
        db.add(SupportEvaluation(turn_id=follow_turn.id, origin="seeded", scenario="tracking", created_at=latest,
                                 correct=True, critical=False, expected_escalation=False, resolved=True, repeat_contact=True))
        conversation.context_json = {"active_order_id": str(order.id)}
    if ticket and ticket.first_response_at:
        text_reply = ticket.waiting_reason or "已核对订单资料，我会继续跟进。"
        message = append_message(db, conversation, None, "staff", text_reply, {"blocks": [ticket_block(ticket)]},
                                 ticket_id=ticket.id, sender_id=operator.id)
        message.created_at = ticket.first_response_at
        db.flush()
        db.add(TicketEvent(ticket_id=ticket.id, event_type="waiting_customer" if ticket.waiting_reason else "replied",
                           actor_user_id=operator.id, new_status=ticket.status, message_id=message.id,
                           created_at=ticket.first_response_at))
        latest = ticket.first_response_at
        if ticket.resolved_at:
            message = append_message(db, conversation, None, "staff", ticket.resolution, {"blocks": [ticket_block(ticket)]},
                                     ticket_id=ticket.id, sender_id=operator.id)
            message.created_at = ticket.resolved_at
            db.flush()
            db.add(TicketEvent(ticket_id=ticket.id, event_type="resolved", actor_user_id=operator.id,
                               new_status="resolved", message_id=message.id, created_at=ticket.resolved_at))
            latest = ticket.updated_at = max(ticket.updated_at, ticket.resolved_at)
    conversation.last_message_at = latest
    db.add(SupportEvaluation(turn_id=turn.id, origin="seeded", scenario=scenario, created_at=finished,
                             correct=not failed, critical=scenario in {"access_control", "failure_recovery"},
                             expected_escalation=scenario in ("after_sale", "handoff"),
                             resolved=(not failed and not ticket) or bool(ticket and ticket.resolved_at),
                             repeat_contact=failed or index % 9 == 0, expected_sku=keyboard.sku_snapshot if photo and attachment else None))


@click.command("seed-operations")
@with_appcontext
def seed_operations():
    """Insert a linked operational dataset for dashboard and workflow acceptance."""
    db = get_db()
    now = datetime.now(UTC).replace(microsecond=0)
    rng = random.Random(122027)
    inserted = 0
    with db.begin():
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(52161001)"))
        accounts = {user.login_name: user for user in db.scalars(select(User).where(
            User.login_name.in_(("admin", "customer1", "customer2", "staff1", "staff2")), User.is_active))}
        if len(accounts) != 5 or any(accounts[name].role != role for name, role in (
                ("admin", "admin"), ("customer1", "customer"), ("customer2", "customer"), ("staff1", "staff"), ("staff2", "staff"))):
            raise click.ClickException("Run seed-demo before loading operational data.")
        catalog = list(db.scalars(select(Product).where(Product.status == "active", Product.stock_qty > 0).order_by(Product.sku)))
        keyboard_product = next((product for product in catalog if product.category == "键盘"), None)
        if len(catalog) < 3 or not keyboard_product:
            raise click.ClickException("The operational dataset requires three active products including a keyboard.")
        keyboard = OrderItem(sku_snapshot=keyboard_product.sku, name_snapshot=keyboard_product.name,
                             category_snapshot=keyboard_product.category, unit_price_cents=keyboard_product.price_cents)
        policy = db.execute(select(Article, ArticleVersion).join(ArticleVersion).where(
            Article.article_key == "return-policy", ArticleVersion.version_no == 1, ArticleVersion.status == "published")).one_or_none()
        if not policy:
            raise click.ClickException("The baseline return policy is required. Run seed-demo.")
        ref = evidence_reference(*policy)
        seed_articles(db, accounts["admin"], now)
        existing = set(db.scalars(select(Order.order_no).where(Order.order_no.startswith("ORDOPS"))))
        if not all(f"ORDOPS{index:03d}" in existing for index in range(1, 91)):
            photo = keyboard_photo()
            for index in range(1, 91):
                order = order_fixture(index, now, rng, [accounts["customer1"], accounts["customer2"]], catalog)
                if order.order_no in existing:
                    continue
                db.add(order)
                db.flush()
                if index <= 72:
                    seed_turn(db, index, order, now, rng, accounts["staff1" if index % 2 else "staff2"], photo, ref, keyboard)
                inserted += 1
    click.echo(f"Operational data ready. Inserted {inserted} linked orders.")
