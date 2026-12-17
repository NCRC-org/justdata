"""The outcomes of the HubSpot tester check, as strings. They live here, with no imports, so the admission rule
(rules.py) and the check itself (auth/services/tester_access.py) share one definition without importing each other."""
AUTHORIZED = "authorized"
NO_CONTACT = "no_contact"
NOT_AUTHORIZED = "not_authorized"
TOKEN_MISSING = "token_missing"
HUBSPOT_UNAVAILABLE = "hubspot_unavailable"
UNAVAILABLE_REASONS = (TOKEN_MISSING, HUBSPOT_UNAVAILABLE)
