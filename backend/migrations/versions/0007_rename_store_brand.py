"""Rename storefront labels without changing product or shipment identifiers."""

from alembic import op
import sqlalchemy as sa


revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def rename_brand(old, new):
    products = sa.table("products", sa.column("brand", sa.String), sa.column("name", sa.String))
    items = sa.table("order_items", sa.column("name_snapshot", sa.String))
    shipments = sa.table("shipments", sa.column("carrier", sa.String))
    messages = sa.table("messages", sa.column("id", sa.Uuid), sa.column("role", sa.String),
                        sa.column("payload_json", sa.JSON))
    db = op.get_bind()
    for table, column in ((products, products.c.name), (items, items.c.name_snapshot)):
        renamed = sa.literal(new) + sa.func.substr(column, len(old) + 1)
        db.execute(table.update().where(column.startswith(old)).values({column: renamed}))
    db.execute(products.update().where(products.c.brand == old).values(brand=new))
    db.execute(shipments.update().where(shipments.c.carrier == old + "快运").values(carrier=new + "快运"))

    # Only change structured card labels. Preserve customer text and message hashes.
    query = sa.select(messages.c.id, messages.c.payload_json).where(messages.c.role == "assistant")
    for message_id, payload in db.execute(query):
        changed = False
        for block in payload.get("blocks", []):
            if block.get("type") == "tracking" and block.get("carrier") == old + "快运":
                block["carrier"] = new + "快运"
                changed = True
            if block.get("type") == "product":
                if block.get("brand") == old:
                    block["brand"] = new
                    changed = True
                if block.get("name", "").startswith(old):
                    block["name"] = new + block["name"][len(old):]
                    changed = True
        if changed:
            db.execute(messages.update().where(messages.c.id == message_id).values(payload_json=payload))


def upgrade():
    rename_brand("栖集", "千姬")


def downgrade():
    rename_brand("千姬", "栖集")
