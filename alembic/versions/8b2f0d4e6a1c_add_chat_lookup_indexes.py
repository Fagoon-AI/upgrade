"""add indexes for chat history and knowledge base lookups

Every chat message loads its conversation by history_id, the sidebar lists a
user's conversations by user_id, and deleting or listing a knowledge file finds
its chunks by file_ref_id. None of those columns had an index, so each lookup
read the whole table and got slower as the data grew.

Revision ID: 8b2f0d4e6a1c
Revises: 7a1e9c3d5f2b
Create Date: 2026-12-16 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '8b2f0d4e6a1c'
down_revision: Union[str, Sequence[str], None] = '7a1e9c3d5f2b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEXES = [
    ("ix_upgrade_chats_history_id_created_at", "upgrade_chats", "history_id, created_at"),
    ("ix_upgrade_chat_histories_user_id_updated_at", "upgrade_chat_histories", "user_id, updated_at"),
    ("ix_agent_chats_history_id_created_at", "agent_chats", "history_id, created_at"),
    ("ix_agent_chat_histories_user_id_agent_id", "agent_chat_histories", "user_id, agent_id"),
    ("ix_document_chunks_file_ref_id", "document_chunks", "file_ref_id"),
]


def upgrade() -> None:
    """Upgrade schema."""
    for name, table, columns in INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({columns})")


def downgrade() -> None:
    """Downgrade schema."""
    for name, _table, _columns in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
