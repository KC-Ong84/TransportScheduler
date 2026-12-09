"""Incoming Transport: Streamlit front end, monday.com system of record.
Run: streamlit run transport_app.py
See README_Transport.md for configuration and operational constraints.
"""
import json
import os
import re
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

TZ = ZoneInfo('Asia/Singapore')
CAPACITY = 3
ACTIVE = {'Submitted', 'Confirmed', 'Approved'}
STATUS_PENDING = 'Submitted'
STATUS_APPROVED = 'Confirmed'
PAGES = ['Home', 'Book transport', 'Slot calendar', 'My bookings', "Today's arrivals", 'Pending approvals', 'Dashboard', 'Roster', 'Notifications']
ROLE_PAGES = {
    'booker': {'Home', 'Book transport', 'Slot calendar', 'My bookings', 'Notifications'},
    'scheduler': {'Home', 'Slot calendar', 'My bookings', 'Pending approvals', 'Notifications'},
    'gate/yard': {'Home', 'Slot calendar', "Today's arrivals", 'Notifications'},
    'management': {'Home', 'Slot calendar', 'Dashboard', 'Notifications'},
    'admin': set(PAGES),
}
FIELD_ALIASES = {
    'status': ['Booking Status'], 'department': ['Department'], 'requestor': ['Requestor'],
    'transporter': ['Transporter Company'], 'mode': ['Transport Mode'],
    'vehicle': ['Vehicle Number'], 'date': ['Planned Arrival Date'],
    'slot': ['Planned Timeslot'], 'scheduled': ['Scheduled Date'],
    'cargo': ['Cargo / Purpose'], 'po': ['PO / Container No'],
    'bay': ['Assigned Bay / Area'], 'arrival': ['Actual Arrival Time'],
    'delivery': ['Delivery Status'], 'departure': ['Actual Departure Time'],
    'remark': ['Rejection Remark', 'Approval Remark'], 'requestor_email': ['App Requestor Email'],
}

st.set_page_config(page_title='Incoming Transport', page_icon='🚚', layout='wide')
st.markdown('''<style>
.stApp {background:linear-gradient(135deg,#f4f7fc,#eef2f8);color:#1e293b}
[data-testid="stSidebar"] {background:#192132}
[data-testid="stSidebar"] * {color:#f4f7ff}
[data-testid="stMetric"],div[data-testid="stVerticalBlockBorderWrapper"] {border-radius:18px}
.stButton button {border-radius:12px}
.block-container {padding-top:1.7rem;max-width:1450px}
</style>''', unsafe_allow_html=True)


def secret(key, default=''):
    try:
        return st.secrets.get(key, os.getenv(key, default))
    except Exception:
        return os.getenv(key, default)


class MondayError(RuntimeError):
    pass


def api(query, variables=None):
    token = secret('MONDAY_API_TOKEN')
    if not token:
        raise MondayError('MONDAY_API_TOKEN is not configured.')
    try:
        response = requests.post('https://api.monday.com/v2', json={'query': query, 'variables': variables or {}},
                                 headers={'Authorization': token, 'Content-Type': 'application/json', 'API-Version': '2026-10'}, timeout=25)
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise MondayError(f'monday.com request failed: {exc}') from exc
    if data.get('errors'):
        raise MondayError('; '.join(str(x.get('message', x)) for x in data['errors']))
    return data['data']


def board_id():
    value = secret('MONDAY_BOARD_ID')
    if not str(value).isdigit():
        raise MondayError('Set numeric MONDAY_BOARD_ID in Streamlit secrets.')
    return str(value)


def board_snapshot(bid):
    query = '''query($id:[ID!]) {boards(ids:$id){id name columns{id title type settings_str} groups{id title}
      items_page(limit:500){cursor items{id name url creator_id created_at column_values{id text value type}}}}}'''
    data = api(query, {'id': [bid]})
    boards = data.get('boards', [])
    if not boards:
        raise MondayError('Booking board is inaccessible.')
    b = boards[0]
    page = b['items_page']
    items = list(page['items'])
    cursor = page['cursor']
    while cursor:
        next_page = api('query($c:String!){next_items_page(cursor:$c,limit:500){cursor items{id name url creator_id created_at column_values{id text value type}}}}', {'c': cursor})['next_items_page']
        items.extend(next_page['items'])
        cursor = next_page['cursor']
    return b, items


