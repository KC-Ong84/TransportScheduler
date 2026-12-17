# GAP Transport Scheduler: combination-level validation patch

Based on the attached LocationAware Staging `transport_app.py`. This is a **staging deliverable**, not a production-approved release.

## Included changes
- Uses the existing Planned Arrival Date and Planned Timeslot to derive start, end and duration, including `Whole Day` = midnight-to-midnight next day. No Booking Duration or Booking End columns are needed.
- Requires `Assigned Lane` as a monday.com Dropdown. The exact labels must match the approved assignment workbook. `Assigned Bay / Area` must be a Dropdown or Status column.
- Scheduler sees only lane/location combinations matching the saved booking stakeholder, vehicle type and duration, with available physical capacity.
- Revalidates against fresh monday.com bookings immediately before approval; writes the selected exact Lane and Location together.
- Bookers see aggregate compatible capacity across locations, but booking is blocked if no stakeholder-permitted physical assignment is available.
- Confirmed historical bookings missing a lane or location, or active bookings with invalid timeslot/vehicle, fail closed.
- Retains hybrid OAuth, role PINs, verified requestor, calendars, approval/rejection, and board caching from the uploaded baseline.

## Required deployment files
1. Replace `transport_app.py`.
2. Add `gap_capacity_engine.py`.
3. Replace the included **empty capacity-master template** with the complete, approved 38-row `gap_location_capacity_master.csv` from the previous staging ZIP. **The source workbook is not attached in this turn and the earlier master could not be recovered into the current workspace. Do not deploy with the empty template.**
4. Keep `requirements.txt` and Streamlit Secrets unchanged.

## Mandatory checks before live deployment
- Validate all 38 master rows, exact lane names, location names, stakeholder values, vehicle types, durations, capacities, and Shared Capacity setting.
- Configure exact `Assigned Lane` and `Assigned Bay / Area` labels in monday.com.
- Backfill old confirmed bookings with both Lane and Location; all active bookings must have valid Planned Timeslot labels.
- Test Purchasing Truck Warehouse 1 capacity 1, Warehouse 2, invalid FP Tank/Lane combinations, shared ISO Tank/Road Tanker contention, 3-hour overlap and Whole Day overlap.
- Fresh pre-write reads reduce staleness but **do not provide an atomic reservation lock** across simultaneous submissions.
- Live monday.com API and OAuth tests have not been performed.
