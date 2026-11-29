"""users.left_on: 퇴소한 날 (퇴소 후 사용자가 넣은 날). 휴대폰에만 있던 값을 서버에 두어 모든 화면 · 기기 · 서류가 같은 날을 쓴다

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-29
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN left_on DATE")


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN left_on")
