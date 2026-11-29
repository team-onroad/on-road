"""family_members.name: 가족 이름 (선택). 서류 가족 칸을 채울 때 쓴다

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-29
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE family_members ADD COLUMN name VARCHAR(20)")


def downgrade() -> None:
    op.execute("ALTER TABLE family_members DROP COLUMN name")
