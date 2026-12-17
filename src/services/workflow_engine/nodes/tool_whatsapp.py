"""WhatsApp step: send a message through a WhatsApp number the user has linked
(Agents -> Deploy -> WhatsApp, by scanning the QR code).

It sends as that linked number. In a workflow that is started by an incoming
WhatsApp message, `to` and `agent_id` are filled from the message, so the
workflow answers the person who wrote, from the number they wrote to.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.sql.models import WhatsAppSession
from src.services.deployment.evolution_api import EvolutionAPIService
from src.services.workflow_engine.context import ExecutionContext
from src.services.workflow_engine.nodes.base import BaseNode, NodeExecutionError

MAX_MESSAGE = 4000  # WhatsApp refuses much longer texts


def address(to: str) -> str | None:
    """A chat id as it is, or a phone number as digits with its country code."""
    to = to.strip()
    if "@" in to:
        return to
    digits = re.sub(r"\D", "", to)
    return digits if len(digits) >= 7 else None


def pick_session(sessions: list[Any], wanted: str) -> Any | None:
    """The linked number to send from: the one asked for, else a connected one."""
    wanted = wanted.removeprefix("agent-")
    if wanted:
        return next((s for s in sessions if str(s.agent_id) == wanted), None)
    connected = [s for s in sessions if s.state == "connected"]
    return (connected or sessions or [None])[0]


class WhatsAppNode(BaseNode):
    node_type = "whatsappNode"

    @classmethod
    def get_manifest(cls):
        return {
            "type": cls.node_type,
            "display_name": "WhatsApp",
            "icon": "MessageCircle",
            "category": "Communication",
            "description": "Send a WhatsApp message from a number you linked by QR code.",
            "fields": [
                {
                    "name": "to", "label": "Send to", "type": "text", "required": True,
                    "placeholder": "Phone number with country code, e.g. 919876543210",
                    "description": "In a workflow started by a WhatsApp message, use {{ steps['start'].initial_input.from }} to answer the sender.",
                },
                {"name": "message", "label": "Message", "type": "textarea", "required": True},
                {
                    "name": "agent_id", "label": "Send from (agent)", "type": "text", "required": False,
                    "description": "The agent whose linked WhatsApp sends this. Empty: your connected number.",
                },
            ],
            "outputs": ["status", "sent_to", "message"],
        }

    async def execute(self, db: AsyncSession, context: ExecutionContext, input_data: dict[str, Any]) -> dict[str, Any]:
        message = str(input_data.get("message") or "").strip()
        if not message:
            raise NodeExecutionError("There is no message to send.", node_type=self.node_type, retryable=False)
        to = address(str(input_data.get("to") or ""))
        if not to:
            raise NodeExecutionError(
                "Who to send to is missing: give a phone number with its country code.",
                node_type=self.node_type, retryable=False)

        rows = await db.execute(select(WhatsAppSession).where(WhatsAppSession.user_id == context.user_id))
        session = pick_session(list(rows.scalars().all()), str(input_data.get("agent_id") or "").strip())
        if session is None:
            raise NodeExecutionError(
                "No WhatsApp number is linked yet. Open Agents, choose Deploy, then WhatsApp, and scan the QR code.",
                node_type=self.node_type, retryable=False)

        if not await EvolutionAPIService().send_message(str(session.agent_id), to, message[:MAX_MESSAGE]):
            raise NodeExecutionError(
                "WhatsApp did not take the message. Check that the phone is still linked.",
                node_type=self.node_type, retryable=True)
        return {"status": "sent", "sent_to": to, "message": message[:MAX_MESSAGE]}
