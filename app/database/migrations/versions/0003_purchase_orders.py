"""Add stock levels, vendor quotes, purchase orders and their audit log. Orders replace the approval requests."""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

_time = sa.DateTime(timezone=True)


def upgrade() -> None:
    # Approval requests never led to an order. Keep the table if anyone used it.
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM approval_requests)")):
        op.rename_table("approval_requests", "approval_requests_archive")
    else:
        op.drop_table("approval_requests")

    op.create_table(
        "products",
        sa.Column("product_id", sa.String(32), primary_key=True),
        sa.Column("product_name", sa.String(255), nullable=False),
        sa.Column("category", sa.String(100), nullable=False),
        sa.Column("reorder_point", sa.Integer, nullable=False),
        sa.Column("max_stock", sa.Integer, nullable=False),
        sa.CheckConstraint("reorder_point >= 0 AND max_stock > reorder_point", name="levels"),
    )
    op.create_table(
        "stock",
        sa.Column("product_id", sa.String(32), sa.ForeignKey("products.product_id"), primary_key=True),
        sa.Column("warehouse", sa.String(50), primary_key=True),
        sa.Column("on_hand", sa.Integer, nullable=False),
        sa.CheckConstraint("on_hand >= 0", name="on_hand"),
    )
    op.create_table(
        "vendor_quotes",
        sa.Column("product_id", sa.String(32), sa.ForeignKey("products.product_id"), primary_key=True),
        sa.Column("vendor_id", sa.String(32), sa.ForeignKey("vendors.vendor_id"), primary_key=True),
        sa.Column("unit_price", sa.Numeric(14, 2), nullable=False),
    )
    op.create_table(
        "purchase_orders",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("request_key", sa.String(36), nullable=False, unique=True),
        sa.Column("status", sa.String(20), nullable=False, index=True),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("warehouse", sa.String(50), nullable=False),
        sa.Column("vendor_id", sa.String(32), sa.ForeignKey("vendors.vendor_id"), nullable=False),
        sa.Column("requested_by", sa.String(50), nullable=False, index=True),
        sa.Column("created_at", _time, nullable=False),
        sa.Column("decided_by", sa.String(50)),
        sa.Column("decided_at", _time),
        sa.Column("decision_reason", sa.Text),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("next_attempt_at", _time),
        sa.Column("sent_at", _time),
        sa.Column("order_number", sa.String(100)),
        sa.Column("note", sa.Text),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'created', 'rejected', 'cancelled', 'failed')", name="status"),
        sa.CheckConstraint("decided_by <> requested_by", name="not_own"),
        sa.CheckConstraint(
            "status = 'pending' OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)", name="decided"),
        sa.CheckConstraint("(status = 'created') = (order_number IS NOT NULL)", name="created"),
    )
    op.create_table(
        "order_lines",
        sa.Column("order_id", sa.Integer, sa.ForeignKey("purchase_orders.id"), primary_key=True),
        sa.Column("product_id", sa.String(32), sa.ForeignKey("products.product_id"), primary_key=True),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("unit_price", sa.Numeric(14, 2), nullable=False),
        sa.Column("on_hand", sa.Integer, nullable=False),
        sa.Column("on_order", sa.Integer, nullable=False),
        sa.Column("reorder_point", sa.Integer, nullable=False),
        sa.Column("max_stock", sa.Integer, nullable=False),
        sa.Column("units_sold", sa.Integer, nullable=False),
        sa.Column("quotes", sa.JSON, nullable=False),
        sa.CheckConstraint("quantity > 0", name="quantity"),
    )
    op.create_table(
        "order_events",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("order_id", sa.Integer, sa.ForeignKey("purchase_orders.id"), nullable=False, index=True),
        sa.Column("at", _time, nullable=False),
        sa.Column("actor", sa.String(50), nullable=False),
        sa.Column("event", sa.String(30), nullable=False),
        sa.Column("detail", sa.JSON, nullable=False),
    )
    op.create_table(
        "sandbox_orders",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("request_key", sa.String(100), nullable=False, unique=True),
        sa.Column("body", sa.JSON, nullable=False),
        sa.Column("created_at", _time, nullable=False),
    )
    op.execute("""
        CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'the audit log can only be added to';
        END $$
    """)
    op.execute("""
        CREATE TRIGGER order_events_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON order_events
        FOR EACH STATEMENT EXECUTE FUNCTION refuse_change()
    """)


def downgrade() -> None:
    for table in ("sandbox_orders", "order_events", "order_lines", "purchase_orders", "vendor_quotes", "stock",
                  "products"):
        op.drop_table(table)
    op.execute("DROP FUNCTION refuse_change()")
    if sa.inspect(op.get_bind()).has_table("approval_requests_archive"):
        op.rename_table("approval_requests_archive", "approval_requests")
        return
    op.create_table(
        "approval_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("action_type", sa.String(50), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("requested_by", sa.String(120), nullable=False),
        sa.Column("created_at", _time, nullable=False, index=True),
        sa.Column("decided_by", sa.String(120)),
        sa.Column("decision_reason", sa.Text),
        sa.Column("decided_at", _time),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="status"),
        sa.CheckConstraint("decided_by <> requested_by", name="not_own"),
    )
