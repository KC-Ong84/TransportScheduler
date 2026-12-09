# Incoming Transport | Streamlit + monday.com

## Files
- `transport_app.py`: Streamlit application, real pages via `?page=...`, role-based sidebar, booking, capacity, approval, gate, dashboard.
- `requirements_transport.txt`: dependencies.

## Setup
1. Create a Python 3.11+ environment, install `pip install -r requirements_transport.txt`.
2. Set `.streamlit/secrets.toml` (do not commit secrets):

```toml
MONDAY_API_TOKEN = "YOUR_SERVICE_ACCOUNT_TOKEN"
MONDAY_BOARD_ID = "YOUR_BOOKING_BOARD_ID"
MONDAY_ROSTER_BOARD_ID = "YOUR_ROSTER_BOARD_ID"
ADMIN_EMAILS = "your.admin@company.com"
DATABASE_URL = "postgresql://user:password@host:5432/dbname?sslmode=require"

[auth]
redirect_uri = "https://YOUR-APP-URL/oauth2callback"
cookie_secret = "LONG_RANDOM_SECRET"
client_id = "YOUR_OIDC_CLIENT_ID"
client_secret = "YOUR_OIDC_CLIENT_SECRET"
server_metadata_url = "https://YOUR_IDP/.well-known/openid-configuration"
```

3. Configure an OIDC identity provider (e.g. Entra ID) for Streamlit login. Ensure the identity token includes `email` and `name` claims. Configure the callback URL with the identity provider.
4. Create a monday.com roster board with `Email` (email or text) and `Role` (status or dropdown) columns. Role labels: `booker`, `scheduler`, `gate/yard`, `management`, `admin`. Only authorized monday administrators should edit the roster.
5. Ensure the booking board has the exact column titles in the supplied export. Add `Rejection Remark` (long text) for rejection audit. Add an `App Requestor Email` text column for secure ownership filtering; existing items require backfilling.
6. Ensure Booking Status labels exist: `Submitted`, `Confirmed`, `Rejected` (and optionally `Cancelled`). Ensure Delivery Status has `Completed` if gate updates are enabled. Verify date/time columns' types and status labels on the live board.
7. Start with `streamlit run transport_app.py`.

## Design decisions and limits
- monday.com is the system of record. The app queries the full board on every rerun and **again under a shared PostgreSQL advisory transaction lock** before booking or approval. This serializes writes from this app across replicas. It does **not** protect against monday.com forms, automations, API integrations, or direct board edits that bypass this lock. For an absolute terminal-wide guarantee, all booking writers must use the same controlled service or a transactional booking database. Disable conflicting monday.com capacity automations only after parallel testing.
- A one-hour booking occupies the half-open interval `[start,start+60 minutes)`. Pending `Submitted` and `Confirmed` reserve capacity. Rejected/Cancelled do not. The app blocks a booking if occupancy reaches 3 at **any point** during its one-hour window.
- Starts are 09:00 through 20:45 on a 15-minute grid. This implements a 09:00-21:00 *start-time* rule, not a hard 21:00 departure cutoff. Adjust `times` if the last hour must finish by 21:00.
- The board export includes `Planned Arrival Date`, `Planned Timeslot`, and `Scheduled Date`. Existing records are parsed from Scheduled Date first and then the date/slot pair. The latter is the canonical compatibility fallback. `Scheduled Date` is written only if the column exists.
- The supplied export's `Requestor` appears to be a monday People column. The app intentionally does not forge a People ID. Set up a secure mapping of authenticated email to monday user ID to populate it. `My bookings` filters the `App Requestor Email` column against the authenticated email; the app populates this field when the column exists. Existing bookings require backfilling.
- The app uses OIDC for user identity and a monday roster board for authorization. Never use an editable email field as proof of identity. Authorization is checked on each rerun.
- Session notifications are not persistent and do not deliver cross-user approval notifications. Implement a monday notification/event board or a backend notification service for the full requirement.
- Dashboard on-time is defined as arrival <= 15 minutes after scheduled start; this definition is an explicit assumption. Arrival compliance is arrival recorded / past confirmed bookings. Missing timestamps are excluded from average turnaround.
- Approval currently does not reschedule time; it can update bay. A safe reschedule needs a date/time edit form and revalidation under the same lock.
- monday.com API mutations are not database transactions. If a monday mutation times out after success, inspect the board before retrying. Never blindly resubmit.
- Use a service account token with minimum board permissions; never expose it in the browser or source control.
- Date columns with time must be supported by the actual board type. If `Actual Arrival Time` / `Actual Departure Time` are not Date columns with time enabled, change them before live use.
- No live monday.com writes were made during generation. Test on a copy of the board first.
