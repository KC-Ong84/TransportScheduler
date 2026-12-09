# Incoming Transport: monday.com team-filtered requestors

Replace `transport_app.py` in your GitHub repository with the supplied file. Keep `requirements.txt` and your existing Streamlit Secrets unchanged.

## Booking form requestor dropdown
- **Purchasing** role: active, enabled, non-view-only, non-guest users who belong to `GAP Procurement Team`.
- **Production** role: active, enabled, non-view-only, non-guest users in the union of both teams whose names start `GAP Production Team -` (includes Edit and View variants). Duplicate members are shown only once.
- **Scheduler / Admin**: all active, enabled, non-view-only, non-guest users, irrespective of team. They can choose the booking department separately.
- Team membership is fetched live from monday.com on each booking page rerun, not hardcoded to specific users. If no matching team or eligible members are found, submission is disabled instead of falling back to all users.
- Both the `users:read` and `teams:read` monday.com API scopes are needed.

**Note:** This is a role-based dropdown filter, not personal authentication. Shared role PINs do not prove a requestor's identity. The screenshot truncates the second Production team name, so the prefix `GAP Production Team -` is used deliberately. Verify that no unrelated teams share this prefix.

No other booking-capacity, approval, calendar, navigation, or contrast logic was intentionally changed. Python syntax was checked; live monday.com team responses have not been tested.
