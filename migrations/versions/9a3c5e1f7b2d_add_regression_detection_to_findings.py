"""add regression detection fields to findings

Revision ID: 9a3c5e1f7b2d
Revises: 628960a4fbc4
Create Date: 2026-09-23 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9a3c5e1f7b2d'
down_revision: Union[str, Sequence[str], None] = '628960a4fbc4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Guarded so a partially-synced database doesn't fail with DuplicateColumn.
    cols = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('findings')}
    if 'baseline_metric_value' not in cols:
        op.add_column('findings', sa.Column('baseline_metric_value', sa.Float(), nullable=True))
    if 'is_regression' not in cols:
        op.add_column(
            'findings',
            sa.Column('is_regression', sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    if 'previous_resolution_at' not in cols:
        op.add_column('findings', sa.Column('previous_resolution_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('findings', 'previous_resolution_at')
    op.drop_column('findings', 'is_regression')
    op.drop_column('findings', 'baseline_metric_value')
