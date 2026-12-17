# JustData support chat

**Jad's part:** Add Jay as a collaborator on JustData Bot.

Jay does everything else. The go-live runbook is below.

## What it does

Signed-in JustData users can open a small chat window on any page that uses the shared layout (`base_app.html`). Their messages go to the NCRC Slack channel #justdata-support (`C0AAHCK98A0`), one thread per conversation. Staff answer in the thread, and the reply shows up in the user's chat window within about 3 seconds while they are waiting for an answer (8 seconds otherwise, and a couple of minutes if the window is closed or the tab is in the background), labeled with the staff member's first name, for example "Jay, NCRC staff." People not in the staff list show as "NCRC staff." When the email settings are present, a user who is away also gets a short email saying staff replied, with a link back to the site. It is not sent while they are on the page (their page checked in within 150 seconds, which the widget does only while the tab is visible), and only one goes out per absence: no second email until they look again (a reminder after a day if they never do). The email never includes the reply text.

There are no on/off flags. Each part turns on when its real credentials are present and stays off while they are empty or the placeholder `unset`:

| Part | Turns on when |
|---|---|
| `POST /support/slack/events` (including Slack's URL check) | `SLACK_SIGNING_SECRET` is real |
| Chat button and `/support/chat` | `SLACK_BOT_TOKEN` (`xoxb-...`) and `SLACK_SIGNING_SECRET` are both real |
| Notice email | `GRAPH_TENANT_ID`, `GRAPH_CLIENT_ID` (GUIDs), `GRAPH_CERT_THUMBPRINT` (40 hex characters) and `GRAPH_PRIVATE_KEY` (a PEM) are all real |

While a part is off, its routes return 404 and the button is not drawn.

## How it works

| Piece | Where |
|---|---|
| Routes (`GET/POST /support/chat`, `POST /support/slack/events`) | `justdata/main/support/blueprint.py` |
| Slack signing, posting, event filtering | `justdata/main/support/slack.py` |
| Firestore storage | `justdata/main/support/store.py` |
| Notice email (Microsoft Graph) | `justdata/main/support/notify.py` |
| Settings and the real-or-placeholder checks | `justdata/main/support/config.py` |
| Widget | `shared/web/templates/partials/_support_chat.html`, `static/js/support-chat.js`, `static/css/support-chat.css` |
| Secret mounts (justdata-testing and justdata-test) | `.github/workflows/deploy-cloudrun.yml` |
| Tests | `tests/core/test_support_chat.py` |

- The first message of a conversation starts a thread with a header: name, organization, email, user type, the page the user was on and the environment. Later messages are thread replies. After seven days with no activity, the next message starts a new thread.
- Only thread replies written by people come back to the site. Skipped: anything with `bot_id` or `bot_profile`, any subtype except `thread_broadcast` (edits, deletes, joins, `bot_message`), and replies that start with `//`, which are internal staff notes. The Claude on-call bot's replies never reach users.
- Slack calls: `chat.postMessage` (scope `chat:write`), reading thread replies (`channels:history`) and `users.info` (scope `users:read`), which gives the replier's first name for the label "Jay, NCRC staff". Until `users:read` is granted (it needs a reinstall of JustData Bot, approved by a Slack admin if NCRC requires it), the lookup fails quietly and the label falls back to the built-in list in `main/support/config.py`, then to "NCRC staff." A found name is cached for an hour, a failed lookup for five minutes.
- Slack retries are ignored: each staff reply is stored under its Slack message `ts` with a create-only write, so a repeated delivery is dropped and sends no second email.
- Users can send at most 20 messages an hour, up to 2,000 characters each.
- Storage is Firestore collection `support_conversations_<JUSTDATA_ENV>` (`_testing`, `_staging`, `_production`, or `_dev` when unset) with a `messages` subcollection, the same per-environment pattern as `report_jobs_<env>` and `report_shares_<env>`.
- Delete account removes the person's conversations in every environment's collection. Messages already in Slack stay there and follow NCRC's Slack retention. When chat is on, the Your data section of the account page says so.
- The notice email reuses NCRC's existing certificate-based app-only Graph credential (the research-notifications Entra app, RBAC-scoped to the shared mailbox research-notifications@ncrc.org, which has Send-As on research@ncrc.org). The auth flow matches `email_service/research_mail.py` in ncrc-vm-services: a client assertion JWT signed with the app's private key, the certificate thumbprint in the header, scope `https://graph.microsoft.com/.default`. No new IT work is needed.
- #justdata-support is a public channel. Anyone in the NCRC Slack workspace can read these conversations.

## Settings

The six secrets are mounted from Secret Manager as env vars with `:latest` by the deploy workflow, on justdata-testing and justdata-test (staging). Cloud Run reads `:latest` when a revision starts, so a new secret version takes effect on the next deploy or `gcloud run services update`.

| Env var | Secret Manager name | Value |
|---|---|---|
| `SLACK_BOT_TOKEN` | `support-slack-bot-token` | JustData Bot's Bot User OAuth Token (`xoxb-...`) |
| `SLACK_SIGNING_SECRET` | `support-slack-signing-secret` | JustData Bot's Signing Secret |
| `GRAPH_TENANT_ID` | `support-graph-tenant-id` | NCRC tenant ID |
| `GRAPH_CLIENT_ID` | `support-graph-client-id` | research-notifications app's client ID |
| `GRAPH_CERT_THUMBPRINT` | `support-graph-cert-thumbprint` | SHA-1 thumbprint of that app's certificate, hex |
| `GRAPH_PRIVATE_KEY` | `support-graph-private-key` | The certificate's private key, PEM |

Optional plain env vars, all with working defaults: `SUPPORT_CLOSED_DATES` (temporary closures such as a vacation or conference, separated by semicolons, each a date or a range then `=` and the sentence the chat window shows: `2026-12-28..2026-12-30=Staff are at a conference.;2027-01-05=Team meeting.`; the chat window then shows the away notice that day; change it with `gcloud run services update justdata-testing --update-env-vars`, no code change needed; holidays come from `main/support/hours.py`, which follows the NCRC Employee Handbook holiday list and shows a weekend holiday on the Friday or Monday), `SUPPORT_STAFF_NAMES` (Slack user IDs and first names, `U123:Jay,U456:Michael`, added to the built-in list in `main/support/config.py`; the Slack app has no scope to look names up, so a new staff member needs an entry before their replies show a name), `SUPPORT_SLACK_CHANNEL` (default `C0AAHCK98A0`), `SUPPORT_MAILBOX` (default `research-notifications@ncrc.org`), `SUPPORT_FROM_ADDRESS` (Send-As address such as `research@ncrc.org`; unset sends as the mailbox) and `SUPPORT_SITE_URL` (the link in the email; defaults to the service's own URL). `GRAPH_CLIENT_SECRET` works as a fallback in place of the certificate, but isn't needed.

When an email setting is missing, the site logs one line that names the setting, never its value, and skips the email.

## Go-live runbook (Jay)

Commands are for Git Bash, run from any folder. Set these first:

```bash
PROJECT=justdata-ncrc
REGION=us-east1
SERVICE=justdata-testing
SECRETS="support-slack-bot-token support-slack-signing-secret support-graph-tenant-id support-graph-client-id support-graph-cert-thumbprint support-graph-private-key"
```

0. **Check before anything else.** Once Jad has added you as a collaborator, open https://api.slack.com/apps, choose JustData Bot, then **Event Subscriptions**. If it is already on and the Request URL points anywhere other than `https://justdata-testing-854699313651.us-east1.run.app/support/slack/events`, stop and ask Jad. A Slack app has only one events URL, and changing it would cut off whatever uses it now.

1. **Create the six secrets with placeholder values.** This must happen before the support chat PR merges to `testing`, because the deploy fails if a mounted secret doesn't exist. `unset` reads as off, so the deploy succeeds and chat stays off.
   ```bash
   for s in $SECRETS; do
     printf 'unset' | gcloud secrets create "$s" --project "$PROJECT" --replication-policy automatic --data-file=-
   done
   ```

2. **Grant the runtime service account read access to each secret.** The workflow doesn't pass `--service-account`, so justdata-testing keeps the account it already runs as. Look it up:
   ```bash
   RUNTIME_SA=$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format 'value(spec.template.spec.serviceAccountName)')
   [ -z "$RUNTIME_SA" ] && RUNTIME_SA="854699313651-compute@developer.gserviceaccount.com"   # empty means the default compute account
   echo "$RUNTIME_SA"
   for s in $SECRETS; do
     gcloud secrets add-iam-policy-binding "$s" --project "$PROJECT" \
       --member "serviceAccount:$RUNTIME_SA" --role roles/secretmanager.secretAccessor
   done
   ```

3. **Merge the support chat PR into `testing`.** The deploy mounts the placeholder secrets. Check that chat is still off: `curl -s -o /dev/null -w '%{http_code}\n' -X POST https://justdata-testing-854699313651.us-east1.run.app/support/slack/events` should print `404`.

4. **Add the real certificate values for the email.** Values are piped in or read from the existing key file, never typed into a new file. Replace the angle-bracket parts.
   ```bash
   printf '%s' '<tenant id>' | gcloud secrets versions add support-graph-tenant-id --project "$PROJECT" --data-file=-
   printf '%s' '<client id>' | gcloud secrets versions add support-graph-client-id --project "$PROJECT" --data-file=-
   openssl x509 -in '<path to the research-notifications .crt>' -noout -fingerprint -sha1 \
     | sed 's/.*=//; s/://g' | tr -d '\r\n' \
     | gcloud secrets versions add support-graph-cert-thumbprint --project "$PROJECT" --data-file=-
   gcloud secrets versions add support-graph-private-key --project "$PROJECT" --data-file='<path to the research-notifications .key>'
   ```

5. **Copy the Slack credentials into Secret Manager.** This step needs Jad to have added you as a collaborator. At https://api.slack.com/apps, open JustData Bot.
   - **OAuth & Permissions**: copy the **Bot User OAuth Token** (starts with `xoxb-`), then run:
     ```bash
     cat /dev/clipboard | tr -d '\r\n' | gcloud secrets versions add support-slack-bot-token --project "$PROJECT" --data-file=-
     ```
   - **Basic Information**, under **App Credentials**: click **Show** next to **Signing Secret**, copy it, then run:
     ```bash
     cat /dev/clipboard | tr -d '\r\n' | gcloud secrets versions add support-slack-signing-secret --project "$PROJECT" --data-file=-
     ```
   - Copy something harmless afterward so the secret doesn't sit on the clipboard.

6. **Redeploy so the service reads the new secret versions.** A one-line update starts a new revision without rebuilding:
   ```bash
   gcloud run services update "$SERVICE" --region "$REGION" --project "$PROJECT" --update-env-vars "SUPPORT_SECRETS_LOADED=$(date +%Y%m%d%H%M%S)"
   curl -s -o /dev/null -w '%{http_code}\n' -X POST https://justdata-testing-854699313651.us-east1.run.app/support/slack/events
   ```
   The `curl` should now print `401`: the endpoint is on and refuses an unsigned request. (The next workflow deploy drops `SUPPORT_SECRETS_LOADED`, which is harmless. The secrets stay.)

7. **Turn on Event Subscriptions** in JustData Bot at https://api.slack.com/apps.
   - **Event Subscriptions**: switch **Enable Events** on.
   - **Request URL**: `https://justdata-testing-854699313651.us-east1.run.app/support/slack/events`. It should show **Verified** within a few seconds.
   - **Subscribe to bot events**: **Add Bot User Event**, then `message.channels`.
   - **Save Changes**. If Slack shows a banner asking you to reinstall the app, follow it. With no new scopes it shouldn't ask.

8. **Invite the bot.** In #justdata-support, send `/invite @JustData Bot`.

9. **Test checklist.** Use a non-staff test account on the testing site.
   - [ ] Signed out: no chat button.
   - [ ] Signed in: the "Ask NCRC" button appears, and the panel shows the note about NCRC staff, business hours and not sharing sensitive information.
   - [ ] Send a message. A new thread appears in #justdata-support with name, organization, email, user type, page and `testing`.
   - [ ] Send a second message. It appears as a reply in the same thread.
   - [ ] Reply in the thread as a person. Within a few seconds it appears in the chat window as "<first name>, NCRC staff."
   - [ ] Reply starting with `//`. It does not appear on the site.
   - [ ] A reply from the Claude on-call bot in that thread does not appear on the site.
   - [ ] Within a minute of the first staff reply, the test account gets the email "NCRC staff replied to your JustData question" from the expected sender, with a link and without the reply text. Close or leave the tab for a few minutes first, since there is no email while the page is open and visible. A second reply sends no second email until the user has looked at the chat again.
   - [ ] On Your account, the Your data section mentions the Slack copy.
   - [ ] Delete the test account. Its conversation no longer appears in Firestore (`support_conversations_testing`). The Slack thread stays.

**To switch chat or email off again**, add an `unset` version to the relevant secret and repeat step 6. For example:
```bash
printf 'unset' | gcloud secrets versions add support-slack-bot-token --project "$PROJECT" --data-file=-
```
This turns the chat button off. Slack's events endpoint stays on as long as the signing secret is real, and it ignores threads the site didn't start.

## Contact doors: feedback form and Contact page

Besides the chat, two doors email the same channel (`justdata/main/support/contact.py`). Both work without the chat or the Slack bot.

- `POST /support/feedback` is for signed-in users (the Send feedback form in the early access banner).
- `POST /support/contact` is for anyone and is what the Contact page form now posts to. The footer, the sign-in window and the "not authorized" page link to the Contact page instead of showing research@ncrc.org.

Each one emails the channel's Slack address through the same Graph app as the notice email. The post is titled `JustData feedback from <name>` or `JustData contact from <name>`, opens with a staff note that a Slack thread reply does not reach the user, and ends with a `Reply to <name>` link. The link opens a draft to the user with the channel address in Bcc, so the staff member's reply is logged in the channel.

| Env var | Secret Manager name | Value |
|---|---|---|
| `SUPPORT_CHANNEL_EMAIL` | `support-channel-email` | #justdata-support's Slack email address. Treat it like a password: anyone who has it can post to the channel |
| `SUPPORT_FALLBACK_EMAIL` | `support-fallback-email` | Address or addresses (comma separated) that get the message only if the send to the channel fails |

Both secrets must exist before the next deploy of justdata-testing, because the workflow mounts them. `unset` is a valid placeholder for either. With `SUPPORT_CHANNEL_EMAIL` empty or a placeholder, both routes return 404 and the Contact page keeps its old mailto form. Spam guards: JSON only, a 2,000 character cap, address validation, a hidden `website` field that bots fill in, and a rate limit of 5 messages per hour per IP address when signed out and 20 per hour per user when signed in. A failed send to the channel goes to the fallback address marked `NOT POSTED TO SLACK`; if that fails too, the user sees a try-again message.

## Other environments

Testing and staging both have chat. Slack sends every staff reply to one address, the testing site's, and that site saves the reply to whichever site the conversation is on (`SupportStore.locate_thread`), so staging replies need the testing site to be up. Production has no Slack, Graph or support address secrets. Two things to settle before turning it on elsewhere:
- **Events URL:** JustData Bot can send events to only one URL.
- **CPU throttling:** The notice email is sent on a background thread after Slack gets its acknowledgment. justdata-testing runs with `--no-cpu-throttling`. On a service with CPU throttling, the email can be delayed until the next request.

## DataExplorer "report is ready" email

The "Email me when it's ready" button on DataExplorer's progress page sends through the same Graph app (`justdata/apps/dataexplorer/report_email.py`). The button appears only where the four `GRAPH_*` settings are real. Switching the notice email off switches this off too.

Run `scripts/setup-report-email-queue.sh` once to create the Cloud Tasks queue that restarts a report lost when its server shuts down. Without the queue, emails still go out when a report finishes on its own.