def colmap(board):
    by_title = {c['title'].strip().casefold(): c for c in board['columns']}
    return {key: next((by_title[x.casefold()] for x in aliases if x.casefold() in by_title), None)
            for key, aliases in FIELD_ALIASES.items()}


def get_col(item, col):
    if not col:
        return {'text': '', 'value': None}
    return next((x for x in item['column_values'] if x['id'] == col['id']), {'text': '', 'value': None})


def text(item, cols, key):
    return get_col(item, cols.get(key)).get('text') or ''


def parse_dt(value):
    if not value:
        return None
    try:
        if isinstance(value, dict):
            if value.get('date'):
                value = value['date'] + ('T' + value['time'] if value.get('time') else '')
            else:
                return None
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed.replace(tzinfo=TZ) if parsed.tzinfo is None else parsed.astimezone(TZ)
    except (ValueError, TypeError):
        return None


def booking_start(item, cols):
    raw = get_col(item, cols.get('scheduled'))
    try:
        v = json.loads(raw.get('value') or '{}')
    except ValueError:
        v = {}
    dt = parse_dt(v) or parse_dt(raw.get('text'))
    # A date-only Scheduled Date must not override the selected timeslot.
    if dt and (isinstance(v, dict) and v.get('time') or 'T' in str(raw.get('text') or '')):
        return dt
    day = text(item, cols, 'date')
    slot = text(item, cols, 'slot')
    match = re.search(r'(\d{1,2}):(\d{2})', slot)
    try:
        return datetime.combine(date.fromisoformat(day[:10]), time(int(match.group(1)), int(match.group(2))), TZ) if match else None
    except (ValueError, TypeError):
        return None


def rows(items, cols):
    result = []
    for it in items:
        start = booking_start(it, cols)
        result.append({'id': it['id'], 'name': it['name'], 'url': it.get('url', ''), 'creator_id': str(it.get('creator_id') or ''),
                       'status': text(it, cols, 'status'), 'department': text(it, cols, 'department'),
                       'requestor': text(it, cols, 'requestor'), 'requestor_email': text(it, cols, 'requestor_email'), 'transporter': text(it, cols, 'transporter'),
                       'mode': text(it, cols, 'mode'), 'vehicle': text(it, cols, 'vehicle'),
                       'cargo': text(it, cols, 'cargo'), 'po': text(it, cols, 'po'),
                       'bay': text(it, cols, 'bay'), 'delivery': text(it, cols, 'delivery'),
                       'arrival': booking_start_value(it, cols, 'arrival'),
                       'departure': booking_start_value(it, cols, 'departure'), 'start': start})
    return result


def booking_start_value(item, cols, key):
    v = get_col(item, cols.get(key))
    try:
        obj = json.loads(v.get('value') or '{}')
    except ValueError:
        obj = {}
    return parse_dt(obj) or parse_dt(v.get('text'))


def occupancy(bookings, start, exclude_id=None):
    """Maximum occupancy anywhere in [start,start+1h), including rolling overlaps."""
    end = start + timedelta(hours=1)
    intervals = [(r['start'], r['start'] + timedelta(hours=1)) for r in bookings
                 if r['status'] in ACTIVE and r['start'] and r['id'] != exclude_id
                 and r['start'] < end and r['start'] + timedelta(hours=1) > start]
    # Existing start/end boundaries are sufficient for an exact sweep.
    points = sorted({start, end} | {max(start, a) for a, b in intervals} | {min(end, b) for a, b in intervals})
    return max((sum(a <= p < b for a, b in intervals) for p in points if p < end), default=0)


def write_values(bid, item_id, values):
    return api('mutation($b:ID!,$i:ID!,$v:JSON!){change_multiple_column_values(board_id:$b,item_id:$i,column_values:$v){id}}',
               {'b': bid, 'i': str(item_id), 'v': json.dumps(values)})


