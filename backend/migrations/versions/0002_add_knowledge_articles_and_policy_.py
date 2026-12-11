"""Add knowledge articles and policy versions"""
from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def refresh_store_labels():
    products = sa.table('products', sa.column('id'), sa.column('sku'), sa.column('brand'))
    items = sa.table('order_items', sa.column('product_id'), sa.column('sku_snapshot'))
    shipments = sa.table('shipments', sa.column('tracking_no'), sa.column('carrier'), sa.column('source'))
    for position in range(1, 7):
        old_sku = f'DEMO-{position:03d}'
        sku = f'QJ-{position:03d}'
        exists = sa.select(products.c.id).where(products.c.sku == sku).correlate(None).exists()
        fixture = (products.c.sku == old_sku) & (products.c.brand == '栖集演示店') & ~exists
        fixture_ids = sa.select(products.c.id).where(fixture)
        op.execute(items.update().where(items.c.product_id.in_(fixture_ids), items.c.sku_snapshot == old_sku)
                   .values(sku_snapshot=sku))
        op.execute(products.update().where(fixture).values(sku=sku, brand='栖集'))
    for position in (1, 3, 4):
        tracking = f'QJ2026{position:04d}'
        exists = sa.select(shipments.c.tracking_no).where(shipments.c.tracking_no == tracking).correlate(None).exists()
        op.execute(shipments.update().where(shipments.c.tracking_no == f'SIM2026{position:04d}',
                   shipments.c.source == 'simulated', shipments.c.carrier == '栖集模拟物流', ~exists)
                   .values(tracking_no=tracking, carrier='栖集快运'))


def upgrade():
    op.create_table(
        'kb_articles',
        sa.Column('article_key', sa.String(length=80), nullable=False),
        sa.Column('topic', sa.String(length=24), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('article_key'),
    )
    op.create_index(op.f('ix_kb_articles_topic'), 'kb_articles', ['topic'], unique=False)
    op.create_table(
        'kb_article_versions',
        sa.Column('article_id', sa.Uuid(), nullable=False),
        sa.Column('version_no', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(length=160), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('aliases_json', sa.JSON(), nullable=False),
        sa.Column('scope_json', sa.JSON(), nullable=False),
        sa.Column('return_rule_json', sa.JSON(none_as_null=True), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('editor_id', sa.Uuid(), nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('effective_from', sa.DateTime(timezone=True), nullable=True),
        sa.Column('effective_to', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("(status = 'draft' AND published_at IS NULL AND effective_from IS NULL AND effective_to IS NULL) OR (status = 'published' AND published_at IS NOT NULL AND effective_from IS NOT NULL AND (effective_to IS NULL OR effective_to > effective_from))", name='ck_kb_version_lifecycle'),
        sa.CheckConstraint('version_no > 0', name='ck_kb_version_number'),
        sa.ForeignKeyConstraint(['article_id'], ['kb_articles.id']),
        sa.ForeignKeyConstraint(['editor_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('article_id', 'version_no', name='uq_kb_article_version'),
    )
    live = sa.text("status = 'published' AND effective_to IS NULL")
    op.create_index('uq_kb_current_version', 'kb_article_versions', ['article_id'], unique=True,
                    postgresql_where=live, sqlite_where=live)
    refresh_store_labels()


def downgrade():
    op.drop_index('uq_kb_current_version', table_name='kb_article_versions')
    op.drop_table('kb_article_versions')
    op.drop_index(op.f('ix_kb_articles_topic'), table_name='kb_articles')
    op.drop_table('kb_articles')
