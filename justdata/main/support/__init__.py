"""Support: the chat with NCRC staff through #justdata-support in Slack, and the contact
doors (feedback form, Contact page) that email the same channel.

See blueprint.py (chat) and contact.py (contact doors), and docs/support-chat/README.md for setup.
"""
from justdata.main.support.blueprint import support_bp  # noqa: F401
from justdata.main.support.contact import contact_bp  # noqa: F401