def create_item(bid, name, values):
    return api('mutation($b:ID!,$n:String!,$v:JSON!){create_item(board_id:$b,item_name:$n,column_values:$v){id url}}',
               {'b': bid, 'n': name, 'v': json.dumps(values)})['create_item']


def value_for(col, value):
    typ = col['type']
    if typ == 'status':
        return {'label': str(value)}
    if typ == 'dropdown':
        return {'labels': [str(value)]}
    if typ == 'date':
        if isinstance(value, datetime):
            return {'date': value.strftime('%Y-%m-%d'), 'time': value.strftime('%H:%M:%S')}
        return {'date': value.isoformat() if isinstance(value, date) else str(value)}
    if typ == 'long_text':
        return {'text': str(value)}
    return str(value)


def values_for(cols, fields):
    output = {}
    for key, value in fields.items():
        col = cols.get(key)
        if col and value is not None:
            output[col['id']] = value_for(col, value)
    return output


@contextmanager
def capacity_lock():
    """Serialize ALL app booking/approval writes across instances, not just a process lock."""
    url = secret('DATABASE_URL')
    if not url:
        raise MondayError('DATABASE_URL is required for safe booking writes. See README.')
    try:
        import psycopg
        with psycopg.connect(url, connect_timeout=8) as conn:
            with conn.transaction():
                conn.execute('SELECT pg_advisory_xact_lock(%s)', (783004221,))
                yield
    except ImportError as exc:
        raise MondayError('Install psycopg[binary] from requirements.txt.') from exc


def live_rows():
    b, items = board_snapshot(board_id())
    return b, colmap(b), rows(items, colmap(b))


def identity():
    """Streamlit OIDC identity; never trust a user-entered email for authorization."""
    try:
        if not st.user.is_logged_in:
            st.info('Sign in using the configured company identity provider.')
            if st.button('Sign in'):
                st.login()
            st.stop()
        email = str(st.user.get('email', '')).strip().lower()
        name = str(st.user.get('name', email))
        if not email:
            st.error('Your identity provider did not supply an email claim.')
            st.stop()
        return email, name
    except AttributeError:
        st.error('Configure Streamlit OIDC authentication (see README).')
        st.stop()


def roster_role(email):
    admins = {x.strip().lower() for x in str(secret('ADMIN_EMAILS')).split(',') if x.strip()}
    if email in admins:
        return 'admin'
    roster_id = secret('MONDAY_ROSTER_BOARD_ID')
    if not roster_id:
        return None
    b, items = board_snapshot(str(roster_id))
    email_col = next((c for c in b['columns'] if c['title'].casefold() == 'email'), None)
    role_col = next((c for c in b['columns'] if c['title'].casefold() == 'role'), None)
    if not email_col or not role_col:
        raise MondayError('Roster board needs Email and Role columns.')
    for it in items:
        cell = get_col(it, email_col)
        raw = cell.get('text', '').lower()
        try:
            obj = json.loads(cell.get('value') or '{}')
            raw = (obj.get('email') or raw).lower()
        except ValueError:
            pass
        if raw == email:
            role = get_col(it, role_col).get('text', '').lower().strip()
            return role if role in ROLE_PAGES else None
    return None


def table(data):
    if not data:
        st.info('No matching bookings.')
        return
    df = pd.DataFrame([{'Booking': x['name'], 'Date / start': x['start'].strftime('%d %b %Y %H:%M') if x['start'] else 'Missing',
                        'Status': x['status'], 'Department': x['department'], 'Vehicle': x['vehicle'],
                        'Transporter': x['transporter'], 'Bay': x['bay'], 'monday ID': x['id']} for x in data])
    st.dataframe(df, hide_index=True, use_container_width=True)


def navigate(page):
    st.query_params['page'] = page
    st.rerun()


def notice(message):
    st.session_state.setdefault('notices', []).append((datetime.now(TZ).isoformat(), message))


try:
    email, display_name = identity()
    role = roster_role(email)
    if not role:
        st.error('No authorized role is assigned to your email. Contact the transport app administrator.')
        st.stop()
    bid = board_id()
    board, cols, data = live_rows()
except MondayError as exc:
    st.error(str(exc))
    st.stop()

