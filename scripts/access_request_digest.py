"""Print the digest to put in ACCESS_REQUEST_TEST_RECIPIENTS for one email address.

The address is typed at a prompt (hidden, like a password), is never saved or logged, and only the digest
is printed. Run from the repo root:  python scripts/access_request_digest.py
"""
import getpass
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from justdata.main.access_request.config import recipient_digest  # noqa: E402


def main() -> int:
    email = getpass.getpass("Email address (not shown, not saved): ").strip()
    if "@" not in email:
        print("That does not look like an email address.", file=sys.stderr)
        return 1
    print(recipient_digest(email))
    return 0


if __name__ == "__main__":
    sys.exit(main())
