# Incoming Transport: role-based Streamlit update

Replace `transport_app.py` in GitHub with the supplied file. Keep `requirements.txt` with streamlit, requests, pandas.

## Streamlit Cloud Secrets
```toml
MONDAY_API_TOKEN = "YOUR_TOKEN"
MONDAY_BOARD_ID = "YOUR_BOARD_ID"
PRODUCTION_PIN = "STRONG_PRODUCTION_PASSWORD"
PURCHASING_PIN = "STRONG_PURCHASING_PASSWORD"
SCHEDULER_PIN = "STRONG_SCHEDULER_PASSWORD"
GATE_PIN = "STRONG_GATE_PASSWORD"
ADMIN_PIN = "STRONG_ADMIN_PASSWORD"
```

## Role access
- Production / Purchasing: Book transport, My bookings, Slot calendar. Calendar additionally requires Scheduler PIN, as requested.
- Scheduler: Book transport, My bookings, Slot calendar, Pending approvals, Today's arrivals.
- Gate: Today's arrivals only.
- Admin: all operational pages plus Dashboard (admin-only).
- Login is a PIN role gateway, not a Microsoft login. Role is session-only; logout clears access. Direct URL page parameters cannot bypass allowed menus.
- The former Home statistics and KPI dashboard are consolidated under Admin Dashboard. Initial login opens the appropriate landing page (Book transport for bookers, Pending approvals for Scheduler, arrivals for Gate, Dashboard for Admin).

## Other changes
- Sidebar uses button callbacks and session state rather than a radio/URL feedback loop.
- Active monday users only via users(status:[ACTIVE]); requires users:read scope.
- Rejection reasons are posted to the item Updates feed via create_update; requires updates:write scope. The rejection status is changed first; if the update fails, the app reports partial success.
- Slot calendar offers day (15-minute grid), week (15-minute by seven days), month (booking counts and peak concurrent).
- My bookings uses existing Requestor People IDs; no new email column required.
- Existing booking details table is hidden from the booking form; live capacity and final recheck remain.

## Constraints
- Shared PINs do not authenticate individuals. Anyone knowing a PIN can impersonate that role. Calendar access for Production/Purchasing requires an additional Scheduler PIN even though the menu is visible.
- monday.com remains the system of record. Capacity rechecks are not atomic; simultaneous submissions and direct monday.com edits may exceed three bookings.
- No live monday.com API call was made during creation. Test on a copy of the board first.

## Contrast-only patch
Fixed sidebar buttons that displayed near-white text on white backgrounds. Sidebar now uses dark blue buttons with white text, clear borders, hover and focus states. Main app remains light with dark form labels. All role, booking, approval, monday.com, and calendar logic is unchanged.