required = ['status', 'department', 'transporter', 'mode', 'vehicle', 'date', 'slot', 'cargo', 'po']
missing = [key for key in required if not cols.get(key)]
if missing:
    st.error('Missing booking board columns: ' + ', '.join(missing))
    st.stop()

with st.sidebar:
    st.title('🚚 Incoming Transport')
    st.caption('Terminal booking')
    st.write(f'**{display_name}**')
    st.caption(f'{role.title()} · {email}')
    allowed = [p for p in PAGES if p in ROLE_PAGES[role]]
    current = st.query_params.get('page', 'Home')
    if current not in allowed:
        current = 'Home'
    selected = st.radio('Navigate', allowed, index=allowed.index(current))
    if selected != current:
        navigate(selected)
    if st.button('🔄 Refresh from monday.com'):
        st.rerun()
    if st.button('Sign out'):
        st.logout()

st.title(current)
st.caption(f'{board["name"]} · Live monday.com data · Singapore time')
now = datetime.now(TZ)

if current == 'Home':
    st.subheader(f'Welcome, {display_name}')
    a, b, c, d = st.columns(4)
    a.metric('Active bookings', sum(x['status'] in ACTIVE for x in data))
    b.metric('Pending approvals', sum(x['status'] == STATUS_PENDING for x in data))
    c.metric('Today planned', sum(x['start'] and x['start'].date() == now.date() for x in data))
    d.metric('Available now', max(0, CAPACITY - occupancy(data, now)))
    st.subheader('Quick access')
    options = [x for x in ['Book transport', 'Slot calendar', "Today's arrivals", 'Pending approvals', 'Dashboard'] if x in allowed]
    buttons = st.columns(min(3, len(options))) if options else []
    for idx, p in enumerate(options):
        if buttons[idx % len(buttons)].button(p, key='home_'+p, use_container_width=True):
            navigate(p)
    st.subheader('Upcoming bookings')
    table(sorted([x for x in data if x['start'] and x['start'] >= now and x['status'] in ACTIVE], key=lambda x: x['start'])[:12])

elif current == 'Book transport':
    st.write('Bookings require at least 24 hours notice. Select a 15-minute start; each booking occupies one hour.')
    left, right = st.columns([1, 1])
    with left:
        with st.form('new_booking'):
            dept = st.selectbox('Department', ['Production', 'Purchasing'])
            mode = st.selectbox('Transport mode', ['Road Tanker', 'ISO Tank', 'Container', 'Flexibag', 'Truck'])
            vehicle = st.text_input('Vehicle number')
            transporter = st.text_input('Transporter company')
            arrival_day = st.date_input('Planned arrival date', value=now.date()+timedelta(days=2))
            times = [time(h, m) for h in range(9, 21) for m in (0, 15, 30, 45)]
            start_time = st.selectbox('Start time (one-hour window)', times, format_func=lambda t: t.strftime('%H:%M'))
            po = st.text_input('PO / container number')
            cargo = st.text_area('Cargo / purpose')
            description = st.text_input('Booking description', placeholder='e.g. Base oil delivery')
            submit = st.form_submit_button('Submit booking', type='primary')
    proposed = datetime.combine(arrival_day, start_time, TZ)
    with right:
        used = occupancy(data, proposed)
        st.metric('Remaining concurrent capacity', max(0, CAPACITY-used), f'{used} / {CAPACITY} occupied')
        if proposed < now + timedelta(hours=24):
            st.warning('This slot is less than 24 hours away.')
        if used >= CAPACITY:
            st.error('This hour overlaps a fully occupied period.')
        st.info(f'Proposed window: {proposed:%d %b %Y %H:%M} to {(proposed+timedelta(hours=1)):%H:%M}')
    if submit:
        if not all([vehicle.strip(), transporter.strip(), po.strip(), cargo.strip(), description.strip()]):
            st.error('Complete all booking fields.')
        elif proposed < datetime.now(TZ) + timedelta(hours=24):
            st.error('Booking must be at least 24 hours in advance.')
        elif start_time.minute % 15:
            st.error('Start time must align to 15 minutes.')
        else:
            try:
                with capacity_lock():
                    fresh_board, fresh_cols, fresh_data = live_rows()
                    if occupancy(fresh_data, proposed) >= CAPACITY:
                        raise MondayError('Slot just filled. Refresh and choose another time.')
                    fields = {'status': STATUS_PENDING, 'department': dept, 'transporter': transporter.strip(),
                              'mode': mode, 'vehicle': vehicle.strip(), 'date': arrival_day,
                              'slot': f'{start_time:%H:%M} - {(proposed+timedelta(hours=1)):%H:%M}',
                              'scheduled': proposed, 'cargo': cargo.strip(), 'po': po.strip(), 'requestor_email': email}
                    # People columns must use monday user IDs, not free-form display names.
                    created = create_item(bid, description.strip(), values_for(fresh_cols, fields))
                notice(f'Booking {created["id"]} submitted.')
                st.success(f'Booking submitted to monday.com: {created["id"]}')
                st.link_button('Open in monday.com', created['url'])
            except MondayError as exc:
                st.error(str(exc))

