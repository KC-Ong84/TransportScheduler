# GAP Transport Scheduler: My Bookings actions and vehicle-only calendar

Patched on the latest hourly-start/duration `transport_app.py`. Preserve existing `gap_location_capacity_master.csv` in GitHub.

## My Bookings
- Lists bookings for the authenticated Production/Purchasing user; Scheduler/Admin may select a requestor.
- Full selected-booking details include requestor, department, vehicle type/number, transporter, PO/container, cargo, booking period, duration, assigned lane/bay, delivery and booking status, and rejection remark.
- Editing: booking description, vehicle number, transporter, PO/container, cargo only. No changes to date, start time, duration, vehicle type, department, requestor, or allocation.
- Cancellation: explicit confirmation, changes Booking Status to existing `Cancelled` label. Capacity is released because Cancelled is excluded from active capacity calculations.
- Both actions limited to Submitted/Confirmed bookings at least 24 hours before start. Ownership and status are revalidated from monday.com immediately before writes. Scheduler/Admin retain privileged access.
- Rejection reasons remain visible, using Rejection Remark or monday.com Updates fallback.

## Slot Calendar
- Filter by vehicle type and role, no duration selector.
- Day: 09:00-21:00 hourly occupancy snapshots. Week: hour rows x weekday columns. Month: daily available/full/bookable-hour summary.
- 1/3/24-hour reservations occupy all overlapping hourly cells; the 24-hour-ahead rule marks earlier hours Not bookable. Scheduler/Admin retain the booking-details section.
- Hourly availability is a snapshot, not a promise that any 3-hour or 24-hour request beginning then can fit; booking form still validates the entire requested interval and stakeholder allocation.

## Deployment and testing
Replace `transport_app.py`; `gap_capacity_engine.py` is included unchanged. Keep the approved capacity CSV and Streamlit Secrets unchanged.

Test with a staging monday.com board: edit own booking, reject edit of someone else's booking, cancel and verify capacity release, deny cancellation inside 24 hours, verify rejected reason and overnight calendar occupancy. Python syntax and offline FCFS tests passed; live monday.com mutations and OAuth were not tested.
