"""휴대폰에만 있던 사용자 기록을 서버로: 조건 확인 답 · 신청 결과 · 진로 계획

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-29
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE user_condition_answers (
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            condition_key VARCHAR(300) NOT NULL,
            condition_text TEXT NOT NULL,
            answer BOOLEAN NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, condition_key)
        )
    """)
    op.execute("""
        CREATE TABLE user_apply_results (
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            policy_id BIGINT NOT NULL REFERENCES policies(id) ON DELETE CASCADE,
            result VARCHAR(10) NOT NULL CHECK (result IN ('selected', 'rejected')),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, policy_id)
        )
    """)
    op.execute("""
        CREATE TABLE user_career_plans (
            user_id UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            plan JSONB,
            exams JSONB NOT NULL DEFAULT '[]',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE user_career_plans")
    op.execute("DROP TABLE user_apply_results")
    op.execute("DROP TABLE user_condition_answers")
