"""Allow a draft order to be deleted. The row stays, so that the audit log keeps pointing at something."""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

_DECIDED = "OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)"


def _replace(statuses: str, undecided: str) -> None:
    for name, rule in (("status", f"status IN ({statuses})"), ("decided", f"status IN ({undecided}) {_DECIDED}")):
        op.drop_constraint(name, "purchase_orders", type_="check")
        op.create_check_constraint(name, "purchase_orders", rule)


def upgrade() -> None:
    _replace("'pending', 'approved', 'created', 'rejected', 'cancelled', 'failed', 'deleted'", "'pending', 'deleted'")


def downgrade() -> None:
    # Fails while deleted orders exist, because the older version would not know what they are.
    _replace("'pending', 'approved', 'created', 'rejected', 'cancelled', 'failed'", "'pending'")
