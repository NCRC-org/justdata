"""The confirmation email, and the testing outbox that stands in for it on fake addresses.

The email is plain text from the existing sender (support/notify.send_message). It does not repeat
anything the visitor typed, so the form cannot be used to put text into someone else's inbox.
The link is built from a configured base address (config.confirm_base_url), never from the Host header.
"""
import logging

from justdata.main.access_request import config, store as store_mod
from justdata.main.support import notify

logger = logging.getLogger(__name__)

SUBJECT = "Confirm your JustData access request"
FAKE_DOMAIN_SUFFIXES = (".example", ".test")


def confirm_link(token: str) -> str:
    return f"{config.confirm_base_url()}{config.FINISH_PREFIX}{token}"


def body_text(link: str) -> str:
    return (
        "Hello,\n\n"
        "A request for access to JustData, the National Community Reinvestment Coalition's platform for "
        "lending and banking data, was made with this email address.\n\n"
        "To finish the request, open this link, check your details and select Send request:\n"
        f"{link}\n\n"
        "The link works for 24 hours. If you did not ask for access, ignore this email and nothing will "
        "happen. Replies to this email are not monitored.\n\n"
        "National Community Reinvestment Coalition"
    )


def goes_to_outbox(email: str) -> bool:
    """Only on the testing deploy, and only for addresses on a .example or .test domain."""
    if not config.is_testing():
        return False
    domain = (email or "").rpartition("@")[2].strip().lower()
    return bool(domain) and domain.endswith(FAKE_DOMAIN_SUFFIXES)


def send_confirmation(email: str, token: str, record_id: str) -> str:
    """Send the email, or store it in the outbox. Returns notify.SENT, FAILED (definitely not sent) or UNKNOWN
    (it may have been sent: a timeout or dropped connection after the request went out). Never raises."""
    link = confirm_link(token)
    body = body_text(link)
    if goes_to_outbox(email):
        try:
            store_mod.get_outbox().add(email, SUBJECT, body, link, record_id)
            logger.info("access request %s: confirmation stored in the testing outbox", record_id)
            return notify.SENT
        except Exception as e:   # noqa: BLE001
            logger.warning("access request %s: outbox write failed (%s)", record_id, type(e).__name__)
            return notify.FAILED
    result = notify.send_message_result([email], SUBJECT, body, content_type="Text", source="access request")
    logger.info("access request %s: confirmation email %s", record_id, result)
    return result
