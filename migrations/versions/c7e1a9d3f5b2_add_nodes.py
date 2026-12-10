"""add nodes and node_samples (database fleet managed in the console)

Revision ID: c7e1a9d3f5b2
Revises: b4d2e6a8c1f0
Create Date: 2026-11-27 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c7e1a9d3f5b2'
down_revision: Union[str, Sequence[str], None] = 'b4d2e6a8c1f0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    tables = sa.inspect(op.get_bind()).get_table_names()
    if 'nodes' not in tables:
        op.create_table(
            'nodes',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('name', sa.String(length=128), nullable=False, unique=True),
            sa.Column('kind', sa.String(length=32), nullable=False, index=True),
            sa.Column('host', sa.String(length=255), nullable=False),
            sa.Column('port', sa.Integer(), nullable=True),
            sa.Column('username', sa.String(length=255), nullable=True),
            sa.Column('password_encrypted', sa.Text(), nullable=True),
            sa.Column('options', sa.JSON(), nullable=False),
            sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('interval_seconds', sa.Integer(), nullable=False, server_default='60'),
            sa.Column('tags', sa.JSON(), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=True),
            sa.Column('updated_at', sa.DateTime(), nullable=True),
            sa.Column('updated_by', sa.String(length=128), nullable=True),
            sa.Column('last_status', sa.String(length=16), nullable=True),
            sa.Column('last_error', sa.Text(), nullable=True),
            sa.Column('last_checked_at', sa.DateTime(), nullable=True),
            sa.Column('last_latency_ms', sa.Float(), nullable=True),
            sa.Column('last_metrics', sa.JSON(), nullable=True),
            sa.Column('next_check_at', sa.DateTime(), nullable=True, index=True),
        )
    if 'node_samples' not in tables:
        op.create_table(
            'node_samples',
            sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column('node_id', sa.Integer(), nullable=False, index=True),
            sa.Column('captured_at', sa.DateTime(), nullable=True, index=True),
            sa.Column('status', sa.String(length=16), nullable=False),
            sa.Column('latency_ms', sa.Float(), nullable=True),
            sa.Column('metrics', sa.JSON(), nullable=True),
        )


def downgrade() -> None:
    op.drop_table('node_samples')
    op.drop_table('nodes')