elif current == 'Slot calendar':
    day = st.date_input('View date', now.date())
    grid = []
    for h in range(9, 22):
        for m in (0, 15, 30, 45):
            if h == 21 and m > 0:
                continue
            t = datetime.combine(day, time(h, m), TZ)
            occupied = sum(x['status'] in ACTIVE and x['start'] and x['start'] <= t < x['start']+timedelta(hours=1) for x in data)
            grid.append({'Time': t.strftime('%H:%M'), 'Occupied': occupied, 'Free': max(0, CAPACITY-occupied),
                         'Bookings': ', '.join(x['vehicle'] or x['name'] for x in data if x['status'] in ACTIVE and x['start'] and x['start'] <= t < x['start']+timedelta(hours=1))})
    st.dataframe(pd.DataFrame(grid), hide_index=True, use_container_width=True)
    st.subheader('Bookings on this date')
    table(sorted([x for x in data if x['start'] and x['start'].date() == day], key=lambda x: x['start']))

elif current == 'My bookings':
    mine = [x for x in data if x['requestor_email'].strip().lower() == email]
    if not cols.get('requestor_email'):
        st.warning('Add an App Requestor Email text column to enable secure My bookings filtering. Existing items need backfilling.')
    table(mine)

elif current == 'Pending approvals':
    pending = sorted([x for x in data if x['status'] == STATUS_PENDING], key=lambda x: x['start'] or now)
    table(pending)
    if pending:
        selected_id = st.selectbox('Booking to review', [x['id'] for x in pending], format_func=lambda x: next(f'{r["name"]} · {r["vehicle"]} · {r["start"]}' for r in pending if r['id'] == x))
        booking = next(x for x in pending if x['id'] == selected_id)
        bay = st.text_input('Assigned bay / area', booking['bay'])
        remark = st.text_area('Decision remark (required for rejection)')
        a, b = st.columns(2)
        decision = 'approve' if a.button('Approve / confirm', type='primary') else 'reject' if b.button('Reject') else None
        if decision:
            if decision == 'reject' and not remark.strip():
                st.error('A rejection remark is required.')
            elif decision == 'reject' and not cols.get('remark'):
                st.error('Add a Rejection Remark text/long-text column to the board before rejecting.')
            else:
                try:
                    with capacity_lock():
                        _, fresh_cols, fresh = live_rows()
                        target = next((x for x in fresh if x['id'] == selected_id), None)
                        if not target or target['status'] != STATUS_PENDING:
                            raise MondayError('Booking status changed. Refresh before deciding.')
                        if decision == 'approve' and (not target['start'] or occupancy(fresh, target['start'], selected_id) >= CAPACITY):
                            raise MondayError('Booking overlaps a full period or has an invalid time.')
                        updates = {'status': STATUS_APPROVED if decision == 'approve' else 'Rejected', 'bay': bay}
                        if remark.strip():
                            updates['remark'] = remark.strip()
                        write_values(bid, selected_id, values_for(fresh_cols, updates))
                    notice(f'Booking {selected_id} {decision}d.')
                    st.success('Decision saved to monday.com.')
                    st.rerun()
                except MondayError as exc:
                    st.error(str(exc))

