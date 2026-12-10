"""add app_settings (settings edited in the console)

Revision ID: b4d2e6a8c1f0
Revises: 9a3c5e1f7b2d
Create Date: 2026-11-27 08:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b4d2e6a8c1f0'
down_revision: Union[str, Sequence[str], None] = '9a3c5e1f7b2d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if 'app_settings' in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        'app_settings',
        sa.Column('key', sa.String(length=64), primary_key=True),
        sa.Column('value', sa.JSON(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.Column('updated_by', sa.String(length=128), nullable=True),
    )


def downgrade() -> None:
    op.drop_table('app_settings')
