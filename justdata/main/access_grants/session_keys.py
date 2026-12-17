"""Names of the values an access grant leaves in the signed session cookie. Kept apart from session_check.py so
the account page can read them without importing the check."""
STAMP_ENDS, STAMP_CHECKED = "grant_ends", "grant_checked"   # the grant's end and the time it was last checked, epoch seconds
STAMP_TRIED = "box_tried"                                      # when a HubSpot session last asked HubSpot, whatever the answer
ENDED_KEY = "access_ended_on"                                # the date shown on the "your access ended" page
