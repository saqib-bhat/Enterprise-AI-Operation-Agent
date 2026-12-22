"""Create the business tables, the approval requests and the read-only role."""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "vendors",
        sa.Column("vendor_id", sa.String(32), primary_key=True),
        sa.Column("vendor_name", sa.String(255), nullable=False),
        sa.Column("category", sa.String(100)),
        sa.Column("location", sa.String(100)),
        sa.Column("contract_type", sa.String(50)),
        sa.Column("payment_terms", sa.String(50)),
        sa.Column("rating", sa.Numeric(3, 2)),
    )
    op.create_table(
        "sales",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("order_id", sa.String(32), nullable=False, unique=True, index=True),
        sa.Column("date", sa.Date, nullable=False, index=True),
        sa.Column("product_id", sa.String(32), nullable=False, index=True),
        sa.Column("product_name", sa.String(255)),
        sa.Column("category", sa.String(100), index=True),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("unit_price", sa.Numeric(14, 2), nullable=False),
        sa.Column("revenue", sa.Numeric(14, 2), nullable=False),
        sa.Column("region", sa.String(100)),
    )
    op.create_table(
        "inventory",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("inventory_id", sa.String(32), nullable=False, unique=True, index=True),
        sa.Column("date", sa.Date, nullable=False, index=True),
        sa.Column("product_id", sa.String(32), nullable=False, index=True),
        sa.Column("product_name", sa.String(255)),
        sa.Column("category", sa.String(100), index=True),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("unit_cost", sa.Numeric(14, 2), nullable=False),
        sa.Column("total_cost", sa.Numeric(14, 2), nullable=False),
        sa.Column("warehouse", sa.String(50)),
        sa.Column("vendor_id", sa.String(32), nullable=False, index=True),
    )
    op.create_table(
        "approval_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("action_type", sa.String(50), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("requested_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("decided_by", sa.String(120)),
        sa.Column("decision_reason", sa.Text),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="status"),
    )
    # Roles belong to the whole server, so another database may have created this one already.
    # It cannot log in until scripts/initialize_database.py gives it a password.
    op.execute("""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ops_reader') THEN
                CREATE ROLE ops_reader NOLOGIN;
            END IF;
        END $$
    """)
    op.execute("GRANT USAGE ON SCHEMA public TO ops_reader")
    op.execute("GRANT SELECT ON sales, inventory, vendors TO ops_reader")


def downgrade() -> None:
    # The role stays: other databases on the server may use it.
    for table in ("approval_requests", "inventory", "sales", "vendors"):
        op.drop_table(table)