elif current == "Today's arrivals":
    today = sorted([x for x in data if x['start'] and x['start'].date() == now.date() and x['status'] == STATUS_APPROVED], key=lambda x: x['start'])
    table(today)
    if today:
        item_id = st.selectbox('Select vehicle', [x['id'] for x in today], format_func=lambda i: next(f'{x["vehicle"]} · {x["start"]:%H:%M}' for x in today if x['id'] == i))
        chosen = next(x for x in today if x['id'] == item_id)
        a, b = st.columns(2)
        action = 'arrival' if a.button('Mark arrived') else 'departure' if b.button('Mark departed') else None
        if action:
            if action == 'arrival' and chosen['arrival'] or action == 'departure' and chosen['departure']:
                st.warning('This timestamp is already recorded; no overwrite performed.')
            elif action == 'departure' and not chosen['arrival']:
                st.error('Record arrival first.')
            elif not cols.get(action):
                st.error(f'Board has no {action} column.')
            else:
                try:
                    stamp = datetime.now(TZ)
                    updates = {action: stamp}
                    if action == 'departure' and cols.get('delivery'):
                        updates['delivery'] = 'Completed'
                    write_values(bid, item_id, values_for(cols, updates))
                    notice(f'Booking {item_id}: {action} recorded.')
                    st.success(f'{action.title()} recorded at {stamp:%H:%M:%S}.')
                    st.rerun()
                except MondayError as exc:
                    st.error(str(exc))

elif current == 'Dashboard':
    df = pd.DataFrame(data)
    approved = [x for x in data if x['status'] == STATUS_APPROVED]
    arrived = [x for x in approved if x['arrival']]
    ontime = [x for x in arrived if x['start'] and x['arrival'] <= x['start'] + timedelta(minutes=15)]
    durations = [(x['departure']-x['arrival']).total_seconds()/60 for x in arrived if x['departure'] and x['departure'] >= x['arrival']]
    past = [x for x in approved if x['start'] and x['start'] + timedelta(hours=1) < now]
    no_show = [x for x in past if not x['arrival']]
    a,b,c,d = st.columns(4)
    a.metric('Confirmed', len(approved))
    b.metric('On-time of arrived', f'{len(ontime)/len(arrived):.0%}' if arrived else 'N/A')
    c.metric('No-show (past slots)', len(no_show))
    d.metric('Avg yard turnaround', f'{sum(durations)/len(durations):.0f} min' if durations else 'N/A')
    st.caption('On-time definition: arrival no more than 15 minutes after booked start. Compliance here means arrival recorded for past confirmed slots.')
    st.metric('Arrival compliance', f'{sum(bool(x["arrival"]) for x in past)/len(past):.0%}' if past else 'N/A')
    if not df.empty:
        st.subheader('Bookings by department')
        st.bar_chart(df.groupby('department').size())
        dated = df[df['start'].notna()].copy()
        if not dated.empty:
            dated['day'] = dated['start'].apply(lambda x: x.date())
            st.subheader('Bookings by day')
            st.bar_chart(dated.groupby('day').size())
    st.caption('Metrics use current monday.com records. Missing actual timestamps are excluded from turnaround averages.')

elif current == 'Roster':
    st.info('Roles are managed in the monday.com roster board: Email and Role columns. Access is denied by default. Admin bootstrap emails are configured in Streamlit secrets.')
    rid = secret('MONDAY_ROSTER_BOARD_ID')
    if rid:
        rb, its = board_snapshot(str(rid))
        st.write(f'Roster board: {rb["name"]}')
        st.dataframe(pd.DataFrame([{'Name': x['name'], **{v['id']:v['text'] for v in x['column_values']}} for x in its]), hide_index=True, use_container_width=True)
    else:
        st.warning('MONDAY_ROSTER_BOARD_ID not configured.')

elif current == 'Notifications':
    st.info('Session notices appear here. Persistent cross-user notifications require a monday.com notification board or a separate event service.')
    for timestamp, message in reversed(st.session_state.get('notices', [])):
        st.write(f'{timestamp}: {message}')
