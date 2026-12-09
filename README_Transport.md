# Incoming Transport | Streamlit Community Cloud + monday.com

## Deployment
1. Upload `transport_app.py` and `requirements.txt` to your GitHub repository.
2. In Streamlit Community Cloud deploy with entrypoint `transport_app.py`.
3. App settings > Secrets: paste this TOML (replace placeholders):

```toml
MONDAY_API_TOKEN = "YOUR_MONDAY_API_TOKEN"
MONDAY_BOARD_ID = "YOUR_NUMERIC_BOARD_ID"
SCHEDULER_PIN = "LONG_PRIVATE_SCHEDULER_PASSWORD"
GATE_PIN = "LONG_PRIVATE_GATE_PASSWORD"
ADMIN_PIN = "LONG_PRIVATE_ADMIN_PASSWORD"
```

Do not commit a `secrets.toml` file to GitHub. No Entra login, PostgreSQL, or `DATABASE_URL` is required.

## Board compatibility
Expected original columns: Booking Status, Department, Requestor, Transporter Company, Transport Mode, Vehicle Number, Planned Arrival Date, Planned Timeslot, Scheduled Date, Cargo / Purpose, PO / Container No, Assigned Bay / Area, Actual Arrival Time, Delivery Status, Actual Departure Time. Add `Rejection Remark` (Text/Long Text) to enable rejection. Add `App Requestor Email` (Text) to support My bookings filtering. Set Booking Status labels `Submitted`, `Confirmed`, `Rejected`. Gate timestamp columns must be Date columns with time enabled, and Delivery Status must support `Completed` if used. Check all live board types and status labels before first write.

## Important limitations
- **No login:** shared PINs restrict scheduler, gate, and roster pages. They are not individual identity verification. Management dashboard, booking lists, and other pages are available to anyone with access to the app URL. Keep deployment access restricted and use strong, separate PINs. Shared PINs can be shared and are not resistant to repeated guessing; production use should add authentication or server-side rate limiting.
- **No PostgreSQL:** the app rereads monday.com immediately before submission and approval, but these checks are **not atomic**. Two simultaneous submissions or other monday.com writers may exceed the three-booking cap. Do not claim a hard 3-slot guarantee. For a strict limit, centralize all writers behind a transactional booking service. Existing monday.com automations/direct edits can bypass checks.
- `Submitted` and `Confirmed` reserve capacity; `Rejected` and `Cancelled` do not. A booking occupies `[start, start+1 hour)`. The app rejects a booking if any overlapping instant is at capacity. Start choices 09:00 through 20:45, in 15-minute increments.
- `Requestor` may be a monday People column; a free-form name cannot be safely written to that type. `App Requestor Email` is recommended for attribution, but it is unverified without login.
- Notifications are a placeholder; there are no persistent cross-user alerts. Slot reassignment and editable booking times are not implemented.
- The app was syntax-checked, but no live monday.com API calls were made. Test on a copy of the board before production use.

## Live availability on the booking page
Changing the date or start time triggers a Streamlit rerun and a fresh monday.com board read. The page shows overlapping records and the minimum free capacity across the whole proposed hour, and disables Submit when full. The app rereads the board immediately before writing. This is still not an atomic concurrency guarantee.

## Fix for existing bookings not counted
The app now parses the raw ISO `value` of Planned Arrival Date rather than the localized `text` display (e.g. `Dec 10, 2026`), then parses the Planned Timeslot dropdown label. This pair is authoritative even when Scheduled Date is blank. A record with an active status and known planned date but an unreadable timeslot blocks new submissions for that date instead of silently reporting free capacity.

## Requestor selection from monday.com users
The booking form now queries the monday.com account's users (API token needs `users:read`), displays names/emails in a dropdown, and writes the selected user's **numeric monday ID** into the existing Requestor People column. If Requestor is a text column, it writes the selected name. If `App Requestor Email` exists, the selected user's email is also saved there. Without login, anyone with app access can select another user; selection does not prove identity. The user list is read when the booking page reruns and is not hard-coded.

## User API compatibility fix
Removed unsupported `is_pending` and `enabled` fields from the monday.com users query. The requestor dropdown now asks only for `id`, `name`, and `email`.
