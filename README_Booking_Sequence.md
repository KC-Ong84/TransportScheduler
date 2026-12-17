# GAP Transport Scheduler UI update

Patched the latest hourly-start/duration application without replacing its OAuth, role authorization, capacity engine or approval logic.

## Booking form
Order: Vehicle Type -> Arrival Date -> Planned Start Time (09:00 to 21:00) -> Booking Duration (vehicle-dependent).
The screen now displays the full calculated booking period, including the next-day end of 24-hour bookings. Instructions mention vehicle-dependent duration and 24-hour advance booking. Removed the aggregate-capacity and shared-location explanations.

## Displays and calendar
- General booking table and the calendar's lower Booking details table now show Start, End and Duration.
- Slot Calendar shows Start Time, Duration and calculated End, not a legacy Timeslot range. Its lower booking list includes bookings that overlap the selected days, including those starting the previous day.
- Removed the footer about hidden locations.

## My Bookings
- Displays Rejection reason for rejected bookings.
- Uses the existing monday.com Rejection Remark column if populated; otherwise reads the reason from the item's Updates feed (requires read permission).
- New rejections also populate Rejection Remark when the column exists, while retaining the existing Updates message.

## Deploy
Replace `transport_app.py` with the included file. `gap_capacity_engine.py` is included unchanged for completeness. Keep the approved `gap_location_capacity_master.csv` already in GitHub; no master CSV is included here.

Python syntax and offline FCFS regression tests passed. Live monday.com API and OAuth workflows were not tested. Keep a rollback copy and test rejected-booking display, cross-midnight calendar, and one test booking before production rollout.
