"""Incoming Transport Streamlit app. monday.com is the system of record.
No login/database. Restricted actions require shared PINs; capacity is best effort.
"""
import json
import hmac
import html
import calendar
import os
import secrets
import hashlib
import base64
import time as time_module
import threading
from urllib.parse import urlencode
import re
from datetime import datetime, date, time, timedelta
from zoneinfo import ZoneInfo
import pandas as pd
import requests
import streamlit as st
from pathlib import Path
from gap_capacity_engine import (load_rules, options as vehicle_options, durations as allowed_durations, slots as duration_slots, feasible, allowed_locations, Booking, normalize_vehicle, overlap, period_from_start_duration, start_options)

TZ = ZoneInfo('Asia/Singapore')
ACTIVE = {'Submitted', 'Confirmed', 'Approved'}
FIELDS = {'status':'Booking Status','department':'Department','requestor':'Requestor',
          'transporter':'Transporter Company','mode':'Transport Mode','vehicle':'Vehicle Number',
          'date':'Planned Arrival Date','slot':'Planned Start Time','scheduled':'Scheduled Date',
          'cargo':'Cargo / Purpose','po':'PO / Container No','bay':'Assigned Bay / Area',
          'arrival':'Actual Arrival Time','departure':'Actual Departure Time',
          'delivery':'Delivery Status','remark':'Rejection Remark','email':'App Requestor Email','duration':'Booking Duration','lane':'Assigned Lane'}
ROLE_PAGES = {
 'Production':['Book transport','My bookings','Slot calendar'],
 'Purchasing':['Book transport','My bookings','Slot calendar'],
 'Logistics':['Book transport','My bookings','Slot calendar'],
 'Scheduler':['Visual approvals','Book transport','My bookings','Slot calendar',"Today's arrivals"],
 'Gate':["Today's arrivals"],
 'Admin':['Book transport','My bookings','Slot calendar','Pending approvals',"Today's arrivals",'Dashboard','Visual approvals','Visual approvals (pilot)']}
ROLE_KEYS={'Production':'PRODUCTION_PIN','Purchasing':'PURCHASING_PIN','Scheduler':'SCHEDULER_PIN','Gate':'GATE_PIN','Admin':'ADMIN_PIN'}
st.set_page_config(page_title='GAP Transport Scheduler App',page_icon='🚚',layout='wide')
st.markdown("""<style>
/* Accessible light app with strong navy navigation contrast. */
.stApp {background:#f7f9fc; color:#1C234A;}
[data-testid="stSidebar"] {background:#1C234A;}
[data-testid="stSidebar"] h1,
[data-testid="stSidebar"] p,
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] {color:#f8fafc !important;}
/* Sidebar controls: dark background + white text, never white-on-white. */
[data-testid="stSidebar"] div.stButton > button {
  background:#303e70 !important; color:#ffffff !important;
  border:1px solid #8d9cc2 !important; border-radius:10px !important;
  min-height:42px; font-weight:600 !important;
}
[data-testid="stSidebar"] div.stButton > button * {color:#ffffff !important;}
[data-testid="stSidebar"] div.stButton > button:hover {
  background:#455994 !important; border-color:#F5821F !important;
}
[data-testid="stSidebar"] div.stButton > button:focus-visible {
  outline:3px solid #F5821F !important; outline-offset:2px;
}
/* Consistent contrast for inputs, tables and action buttons. */
.stApp [data-testid="stWidgetLabel"] p {color:#1C234A !important; font-weight:500;}
.stApp input, .stApp textarea {color:#1C234A !important;}
.stApp div[data-baseweb="select"] > div {color:#1C234A !important;}
.stApp [data-testid="stMetricValue"] {color:#1C234A !important;}
.stApp div.stButton > button[kind="primary"],
.stApp button[data-testid="stBaseButton-primary"] {
  background:#1C234A !important; color:#fff !important; border-color:#1C234A !important;
}
.stApp div.stButton > button[kind="primary"] *,
.stApp button[data-testid="stBaseButton-primary"] * {color:#fff !important;}
/* Keep the full logo below the Streamlit header toolbar. */
[data-testid="stAppViewContainer"] .block-container {
  max-width:1450px;
  padding-top:5rem !important;
}
@media (max-width:640px) {
  [data-testid="stAppViewContainer"] .block-container {padding-top:4.5rem !important;}
}
/* Gulf orange accent: dividers, tabs, active navigation and primary hover. */
.stApp h1,.stApp h2,.stApp h3 {color:#1C234A;}
.stApp [data-testid="stSidebar"] h1 {color:#ffffff !important;}
.stApp [data-testid="stSidebar"] hr {border-color:#F5821F;opacity:.8;}
.stApp [data-testid="stTabs"] button[aria-selected="true"] {color:#1C234A !important;border-bottom-color:#F5821F !important;}
.stApp button[data-testid="stBaseButton-primary"]:hover {background:#33427a !important;border-color:#F5821F !important;}
.stApp [data-testid="stSidebar"] button:focus-visible {outline:3px solid #F5821F !important;}
</style>""",unsafe_allow_html=True)


GAP_LOGO_URL = 'https://assets.gulfoilltd.com/apac/gulf-logo_0.png?VersionId=5ExLK8.gQw3WQd6sPycQ7OU_B49t5orF'


def brand_header(sidebar=False):
    from pathlib import Path
    local=Path(__file__).with_name('gap_logo.png')
    if local.is_file():
        st.image(str(local),width=125 if sidebar else 170)
    else:
        # Official Gulf Asia-Pacific site asset; upload gap_logo.png to GitHub
        # to avoid dependence on remote image availability.
        st.image(GAP_LOGO_URL,width=125 if sidebar else 170)


def config(key):
    try: return str(st.secrets.get(key,os.getenv(key,'')))
    except Exception: return str(os.getenv(key,''))


def graphql(query,variables=None):
    if not config('MONDAY_API_TOKEN'): raise RuntimeError('Configure MONDAY_API_TOKEN in Streamlit Secrets.')
    try:
        response=requests.post('https://api.monday.com/v2',json={'query':query,'variables':variables or {}},
            headers={'Authorization':config('MONDAY_API_TOKEN'),'API-Version':'2026-10'},timeout=30)
        response.raise_for_status()
        result=response.json()
    except (requests.RequestException,ValueError) as exc: raise RuntimeError(f'monday.com connection failed: {exc}') from exc
    if result.get('errors'): raise RuntimeError('; '.join(e.get('message','API error') for e in result['errors']))
    return result['data']


@st.cache_data(show_spinner=False)
def load_monday_users():
    """Active, enabled, non-view-only, non-guest users."""
    users=[]
    page=1
    while True:
        query=('query($page:Int!){users(limit:200,page:$page,status:[ACTIVE])'
               '{id name email}}')
        batch=graphql(query,{'page':page})['users']
        users.extend(batch)
        if len(batch)<200:break
        page+=1
        if page>50:raise RuntimeError('User directory exceeds safe pagination limit.')
    return sorted(users,key=lambda u:(u['name'].casefold(),str(u['id'])))


@st.cache_data(show_spinner=False)
def load_monday_teams():
    return graphql('query{teams{id name users{id}}}').get('teams') or []


def requestor_users_for(role,department,users):
    """Intersect eligible users with live monday.com team memberships."""
    if role in ('Scheduler','Admin'):
        return users
    # The team list in the screenshot has two GAP Production Team variants.
    # Match both variants by their common prefix; Procurement matches exactly.
    teams=load_monday_teams()
    if department=='Purchasing':
        selected=[t for t in teams if t['name'].strip().casefold()=='gap procurement team']
    elif department=='Logistics':
        selected=[t for t in teams if t['name'].strip().casefold()=='gap logistics team']
    elif department=='Production':
        selected=[t for t in teams if t['name'].strip().casefold().startswith('gap production team -')]
    else:
        raise RuntimeError('Unsupported booking department for team filtering.')
    if not selected:
        raise RuntimeError(f'No matching monday.com team found for {department}. Check the team names.')
    member_ids={str(member['id']) for team in selected for member in (team.get('users') or [])}
    return [u for u in users if str(u['id']) in member_ids]


@st.cache_data(ttl=30,show_spinner=False)
def cached_board(board_id):
    return load_board(board_id)


def load_board(board_id):
    if not str(board_id).isdigit(): raise RuntimeError('Set numeric MONDAY_BOARD_ID in Secrets.')
    q='''query($ids:[ID!]){boards(ids:$ids){name columns{id title type} items_page(limit:500){cursor items{id name url column_values{id text value}}}}}'''
    boards=graphql(q,{'ids':[str(board_id)]})['boards']
    if not boards: raise RuntimeError('Board not found or API token lacks permission.')
    board=boards[0]; page=board['items_page']; items=list(page['items'])
    while page['cursor']:
        page=graphql('query($cursor:String!){next_items_page(cursor:$cursor,limit:500){cursor items{id name url column_values{id text value}}}}',{'cursor':page['cursor']})['next_items_page']
        items+=page['items']
    cols={c['title'].strip().casefold():c for c in board['columns']}
    mapped={key:cols.get(title.casefold()) for key,title in FIELDS.items()}
    return board,mapped,items


def cell(item,col):
    if not col:return {'text':'','value':None}
    return next((x for x in item['column_values'] if x['id']==col['id']),{'text':'','value':None})


def val(item,cols,key):return cell(item,cols.get(key)).get('text') or ''


def dt(raw):
    if not raw:return None
    try:
        if isinstance(raw,dict):
            if not raw.get('date'):return None
            raw=raw['date']+('T'+raw['time'] if raw.get('time') else '')
        x=datetime.fromisoformat(str(raw).replace('Z','+00:00'))
        return x.replace(tzinfo=TZ) if x.tzinfo is None else x.astimezone(TZ)
    except (ValueError,TypeError):return None


def stamp(item,cols,key):
    c=cell(item,cols.get(key))
    try: parsed=json.loads(c.get('value') or '{}')
    except (ValueError,TypeError):parsed={}
    return dt(parsed) or dt(c.get('text'))


def raw_json(item, col):
    try:
        return json.loads(cell(item,col).get('value') or '{}')
    except (ValueError,TypeError):
        return {}


def planned_date(item,cols):
    raw=raw_json(item,cols.get('date'))
    if isinstance(raw,dict) and raw.get('date'):
        try:return date.fromisoformat(raw['date'][:10])
        except ValueError:pass
    display=val(item,cols,'date').strip()
    for fmt in ('%Y-%m-%d','%b %d, %Y','%B %d, %Y','%d %b %Y'):
        try:return datetime.strptime(display,fmt).date()
        except ValueError:pass
    return None


def booking_period(item,cols):
    return period_from_start_duration(planned_date(item,cols),val(item,cols,'slot'),val(item,cols,'duration'))

def start_of(item,cols):
    period=booking_period(item,cols)
    return period[0].replace(tzinfo=TZ) if period else None

def is_active(status):
    return str(status).strip().casefold() in {x.casefold() for x in ACTIVE}


def unresolved_on_day(items,cols,day):
    return [i for i in items if is_active(val(i,cols,'status'))
            and planned_date(i,cols)==day and start_of(i,cols) is None]


def requestor_ids(item,cols):
    raw=raw_json(item,cols.get('requestor'))
    if not isinstance(raw,dict):return set()
    return {str(x['id']) for x in raw.get('personsAndTeams',[])
            if isinstance(x,dict) and x.get('kind')=='person' and x.get('id') is not None}


def calculated_booking_end(item,cols):
    period=booking_period(item,cols)
    return period[1].replace(tzinfo=TZ) if period else None

def records(items,cols):
    return [dict(id=i['id'],name=i['name'],url=i.get('url',''),start=start_of(i,cols),requestor_ids=requestor_ids(i,cols),
                 **{key:val(i,cols,key) for key in ['status','department','requestor','transporter','mode','vehicle','cargo','po','bay','delivery','email','duration','lane','remark']},
                 end=calculated_booking_end(i,cols),arrival=stamp(i,cols,'arrival'),departure=stamp(i,cols,'departure')) for i in items]


@st.cache_data(show_spinner=False)
def capacity_rules():
    return load_rules(str(Path(__file__).with_name('gap_location_capacity_master.csv')))


def booking_objects(rows,exclude=None):
    result=[]
    errors=[]
    for r in rows:
        if not is_active(r['status']) or str(r['id'])==str(exclude):continue
        if not r['start'] or not r.get('end') or not r.get('mode'):
            errors.append(str(r['id']))
            continue
        start=r['start'].replace(tzinfo=None)
        end=r['end'].replace(tzinfo=None)
        if end<=start:
            errors.append(str(r['id']));continue
        result.append(Booking(str(r['id']),normalize_vehicle(r['mode']),start,end,r['status'],
                              r.get('lane',''),r.get('bay',''),r.get('department','')))
    if errors:
        raise RuntimeError('Active bookings missing vehicle type, Planned Start Time or Booking Duration: '+', '.join(errors[:12])+'. Backfill these records before enabling new capacity checks.')
    return result


def duration_minutes(label):
    return {'1 Hour':60,'3 Hours':180,'24 Hours':1440}.get(label,0)


def capacity_status(rules,bookings,vehicle,start,end,minutes,department):
    ok,cap,count=feasible(rules,bookings,vehicle,start,end,minutes,department,True)
    return ok,cap,count

def occupied(rows,start,exclude=None):
    end=start+timedelta(hours=1)
    overlaps=[(r['start'],r['start']+timedelta(hours=1)) for r in rows if is_active(r['status']) and r['start'] and r['id']!=exclude
              and r['start']<end and r['start']+timedelta(hours=1)>start]
    points={start}|{max(start,a) for a,b in overlaps}
    return max((sum(a<=t<b for a,b in overlaps) for t in points),default=0)


def encode(col,value):
    if col['type']=='people':return {'personsAndTeams':[{'id':int(value),'kind':'person'}]}
    if col['type']=='status':return {'label':str(value)}
    if col['type']=='dropdown':return {'labels':[str(value)]}
    if col['type']=='date':
        if isinstance(value,datetime):return {'date':value.strftime('%Y-%m-%d'),'time':value.strftime('%H:%M:%S')}
        return {'date':value.isoformat() if isinstance(value,date) else str(value)}
    if col['type']=='long_text':return {'text':str(value)}
    return str(value)


def values(cols,fields):return {cols[k]['id']:encode(cols[k],v) for k,v in fields.items() if cols.get(k) and v is not None}


def create(bid,name,fields):
    return graphql('mutation($b:ID!,$n:String!,$v:JSON!){create_item(board_id:$b,item_name:$n,column_values:$v){id url}}',
        {'b':str(bid),'n':name,'v':json.dumps(fields)})['create_item']


def update(bid,item_id,fields):
    return graphql('mutation($b:ID!,$i:ID!,$v:JSON!){change_multiple_column_values(board_id:$b,item_id:$i,column_values:$v){id}}',
        {'b':str(bid),'i':str(item_id),'v':json.dumps(fields)})


def post_rejection(item_id,reason):
    body='<p><strong>Rejection reason:</strong> '+html.escape(reason).replace('\n','<br>')+'</p>'
    return graphql('mutation($id:ID!,$body:String!){create_update(item_id:$id,body:$body){id}}',
                   {'id':str(item_id),'body':body})['create_update']


def rejection_reasons(rows):
    rejected=[r for r in rows if r['status'].strip().casefold()=='rejected']
    reasons={str(r['id']):(r.get('remark') or '').strip() for r in rejected if (r.get('remark') or '').strip()}
    missing=[str(r['id']) for r in rejected if str(r['id']) not in reasons]
    for i in range(0,len(missing),50):
        result=graphql('query($ids:[ID!]){items(ids:$ids){id updates(limit:25){text_body}}}',{'ids':missing[i:i+50]})
        for item in result.get('items',[]):
            for u in item.get('updates',[]):
                text=u.get('text_body') or ''
                match=re.search(r'Rejection reason:\s*(.*)',text,re.IGNORECASE|re.DOTALL)
                if match:
                    reasons[str(item['id'])]=match.group(1).strip()
                    break
    return reasons


def show_my_bookings(rows):
    if not rows:st.info('No matching bookings.');return
    reasons=rejection_reasons(rows)
    entries=[]
    for r in rows:
        entries.append({'Booking':r['name'],
                        'Start':r['start'].strftime('%d %b %Y %H:%M') if r['start'] else 'Missing',
                        'End':r['end'].strftime('%d %b %Y %H:%M') if r.get('end') else 'Missing',
                        'Duration':r.get('duration',''),
                        'Vehicle':r['vehicle'],'Status':r['status'],
                        'Assigned Lane':r.get('lane',''),
                        'Assigned Bay / Area':r.get('bay',''),
                        'Rejection reason':reasons.get(str(r['id']),'') if r['status'].strip().casefold()=='rejected' else ''})
    st.dataframe(pd.DataFrame(entries),hide_index=True,use_container_width=True)


def show_table(rows, include_requestor=False):
    if not rows:st.info('No matching bookings.');return
    table_rows=[]
    for r in rows:
        entry={'Booking':r['name'],'Start':r['start'].strftime('%d %b %Y %H:%M') if r['start'] else 'Missing',
               'End':r['end'].strftime('%d %b %Y %H:%M') if r.get('end') else 'Missing',
               'Duration':r.get('duration',''),
               'Status':r['status'],'Department':r['department'],'Vehicle':r['vehicle'],
               'Transporter':r['transporter'],'Bay':r['bay'],'ID':r['id']}
        if include_requestor:
            entry={'Booking':entry.pop('Booking'),'Requestor':r.get('requestor',''),**entry}
        table_rows.append(entry)
    st.dataframe(pd.DataFrame(table_rows),hide_index=True,use_container_width=True)


def go(target):
    st.session_state['current_page']=target
    st.query_params['page']=target


# Streamlit Community Cloud uses a new WebSocket session on external OAuth redirects.
# Keep short-lived, single-use PKCE verifiers in server memory, not Session State.
# The resulting authenticated role is session-only; browser refresh requires a new login.
@st.cache_resource(show_spinner=False)
def oauth_pending_store():
    return {'entries': {}, 'lock': threading.Lock()}


def oauth_settings():
    client_id=config('MONDAY_OAUTH_CLIENT_ID')
    client_secret=config('MONDAY_OAUTH_CLIENT_SECRET')
    redirect=config('MONDAY_OAUTH_REDIRECT_URI')
    if not all((client_id,client_secret,redirect)):
        raise RuntimeError('OAuth credentials or redirect URL are missing from Streamlit Secrets.')
    if not redirect.startswith('https://'):
        raise RuntimeError('OAuth redirect must use HTTPS.')
    return client_id,client_secret,redirect


def begin_monday_oauth():
    client_id,_,redirect=oauth_settings()
    verifier=secrets.token_urlsafe(48)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    state=secrets.token_urlsafe(32)
    store=oauth_pending_store()
    with store['lock']:
        now=time_module.time()
        store['entries']={k:v for k,v in store['entries'].items() if now-v['created']<600}
        store['entries'][state]={'verifier':verifier,'created':now}
    return 'https://auth.monday.com/oauth2/authorize?'+urlencode({
        'client_id':client_id,'redirect_uri':redirect,'state':state,
        'code_challenge':challenge,'code_challenge_method':'S256',
        'scope':'me:read users:read teams:read'})


def monday_oauth_identity(token):
    # The OAuth token is used ONLY to verify the logged-in identity.
    response=requests.post('https://api.monday.com/v2',json={
        'query':'query{me{id name email}}'},headers={
        'Authorization':token,'Content-Type':'application/json','API-Version':'2026-10'},timeout=20)
    response.raise_for_status()
    payload=response.json()
    if payload.get('errors'):
        # GraphQL errors are returned with HTTP 200. Log a safe category only.
        messages=[str(e.get('message','')) for e in payload['errors']]
        if any('Cannot query field' in m for m in messages):
            raise RuntimeError('IDENTITY_SCHEMA_FIELD_UNSUPPORTED')
        if any('permission' in m.lower() or 'scope' in m.lower() or 'unauthorized' in m.lower() for m in messages):
            raise RuntimeError('IDENTITY_PERMISSION_DENIED')
        raise RuntimeError('IDENTITY_GRAPHQL_ERROR')
    if not payload.get('data',{}).get('me'):
        raise RuntimeError('IDENTITY_EMPTY_ME')
    return payload['data']['me']


def oauth_team_role(user_id):
    # Fresh team lookup on every successful login. Never authorize using stale
    # requestor dropdown caches or client-provided role claims.
    teams=graphql('query{teams{id name users{id}}}').get('teams') or []
    memberships={t['name'].strip().casefold() for t in teams
                 if str(user_id) in {str(u['id']) for u in (t.get('users') or [])}}
    production=any(t.startswith('gap production team -') for t in memberships)
    purchasing='gap procurement team' in memberships
    logistics='gap logistics team' in memberships
    roles=[name for name,member in [('Production',production),('Purchasing',purchasing),('Logistics',logistics)] if member]
    # Preserve fail-closed handling of overlapping team memberships.
    return roles[0] if len(roles)==1 else None


def oauth_diagnostic(stage, exc):
    """Log safe stage, HTTP status and bounded error category only."""
    import logging
    status=getattr(getattr(exc,'response',None),'status_code',None)
    kind=type(exc).__name__
    # Avoid logging exception strings, response bodies, tokens, codes or URLs.
    logging.getLogger('gap.oauth').error(
        'OAuth diagnostic: stage=%s exception=%s http_status=%s',
        stage,kind,status if isinstance(status,int) else 'n/a')
    return f'OAuth failed at {stage} ({kind}' + (f', HTTP {status}' if isinstance(status,int) else '') + '). Check Cloud logs.'


def finish_monday_oauth():
    params=st.query_params
    if not any(k in params for k in ('code','error','state')):
        return None
    code=params.get('code','')
    state=params.get('state','')
    denied=params.get('error','')
    issuer=params.get('iss','')
    # Clear sensitive URL values before any other application page is rendered.
    params.clear()
    if denied:
        return 'monday.com authorization was declined.'
    if not code or not state or (issuer and issuer!='https://auth.monday.com'):
        return 'Invalid monday.com authorization response.'
    store=oauth_pending_store()
    with store['lock']:
        pending=store['entries'].pop(state,None)  # one-time use
    if not pending or time_module.time()-pending['created']>600:
        return 'Authorization request expired or was not initiated by this app. Please sign in again.'
    stage='TOKEN_EXCHANGE'
    try:
        client_id,client_secret,redirect=oauth_settings()
        resp=requests.post('https://auth.monday.com/oauth_ms/oauth/token',data={
            'grant_type':'authorization_code','client_id':client_id,
            'client_secret':client_secret,'code':code,'redirect_uri':redirect,
            'code_verifier':pending['verifier']},timeout=25)
        if not resp.ok:
            try:
                error_code=str(resp.json().get('error','unknown'))[:80]
            except ValueError:
                error_code='non_json_response'
            raise RuntimeError(f'OAuth token exchange failed (HTTP {resp.status_code}; code: {error_code}).')
        token=resp.json().get('access_token')
        if not token:raise RuntimeError('No access token received.')
        stage='IDENTITY_LOOKUP'
        identity=monday_oauth_identity(token)
        stage='TEAM_MEMBERSHIP'
        role=oauth_team_role(identity['id'])
        if not role:
            return 'Your monday.com account is not assigned to exactly one authorized Production, Procurement or Logistics team.'
        st.session_state['role']=role
        st.session_state['oauth_user_id']=str(identity['id'])
        st.session_state['oauth_user_name']=identity.get('name','')
        st.session_state['oauth_authenticated']=True
        st.session_state['current_page']='Book transport'
        # Do not store access or refresh tokens: the service token continues
        # handling bookings, and the user token was needed only for login.
        st.rerun()
    except (requests.RequestException,ValueError,RuntimeError,KeyError,TypeError) as exc:
        if isinstance(exc,RuntimeError) and str(exc).startswith('OAuth token exchange failed'):
            oauth_diagnostic(stage,exc)
            return str(exc)
        message=oauth_diagnostic(stage,exc)
        if stage=='IDENTITY_LOOKUP' and isinstance(exc,RuntimeError):
            category=str(exc)
            if category in ('IDENTITY_SCHEMA_FIELD_UNSUPPORTED','IDENTITY_PERMISSION_DENIED',
                            'IDENTITY_GRAPHQL_ERROR','IDENTITY_EMPTY_ME'):
                return message+' Category: '+category
        return message


def logout():
    for k in ('role','current_page','calendar_unlocked','oauth_user_id',
              'oauth_user_name','oauth_authenticated'):
        st.session_state.pop(k,None)
    st.query_params.clear()


def login():
    brand_header()
    st.title('GAP Transport Scheduler App')
    st.subheader('Sign in')
    st.markdown('**Production / Purchasing / Logistics**')
    st.caption('Use your own monday.com account. Access is determined from your GAP Production, Procurement or Logistics team membership.')
    try:
        url=begin_monday_oauth() if st.button('Prepare monday.com sign-in') else None
        if url:
            st.link_button('Continue to monday.com',url,type='primary')
    except RuntimeError:
        st.error('monday.com OAuth is not configured correctly. Contact the app administrator.')
    st.divider()
    st.markdown('**Scheduler / Gate / Admin**')
    with st.form('privileged_login'):
        choice=st.selectbox('Role',['Scheduler','Gate','Admin'])
        code=st.text_input('Access code',type='password')
        submit=st.form_submit_button('Enter')
    if submit:
        expected=config(ROLE_KEYS[choice])
        if not expected:st.error('This role is not configured. Contact the administrator.')
        elif hmac.compare_digest(code,expected):
            st.session_state['role']=choice
            st.session_state['oauth_authenticated']=False
            landing={'Scheduler':'Visual approvals','Gate':"Today's arrivals",'Admin':'Dashboard'}[choice]
            go(landing)
            st.rerun()
        else:st.error('Incorrect access code.')
    st.stop()


def plant_position(key):
    # Percentage coordinates aligned to the user's annotated 1536x1024 plan.
    lane, area = key
    points = {
        ('Lane 1 (Warehouse)', 'Warehouse 1'):(37,23),
        ('Lane 1 (Warehouse)', 'Warehouse 2'):(69,23),
        ('Lane 1 (Warehouse)', 'Warehouse 3'):(87,19),
        ('Lane 1 (Warehouse)', 'Container Bay'):(77,15),
        ('Lane 1 (Tank Farm)', 'Base Oil Tank'):(48,28),
        ('Lane 1 (Tank Farm)', 'FP Tank'):(76,28),
        ('Lane 2 (Tank Farm)', 'Base Oil Tank 1'):(43,48),
        ('Lane 2 (Tank Farm)', 'Base Oil Tank 2'):(66,48),
        ('Lane 2 (Tank Farm)', 'FP Tank'):(78,47),
        ('Lane 3 (Small Warehouse)', 'Additive Decant Area 1'):(26,57),
        ('Lane 3 (Big Warehouse)', 'PM Unloading Area'):(43,65),
        ('Lane 3 (Blending Tank)', 'Additive Decant Area 2'):(67,57),
        ('Lane 3 (Tank Farm)', 'Base Oil Tank'):(66,70),
        ('Lane 3 (Tank Farm)', 'FP Tank'):(56,71),
        ('Lane 3 (Container Yard)', 'Container Yard'):(40,76),
        ('Lane 4 (Tank Farm)', 'Diesel Tank'):(79,95),
        ('Lane 4 (Tank Farm)', 'FP Tank'):(57,94),
        ('Jetty', 'LSMGO Tank'):(86,41),
    }
    return points.get(key,(50,50))

def location_bookings(rows, key, start, end, rules, exclude_id=None):
    """Single location/time overlap calculation for map and allocation preview."""
    key=tuple(str(v or '').strip().casefold() for v in key)
    assigned=[]; pending=[]
    for r in rows:
        if exclude_id is not None and str(r['id'])==str(exclude_id): continue
        if not is_active(r.get('status','')) or not r.get('start') or not r.get('end'): continue
        if not (r['start']<end and start<r['end']): continue
        actual=tuple(str(r.get(v) or '').strip().casefold() for v in ('lane','bay'))
        if actual==key:
            if r.get('status','').strip().casefold()=='submitted':pending.append(r)
            else:assigned.append(r)
        elif not any(actual) and r.get('status','').strip().casefold()=='submitted':
            if any(tuple(str(v).strip().casefold() for v in rule.key)==key
                   and rule.stakeholder==r['department']
                   and rule.vehicle==normalize_vehicle(r['mode']) for rule in rules):
                pending.append(r)
    return assigned,pending

# The OAuth callback returns to the root Streamlit URL with code and state.
# Handle it before showing any page, and do not echo tokens or codes.
auth_error=finish_monday_oauth()
if auth_error:
    st.error(auth_error)

if 'role' not in st.session_state:login()
role=st.session_state['role']
if role in ('Production','Purchasing','Logistics') and not st.session_state.get('oauth_authenticated'):
    logout()
    login()
allowed=ROLE_PAGES[role]
page=st.session_state.get('current_page')
if page not in allowed:
    page=st.query_params.get('page','')
    if page not in allowed:page=allowed[0]
    st.session_state['current_page']=page
with st.sidebar:
    brand_header(sidebar=True)
    st.markdown('**GAP Transport Scheduler App**')
    st.caption('Role: '+role)
    if st.session_state.get('oauth_authenticated'):
        st.caption('Signed in: '+st.session_state.get('oauth_user_name',''))
    for target in allowed:
        st.button(('● ' if page==target else '')+target,key='nav_'+target,
                  on_click=go,args=(target,),use_container_width=True)
    if st.button('Refresh bookings'):
        cached_board.clear()
        st.rerun()
    if role=='Admin' and st.button('Refresh user directory / teams'):
        load_monday_users.clear()
        load_monday_teams.clear()
        st.rerun()
    st.button('Log out',on_click=logout)
# Calendar visibility and data detail are controlled by the role login.

bid=config('MONDAY_BOARD_ID')
try:
    board,cols,items=cached_board(bid)
    data=records(items,cols)
except RuntimeError as exc:
    st.error(str(exc));st.stop()
missing=[FIELDS[k] for k in ['status','department','transporter','mode','vehicle','date','slot','cargo','po','duration','lane'] if not cols.get(k)]
if missing:st.error('Missing columns: '+', '.join(missing));st.stop()
now=datetime.now(TZ)
st.title(page)
st.caption(f'{board["name"]} · Live monday.com records · Singapore time')
# Scheduler Slot Calendar: four views sharing one reference date.
calendar_view = st.radio('Calendar view', ['Daily', 'Weekly', 'Monthly', 'Plant View'], horizontal=True, key='scheduler_calendar_view') if page == 'Slot calendar' and role in ('Scheduler','Admin') else None
if page=='Dashboard':
    st.subheader('Terminal overview')
    a,b,c=st.columns(3)
    a.metric('Active reservations',sum(is_active(r['status']) for r in data))
    b.metric('Pending approvals',sum(r['status']=='Submitted' for r in data))
    c.metric('Today planned',sum(bool(r['start'] and r['start'].date()==now.date()) for r in data))
    st.subheader('Upcoming bookings')
    show_table(sorted([r for r in data if r['start'] and r['start']>=now and is_active(r['status'])],key=lambda r:r['start'])[:20])
    confirmed=[r for r in data if r['status']=='Confirmed']
    arrived=[r for r in confirmed if r['arrival']]
    ontime=[r for r in arrived if r['start'] and r['arrival']<=r['start']+timedelta(minutes=15)]
    past=[r for r in confirmed if r['start'] and r['start']+timedelta(hours=1)<now]
    durations=[(r['departure']-r['arrival']).total_seconds()/60 for r in arrived if r['departure'] and r['departure']>=r['arrival']]
    a,b,c,d=st.columns(4)
    a.metric('Confirmed',len(confirmed))
    b.metric('On-time of arrived',f'{len(ontime)/len(arrived):.0%}' if arrived else 'N/A')
    c.metric('No-show past slots',sum(not r['arrival'] for r in past))
    d.metric('Avg turnaround',f'{sum(durations)/len(durations):.0f} min' if durations else 'N/A')
    st.caption('On-time means arrival within 15 minutes after booked start.')
    if data:
        frame=pd.DataFrame(data)
        st.bar_chart(frame.groupby('department').size())
        dated=frame[frame['start'].notna()].copy()
        if not dated.empty:
            dated['Day']=dated['start'].apply(lambda x:x.date())
            st.bar_chart(dated.groupby('Day').size())

elif page in ('Visual approvals','Visual approvals (pilot)'):
    if role not in ('Scheduler','Admin'):st.error('Scheduler or Admin access required.');st.stop()
    import streamlit.components.v1 as components
    from gap_capacity_engine import allowed_locations
    st.info('Visual allocations: stage and confirm bookings, or reject a Submitted booking below the map.')
    rules=capacity_rules()
    pending=sorted([r for r in data if r['status'].strip().casefold()=='submitted' and r.get('start') and r.get('end')],
                   key=lambda r:(r['start'],str(r['id'])))
    all_keys=sorted({r.key for r in rules})
    fp_lanes={k[0] for k in all_keys if k[1]=='FP Tank'}
    if len(fp_lanes)!=4: st.warning(f'Capacity master loaded only {len(fp_lanes)} FP Tank lanes; expected 4. Check deployed CSV and restart.')
    # Build a server-validated allocation matrix. Browser code only previews these results.
    proposals=[]
    for r in pending:
        try:
            other=booking_objects(data,exclude=r['id'])
            duration=int((r['end']-r['start']).total_seconds()/60)
            permitted={rule.key for rule in rules if rule.vehicle==normalize_vehicle(r['mode'])
                       and rule.stakeholder==r['department']}
            feasible_keys=set(allowed_locations(rules,other,normalize_vehicle(r['mode']),
                r['start'].replace(tzinfo=None),r['end'].replace(tzinfo=None),duration,r['department']))
            conflicts={}
            for key in permitted:
                fixed,unassigned=location_bookings(data,key,r['start'],r['end'],rules,exclude_id=r['id'])
                def detail(x):
                    return {'name':x['name'],'vehicle':x['mode'],'number':x['vehicle'],
                            'department':x['department'],'status':x['status'],
                            'period':f"{x['start']:%d %b %H:%M} to {x['end']:%d %b %H:%M}"}
                conflicts[json.dumps(list(key),separators=(',',':'))]={'assigned':[detail(x) for x in fixed],
                                                   'pending':[detail(x) for x in unassigned], 'overlap':[dict(detail(x),lane=x.get('lane',''),area=x.get('bay','')) for x in data if str(x['id'])!=str(r['id']) and is_active(x['status']) and x.get('start') and x.get('end') and x['start']<r['end'] and r['start']<x['end']]} 
            reason=''
        except (ValueError,RuntimeError) as exc:
            permitted=set();feasible_keys=set();reason=str(exc)[:160];conflicts={}
        proposals.append({'id':str(r['id']),'name':r['name'],'vehicle':r['mode'],'number':r['vehicle'],
                          'department':r['department'],'start':r['start'].strftime('%d %b %Y %H:%M'),
                          'end':r['end'].strftime('%d %b %Y %H:%M'),'error':reason,
                          'permitted':[list(k) for k in permitted],
                          'available':[list(k) for k in feasible_keys],'conflicts':conflicts})
    locations=[{'lane':k[0],'area':k[1],'x':plant_position(k)[0],'y':plant_position(k)[1]} for k in all_keys]
    image_path=Path(__file__).with_name('LayoutPlant.png')
    if not image_path.exists():st.error('LayoutPlant.png is missing.');st.stop()
    picture=base64.b64encode(image_path.read_bytes()).decode('ascii')
    requests_json=json.dumps(proposals).replace('</','<\\/')
    locations_json=json.dumps(locations).replace('</','<\\/')
    import streamlit.components.v1 as components
    visual_component=components.declare_component('gap_visual_approvals',path=str(Path(__file__).with_name('visual_approvals_component')))
    saved=st.session_state.get('gap_visual_staged',[])
    staged_input=visual_component(requests=proposals,locations=locations,image=picture,staged=saved,
                                  default=saved,key='gap_visual_component')
    if isinstance(staged_input,list):
        st.session_state['gap_visual_staged']=staged_input
    staged_raw=st.session_state.get('gap_visual_staged',[])
    staged=[];errors=[]
    pending_by_id={str(r['id']):r for r in pending}
    for entry in staged_raw:
        if not isinstance(entry,dict):continue
        item_id=str(entry.get('id',''))
        loc=(str(entry.get('lane','')),str(entry.get('area','')))
        r=pending_by_id.get(item_id)
        if not r:errors.append(f'{item_id}: booking no longer Submitted');continue
        if loc not in {rule.key for rule in rules if rule.vehicle==normalize_vehicle(r['mode']) and rule.stakeholder==r['department']}:
            errors.append(f'{r["name"]}: incompatible location');continue
        staged.append((item_id,loc))
    # Authorized rejection on the Visual Approvals screen, independent of map staging.
    with st.expander('Reject a submitted booking', expanded=False):
        if not pending:
            st.info('No Submitted bookings available for rejection.')
        else:
            reject_ids=[str(r['id']) for r in pending]
            reject_id=st.selectbox('Booking to reject',reject_ids,
                format_func=lambda i:next(f"{r['name']} | {r['mode']} | {r['vehicle']} | {r['start']:%d %b %Y %H:%M}" for r in pending if str(r['id'])==i),
                key='visual_reject_booking')
            reject_reason=st.text_area('Rejection reason (required)',key='visual_reject_reason')
            reject_ack=st.checkbox('Confirm rejection of this booking',key='visual_reject_ack')
            if st.button('Confirm rejection in monday.com',key='visual_reject_submit',
                         disabled=not (reject_reason.strip() and reject_ack),type='secondary'):
                try:
                    _,fresh_cols,raw=load_board(bid)
                    fresh=records(raw,fresh_cols)
                    target=next((r for r in fresh if str(r['id'])==reject_id),None)
                    if target is None or target['status'].strip().casefold()!='submitted':
                        raise ValueError('Booking is no longer Submitted; refresh before rejecting.')
                    changes={'status':'Rejected'}
                    if fresh_cols.get('remark'):
                        changes['remark']=reject_reason.strip()
                    update(bid,reject_id,values(fresh_cols,changes))
                except (ValueError,RuntimeError,KeyError) as exc:
                    st.error(f'Rejection was not completed: {exc}')
                else:
                    st.session_state['gap_visual_staged']=[x for x in st.session_state.get('gap_visual_staged',[])
                        if isinstance(x,dict) and str(x.get('id'))!=reject_id]
                    cached_board.clear()
                    try:
                        post_rejection(reject_id,reject_reason.strip())
                    except RuntimeError as exc:
                        st.warning(f'Booking rejected, but posting the monday.com update failed: {exc}')
                    else:
                        st.success('Booking rejected and reason posted to monday.com.')
                    st.rerun()
    if staged:
        st.subheader('Visual allocation staging')
        st.dataframe([{'Booking':pending_by_id[i]['name'],'Lane':loc[0],'Area':loc[1]} for i,loc in staged],hide_index=True)
    if errors:st.error('; '.join(errors))
    # Validate the proposed set together, not one selection at a time.
    validation=[]
    for item_id,loc in staged:
        r=pending_by_id[item_id]
        other=booking_objects(data,exclude=item_id)
        # Other staged requests are treated as assigned, not as unassigned reservations.
        # We check the whole batch against the latest data again on Confirm.
        try:
            from gap_capacity_engine import Booking
            for other_id,other_loc in staged:
                if other_id==item_id:continue
                other=[b for b in other if str(b.id)!=other_id]
                other_row=pending_by_id[other_id]
                other.append(Booking(id=str(other_id),vehicle=normalize_vehicle(other_row['mode']),
                                     department=other_row['department'],start=other_row['start'].replace(tzinfo=None),
                                     end=other_row['end'].replace(tzinfo=None),status='Confirmed',lane=other_loc[0],location=other_loc[1]))
            mins=int((r['end']-r['start']).total_seconds()/60)
            valid=allowed_locations(rules,other,normalize_vehicle(r['mode']),
                r['start'].replace(tzinfo=None),r['end'].replace(tzinfo=None),mins,r['department'])
            validation.append((item_id,loc,loc in valid))
        except (ValueError,RuntimeError,TypeError) as exc:
            validation.append((item_id,loc,False));errors.append(f'{r["name"]}: {exc}')
    if validation:
        st.dataframe([{'Booking':pending_by_id[i]['name'],'Location':loc[1],
                       'Batch validation':'Valid' if ok else 'Blocked'} for i,loc,ok in validation],hide_index=True)
    all_valid=bool(validation) and all(ok for _,_,ok in validation) and not errors
    ack=st.checkbox('Confirm these validated allocations in monday.com',key='visual_batch_ack')
    if st.button('Confirm all staged allocations',type='primary',disabled=not (all_valid and ack)):
        success=[];failed=[]
        for item_id,loc,_ in validation:
            try:
                _,fresh_cols,raw=load_board(bid)
                fresh=records(raw,fresh_cols)
                target=next((r for r in fresh if str(r['id'])==item_id),None)
                if not target or target['status'].strip().casefold()!='submitted':raise ValueError('Booking changed')
                remaining=booking_objects(fresh,exclude=item_id)
                mins=int((target['end']-target['start']).total_seconds()/60)
                allowed=allowed_locations(rules,remaining,normalize_vehicle(target['mode']),
                    target['start'].replace(tzinfo=None),target['end'].replace(tzinfo=None),mins,target['department'])
                if loc not in allowed:raise ValueError('Location unavailable on fresh FCFS check')
                update(bid,item_id,values(fresh_cols,{'status':'Confirmed','lane':loc[0],'bay':loc[1]}))
                success.append(item_id)
            except (ValueError,RuntimeError,KeyError) as exc:failed.append((item_id,str(exc)))
        cached_board.clear()
        st.session_state['gap_visual_staged']=[x for x in staged_raw if str(x.get('id')) not in success]
        if success:st.success(f'{len(success)} confirmed in monday.com')
        if failed:st.error('Some bookings were not confirmed: '+str(failed))
        if success and not failed:st.rerun()
elif page=='Slot calendar' and role in ('Scheduler','Admin') and calendar_view=='Plant View':
    if role not in ('Scheduler','Admin'):st.error('Scheduler or Admin access required.');st.stop()
    import streamlit.components.v1 as components
    from gap_capacity_engine import pools
    rules=capacity_rules()
    day_col,hour_col=st.columns([1,2])
    with day_col:day=st.date_input('Date',datetime.now(TZ).date(),key='scheduler_calendar_date')
    # A list click updates the slider before the slider widget is created.
    day_start=datetime.combine(day,time.min,tzinfo=TZ)
    day_end=day_start+timedelta(days=1)
    daily=sorted([r for r in data if is_active(r.get('status','')) and r.get('start')
                  and r.get('end') and r['start']<day_end and day_start<r['end']],
                 key=lambda r:(r['start'],str(r['id'])))
    if st.session_state.get('plant_jump_day')!=day.isoformat():
        st.session_state['plant_jump_day']=day.isoformat()
        st.session_state.pop('plant_jump_booking',None)
    def jump_to_booking(booking_id):
        booking=next((r for r in daily if str(r['id'])==str(booking_id)),None)
        if booking:
            # Clamp bookings outside the displayed operating-hour slider.
            target=max(9,min(21,max(booking['start'],day_start).hour))
            st.session_state['plant_map_hour']=f'{target:02d}:00'
            st.session_state['plant_jump_booking']=str(booking_id)
    with hour_col:hour=st.select_slider('Hour',options=[f'{h:02d}:00' for h in range(9,22)],key='plant_map_hour')
    begin=datetime.combine(day,time(int(hour[:2])),tzinfo=TZ)
    finish=begin+timedelta(hours=1)
    capacity=pools(rules)
    all_keys=sorted({r.key for r in rules})
    # Positions refer to the clean 3:2 engineering-layout illustration.
    position=plant_position
    cards=[]
    for key in all_keys:
        assigned,pending=location_bookings(data,key,begin,finish,rules)
        fixed=[r for r in assigned if r['status'].strip().casefold() in ('confirmed','approved')]
        cap=sum(v for pool,v in capacity.items() if pool[0]==key)
        x,y=position(key)
        cards.append({'lane':key[0],'area':key[1],'x':x,'y':y,'used':len(fixed),'cap':cap,
                      'pending':len(pending),'fixed':[{'type':r['mode'],'number':r['vehicle'],
                      'description':r['name'],'department':r['department'],
                      'start':r['start'].strftime('%d %b %H:%M'),'end':r['end'].strftime('%d %b %H:%M')} for r in fixed],
                      'competing':[{'type':r['mode'],'number':r['vehicle'],
                      'description':r['name'],'department':r['department']} for r in pending]})
    map_path=Path(__file__).with_name('LayoutPlant.png')
    if not map_path.exists():st.error('LayoutPlant.png is missing from the app folder.');st.stop()
    image_data=base64.b64encode(map_path.read_bytes()).decode('ascii')
    payload=json.dumps(cards).replace('</','<\\/')
    markup="""<div class="map-toolbar"><button id="zoom-out" type="button">−</button><span id="zoom-level">100%</span><button id="zoom-in" type="button">+</button><button id="zoom-reset" type="button">Reset</button></div><div id="plant-ui"><div class="map"><div class="map-canvas"><img alt="GAP plant layout" src="data:image/png;base64,__IMAGE__"><div id="markers"></div></div></div><aside><h3 id="title">Select a location</h3><div id="detail" aria-live="polite">Click any occupancy card to view confirmed vehicles and pending competition.</div><p class="hint">Read-only prototype · Physical positions are approximate.</p></aside></div>
<style>
#plant-ui{display:grid;grid-template-columns:minmax(0,4fr) minmax(200px,1fr);gap:12px;font:13px system-ui;color:#1c234a}
.map-toolbar{display:flex;align-items:center;gap:8px;margin:0 0 8px;font:13px system-ui;color:#1c234a}.map-toolbar button{border:1px solid #aab6c8;background:white;border-radius:6px;padding:5px 12px;cursor:pointer}.map-toolbar button:focus-visible{outline:3px solid #f5821f}
#plant-ui .map{aspect-ratio:3/2;height:auto;position:relative;overflow:auto;background:#e5eaf0;border-radius:12px}
#plant-ui .map-canvas{width:100%;aspect-ratio:3/2;position:relative;zoom:1}
#plant-ui .map img{width:100%;height:100%;object-fit:fill;display:block}
#plant-ui #markers{position:absolute;inset:0}
.lane-labels{position:absolute;inset:0;pointer-events:none;z-index:1}.lane-labels span{position:absolute;left:1.5%;background:#1d3567;color:white;padding:2px 5px;border-radius:4px;font-size:10px;font-weight:700;white-space:nowrap}.lane-labels .jetty{left:auto;right:1%;top:50%;background:#f5821f} #plant-ui .mark{position:absolute;transform:translate(-50%,-50%);border:2px solid #258349;background:#effcf3;color:#143c2a;border-radius:9px;padding:5px 7px;width:112px;max-height:72px;overflow:hidden;white-space:normal;overflow-wrap:break-word;cursor:pointer;box-shadow:0 2px 7px #0005;font-size:10px;line-height:1.35;text-align:center}
#plant-ui .mark.full{border-color:#b42332;background:#fff0f1;color:#8e1726}
#plant-ui .mark.partial{border-color:#c78c12;background:#fff8dc;color:#704d0b}
#plant-ui .mark:hover,#plant-ui .mark:focus-visible{outline:3px solid #f5821f;z-index:5}
#plant-ui .mark strong{display:block;font-size:11px;max-height:28px;overflow:hidden}
#plant-ui .mark .vehicle{display:block;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:112px}
#plant-ui aside{background:#f6f8fc;border:1px solid #d6dce7;border-radius:12px;padding:12px;overflow:auto;max-height:540px}
#plant-ui aside h3{margin:0 0 12px;font-size:17px}
#plant-ui .entry{border:1px solid #d4dbe5;background:white;border-radius:8px;padding:8px;margin:7px 0}
#plant-ui .hint{font-size:11px;color:#606c82}
@media(max-width:640px){#plant-ui{grid-template-columns:1fr}#plant-ui .map{height:440px}#plant-ui aside{max-height:300px}}
@media(prefers-color-scheme:dark){#plant-ui aside{background:#20283b;color:#f3f6ff}#plant-ui .entry{background:#29344a;color:#f3f6ff}}
</style>
<script>
(()=>{const root=document.getElementById('plant-ui');const data=__DATA__;const selected=__SELECTED__;const markers=root.querySelector('#markers');const detail=root.querySelector('#detail');const title=root.querySelector('#title');const canvas=root.querySelector('.map-canvas');let zoom=1;function setZoom(v){zoom=Math.max(1,Math.min(2.5,v));canvas.style.zoom=zoom;document.getElementById('zoom-level').textContent=Math.round(zoom*100)+'%'}document.getElementById('zoom-in').onclick=()=>setZoom(zoom+.25);document.getElementById('zoom-out').onclick=()=>setZoom(zoom-.25);document.getElementById('zoom-reset').onclick=()=>{setZoom(1);root.querySelector('.map').scrollTo(0,0)};
function el(tag,text,cls){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e}
function show(c){title.textContent=c.lane+' | '+c.area;detail.replaceChildren();detail.append(el('p','Confirmed occupancy: '+c.used+' / '+c.cap));
 detail.append(el('h4','Confirmed vehicles'));if(!c.fixed.length)detail.append(el('p','No confirmed vehicles for this hour.'));
 c.fixed.forEach(b=>{const box=el('div',undefined,'entry');box.append(el('strong',b.type+' · '+b.number),el('div',b.description+' · '+b.department),el('div',b.start+' to '+b.end));detail.append(box)});
 detail.append(el('h4','Pending competing requests: '+c.pending));c.competing.forEach(b=>{const box=el('div',undefined,'entry');box.append(el('strong',b.type+' · '+b.number),el('div',b.description+' · '+b.department));detail.append(box)})}
 data.forEach(c=>{const b=el('button',undefined,'mark '+(c.cap>0&&c.used>=c.cap?'full':c.used?'partial':''));b.type='button';b.dataset.lane=c.lane;b.dataset.area=c.area;b.style.left=c.x+'%';b.style.top=c.y+'%';b.title=c.lane+' | '+c.area+' · '+c.used+'/'+c.cap;b.append(el('strong',c.area),el('span',c.used+'/'+c.cap));if(c.fixed.length)b.append(el('span',c.fixed[0].type+' · '+c.fixed[0].number+(c.fixed.length>1?' +'+(c.fixed.length-1)+' more':''),'vehicle'));if(c.pending)b.append(el('small',c.pending+' pending'));b.addEventListener('click',()=>show(c));markers.append(b)});
   if(selected){
     const target=data.find(c=>c.lane.trim().toLowerCase()===selected.lane.trim().toLowerCase()&&c.area.trim().toLowerCase()===selected.area.trim().toLowerCase());
     if(target){show(target);const marker=[...markers.querySelectorAll('button')].find(b=>b.dataset.lane===target.lane&&b.dataset.area===target.area);if(marker){marker.classList.add('selected');marker.setAttribute('aria-current','true')}}
     else{title.textContent=selected.lane&&selected.area?selected.lane+' | '+selected.area:'Selected booking';detail.replaceChildren()}
     const box=el('div',undefined,'entry selected-booking');
     box.append(el('strong',selected.name+' · '+selected.status),el('div',selected.vehicle+' · '+selected.number),el('div',selected.department),el('div',selected.start+' to '+selected.end),el('div',selected.lane&&selected.area?selected.lane+' | '+selected.area:'No confirmed physical assignment'));
     detail.prepend(box);
   }else if(data.length)show(data[0]);})();
</script>"""
    selected_booking=next((r for r in daily if str(r['id'])==st.session_state.get('plant_jump_booking')),None)
    selected_payload=json.dumps({
        'name':selected_booking['name'],'status':selected_booking['status'],
        'vehicle':selected_booking['mode'],'number':selected_booking['vehicle'],
        'department':selected_booking['department'],
        'start':selected_booking['start'].strftime('%d %b %Y %H:%M'),
        'end':selected_booking['end'].strftime('%d %b %Y %H:%M'),
        'lane':selected_booking.get('lane',''),'area':selected_booking.get('bay','')
    } if selected_booking else None).replace('</','<\\/')
    markup=markup.replace('__SELECTED__',selected_payload)
    markup=markup.replace('__IMAGE__',image_data).replace('__DATA__',payload)
    expanded=st.toggle('⛶ Expand Plant View',key='plant_map_expanded',help='Enlarge the map; daily bookings remain available below it.')
    if expanded:
        st.caption('Expanded map · Use + / − to zoom and scroll inside the map to inspect locations.')
        list_col,map_col=st.columns([1,99],gap='small')
    else:
        list_col,map_col=st.columns([15,85],gap='small')
    def render_daily_bookings():
        st.markdown('**Bookings for the day**')
        confirmed_count=sum(r['status'].strip().casefold() in ('confirmed','approved') for r in daily)
        st.caption(f'{len(daily)} bookings · {confirmed_count} confirmed · {len(daily)-confirmed_count} pending')
        if not daily:st.info('No active bookings for this date.')
        with st.container(height=530 if not expanded else 230,border=True):
            for r in daily:
                is_fixed=r['status'].strip().casefold() in ('confirmed','approved')
                status='Confirmed' if is_fixed else 'Submitted'
                label=f"{('Continues' if r['start']<day_start else r['start'].strftime('%H:%M'))} · {r['name']}\n{r['mode']} · {r['vehicle']}\n{status}"
                st.button(label,key='plant_jump_'+str(r['id']),use_container_width=True,
                          on_click=jump_to_booking,args=(r['id'],))
    if not expanded:
        with list_col:render_daily_bookings()
    with map_col:
        components.html(markup,height=900 if expanded else 690,scrolling=False)
    if expanded:
        with st.expander('Bookings for the day',expanded=False):render_daily_bookings()
    st.caption('Map cards reflect the selected hour. Confirmed bookings occupy capacity; submitted bookings are shown separately as potential competition.')
elif page=='Book transport':
    st.info('Available booking durations depend on the selected vehicle type. Please submit bookings at least 24 hours in advance.')
    rules=capacity_rules()
    dept='Scheduler' if role=='Scheduler' else (st.selectbox('Booking department',['Production','Purchasing','Logistics'],key='booking_department') if role=='Admin' else role)
    if role in ('Production','Purchasing','Logistics','Scheduler'):st.caption('Booking department: '+dept)
    allowed=vehicle_options(rules,dept)
    # Scheduler booking UI excludes containers and trucks; Admin retains all configured options.
    if role=='Scheduler':
        excluded={'Truck','20FT Container','40FT Container'}
        allowed=[v for v in allowed if normalize_vehicle(v) not in excluded]
    if not allowed:st.error('No vehicle types configured for this department.');st.stop()
    mode=st.selectbox('Vehicle type',allowed,key='booking_vehicle_type')
    day=st.date_input('Arrival date',now.date()+timedelta(days=2),key='booking_day')
    start_label=st.selectbox('Planned Start Time',[f'{h:02d}:00' for h in range(9,22)],key='booking_start_time')
    duration_choices=[d for d in allowed_durations(rules,mode,dept) if d in (60,180,1440)]
    if not duration_choices:st.error('No duration is permitted for this vehicle.');st.stop()
    labels={60:'1 Hour',180:'3 Hours',1440:'24 Hours'}
    minutes=st.selectbox('Booking duration',duration_choices,format_func=lambda x:labels[x],key='booking_duration')
    slot_label=start_label
    period=period_from_start_duration(day,start_label,labels[minutes])
    if period is None:st.error('Invalid start time or duration.');st.stop()
    start_naive,end_naive=period
    start=start_naive.replace(tzinfo=TZ)
    end=end_naive.replace(tzinfo=TZ)
    st.caption(f'Booking period: {start:%d %b %Y %H:%M} to {end:%d %b %Y %H:%M} (Singapore time)')
    try:
        current=booking_objects(data)
        available,capacity,occupied_count=capacity_status(rules,current,mode,start_naive,end_naive,minutes,dept)
    except (RuntimeError,ValueError) as exc:
        st.error(str(exc));st.stop()
    a,b,c=st.columns(3)
    a.metric('Eligible physical capacity',capacity)
    b.metric('Competing overlapping reservations',occupied_count)
    c.metric('Can accept booking','Yes' if available else 'No')
    if not available:st.error('No department-permitted physical allocation is available throughout the requested booking period.')
    if start<datetime.now(TZ)+timedelta(hours=24):st.warning('Bookings must be submitted at least 24 hours ahead.')
    oauth_booker=role in ('Production','Purchasing','Logistics')
    if oauth_booker:
        requestor_id=str(st.session_state.get('oauth_user_id') or '')
        requester=st.session_state.get('oauth_user_name') or ''
        if not requestor_id or not requester or not st.session_state.get('oauth_authenticated'):
            st.error('Verified monday.com identity is required to book transport.')
            st.stop()
        user_lookup={requestor_id:{'id':requestor_id,'name':requester,'email':''}}
    else:
        try:
            monday_users=load_monday_users()
        except RuntimeError as exc:
            st.error(f'Unable to retrieve permitted monday.com requestors: {exc}')
            st.stop()
        if not monday_users:
            st.error('No eligible active requestors returned. Submission is disabled.')
            st.stop()
        user_lookup={str(u['id']):u for u in monday_users}
    with st.form('booking'):
        a,b=st.columns(2)
        a.text_input('Department',value=dept,disabled=True)
        b.text_input('Vehicle type',value=mode,disabled=True)
        vehicle=a.text_input('Vehicle number')
        transporter=b.text_input('Transporter company')
        po=st.text_input('PO / container number')
        cargo=st.text_area('Cargo / purpose')
        name=st.text_input('Booking description')
        if oauth_booker:
            st.text_input('Requestor (verified monday.com login)',value=requester,disabled=True)
            email=''  # OAuth me response is not used as a writable email field.
        else:
            requestor_id=st.selectbox('Requestor (monday.com users)',list(user_lookup),
                format_func=lambda uid:f"{user_lookup[uid]['name']} ({user_lookup[uid].get('email') or 'no email'})")
            requester=user_lookup[requestor_id]['name']
            email=user_lookup[requestor_id].get('email') or ''
            st.caption('Requestor email is taken from the selected monday.com account.')
        submit=st.form_submit_button('Submit booking',type='primary',disabled=(not available or start<datetime.now(TZ)+timedelta(hours=24)))
    if submit:
        if oauth_booker and (not st.session_state.get('oauth_authenticated') or str(st.session_state.get('oauth_user_id') or '')!=requestor_id):
            st.error('Your authenticated monday.com session is no longer valid.')
        elif not all(x.strip() for x in [vehicle,transporter,po,cargo,name,requester]):
            st.error('Complete all required fields.')
        else:
            try:
                _,fresh_cols,fresh_items=load_board(bid)
                fresh=records(fresh_items,fresh_cols)
                current=booking_objects(fresh)
                if not feasible(rules,current,mode,start_naive,end_naive,minutes,dept,True)[0]:
                    st.error('Capacity has filled. Select another timeslot.')
                else:
                    fields={'status':'Submitted','department':dept,'mode':mode,'vehicle':vehicle.strip(),
                            'transporter':transporter.strip(),'date':day,'slot':slot_label,
                            'scheduled':start,'duration':labels[minutes],
                            'cargo':cargo.strip(),'po':po.strip(),'email':email.strip()}
                    if fresh_cols.get('requestor'):
                        if fresh_cols['requestor']['type']=='people':fields['requestor']=requestor_id
                        elif fresh_cols['requestor']['type'] in ('text','long_text'):fields['requestor']=requester.strip()
                    result=create(bid,name.strip(),values(fresh_cols,fields))
                    cached_board.clear()
                    st.success(f'Booking submitted: {result["id"]}')
                    if result.get('url'):st.link_button('Open booking in monday.com',result['url'])
            except (RuntimeError,ValueError) as exc:st.error(str(exc))
elif page=='Slot calendar' and role in ('Scheduler','Admin'):
    from gap_capacity_engine import pools
    rules=capacity_rules()
    keys=sorted({r.key for r in rules})
    lane=st.selectbox('Assigned Lane',sorted({k[0] for k in keys}),key='sched_lane')
    area=st.selectbox('Assigned Bay / Area',sorted({k[1] for k in keys if k[0]==lane}),key='sched_area')
    key=(lane,area)
    capacity=sum(v for k,v in pools(rules).items() if k[0]==key)
    view={'Daily':'Day','Weekly':'Week','Monthly':'Month'}[calendar_view] 
    chosen=st.date_input('Reference date',datetime.now(TZ).date(),key='scheduler_calendar_date')
    if view=='Day':days=[chosen]
    elif view=='Week':days=[chosen-timedelta(days=chosen.weekday())+timedelta(days=i) for i in range(7)]
    else:
        first=chosen.replace(day=1)
        following=(first.replace(day=28)+timedelta(days=4)).replace(day=1)
        days=[first+timedelta(days=i) for i in range((following-first).days)]
    confirmed=[r for r in data if r['status'].strip().casefold() in ('confirmed','approved') and
               r.get('start') and r.get('end') and (r.get('lane'),r.get('bay'))==key]
    pending=[r for r in data if r['status'].strip().casefold()=='submitted' and r.get('start') and r.get('end')
             and ((r.get('lane') and r.get('bay') and (r['lane'],r['bay'])==key) or
             (not (r.get('lane') and r.get('bay')) and any(x.key==key and x.stakeholder==r['department']
                   and x.vehicle==normalize_vehicle(r['mode']) for x in rules)))]
    def hour(d,h):
        a=datetime.combine(d,time(h),tzinfo=TZ);b=a+timedelta(hours=1)
        cf=[r for r in confirmed if r['start']<b and a<r['end']]
        pn=[r for r in pending if r['start']<b and a<r['end']]
        return {'Hour':f'{h:02d}:00','Confirmed / capacity':f'{len(cf)}/{capacity}',
                'Vehicle types':', '.join(f"{r['mode']} ({r['vehicle']})" for r in cf),
                'Pending candidates':len(pn)}
    st.caption('Confirmed vehicles occupy this location. Submitted bookings are potential competitors, not physical occupancy.')
    if view=='Day':st.dataframe(pd.DataFrame([hour(chosen,h) for h in range(9,22)]),hide_index=True,use_container_width=True)
    elif view=='Week':
        grid=[]
        for h in range(9,22):
            row={'Hour':f'{h:02d}:00'}
            for d in days:
                x=hour(d,h)
                row[d.strftime('%a %d %b')]=x['Confirmed / capacity']+' '+(x['Vehicle types'] or f"{x['Pending candidates']} pending")
            grid.append(row)
        st.dataframe(pd.DataFrame(grid),hide_index=True,use_container_width=True)
    else:
        st.subheader(chosen.strftime('%B %Y'))
        headings=st.columns(7)
        for c,n in zip(headings,['Mon','Tue','Wed','Thu','Fri','Sat','Sun']):c.markdown('**'+n+'**')
        for week in calendar.Calendar(firstweekday=0).monthdatescalendar(chosen.year,chosen.month):
            cells=st.columns(7)
            for c,d in zip(cells,week):
                if d.month!=chosen.month:c.caption(d.strftime('%d %b'));continue
                a=datetime.combine(d,time.min,tzinfo=TZ);b=a+timedelta(days=1)
                cf=sum(r['start']<b and a<r['end'] for r in confirmed)
                pn=sum(r['start']<b and a<r['end'] for r in pending)
                c.markdown('**'+str(d.day)+'**');c.caption(f'{cf} confirmed | {pn} pending')
    start=datetime.combine(min(days),time.min,tzinfo=TZ)
    end=datetime.combine(max(days)+timedelta(days=1),time.min,tzinfo=TZ)
    for title,rows in [('Confirmed bookings',confirmed),('Pending competing requests',pending)]:
        visible=[r for r in rows if r['start']<end and start<r['end']]
        st.subheader(title)
        if visible:
            st.dataframe(pd.DataFrame([{'Booking':r['name'],'Vehicle Type':r['mode'],
                'Vehicle Number':r['vehicle'],'Department':r['department'],
                'Requestor':r['requestor'],'Start':str(r['start']),'End':str(r['end']),
                'Duration':r['duration'],'Status':r['status']} for r in visible]),
                hide_index=True,use_container_width=True)
        else:st.caption('None for the selected period.')

elif page=='Slot calendar':
    rules=capacity_rules()
    try:bookings=booking_objects(data)
    except RuntimeError as exc:st.error(str(exc));st.stop()
    calendar_department=role if role in ('Production','Purchasing','Logistics') else None
    vehicles=vehicle_options(rules,calendar_department) if calendar_department else sorted({r.vehicle for r in rules})
    if not vehicles:st.error('No vehicle types permitted.');st.stop()
    vehicle=st.selectbox('Vehicle type',vehicles,key='calendar_vehicle')
    view=st.radio('View',['Day','Week','Month'],horizontal=True)
    chosen=st.date_input('Reference date',now.date(),key='calendar_date')
    if view=='Day':days=[chosen]
    elif view=='Week':days=[chosen-timedelta(days=chosen.weekday())+timedelta(days=i) for i in range(7)]
    else:
        first=chosen.replace(day=1)
        next_month=(first.replace(day=28)+timedelta(days=4)).replace(day=1)
        days=[first+timedelta(days=i) for i in range((next_month-first).days)]
    cutoff=datetime.now(TZ)+timedelta(hours=24)
    def hour_info(d,h):
        start=datetime.combine(d,time(h))
        end=start+timedelta(hours=1)
        # Hourly availability is an indicative one-hour snapshot, not a guarantee for a 24-hour booking.
        ok,cap,count=feasible(rules,bookings,vehicle,start,end,60,calendar_department or '',True)
        eligible=start.replace(tzinfo=TZ)>=cutoff
        return {'Start':start,'Competing':count,'Capacity':cap,
                'Availability':('Not bookable' if not eligible else 'Available' if ok else 'Full')}
    if view=='Day':
        rows=[hour_info(chosen,h) for h in range(9,22)]
        st.dataframe(pd.DataFrame([{'Time':x['Start'].strftime('%H:%M'),
            'Competing reservations':x['Competing'],'Eligible capacity':x['Capacity'],
            'Availability':x['Availability']} for x in rows]),hide_index=True,use_container_width=True)
    elif view=='Week':
        # Hour rows, date columns. Each cell represents the occupancy of that hour.
        grid=[]
        for h in range(9,22):
            line={'Hour':f'{h:02d}:00'}
            for d in days:
                x=hour_info(d,h)
                line[d.strftime('%a %d %b')]=f"{x['Occupied']}/{x['Capacity']}" if x['Availability']!='Not bookable' else 'Not bookable'
            grid.append(line)
        st.dataframe(pd.DataFrame(grid),hide_index=True,use_container_width=True)
    else:
        import calendar as calendar_lib
        first=chosen.replace(day=1)
        st.subheader(first.strftime('%B %Y'))
        weekday_names=['Mon','Tue','Wed','Thu','Fri','Sat','Sun']
        headings=st.columns(7)
        for column,name in zip(headings,weekday_names):
            column.markdown('**'+name+'**')
        for week in calendar_lib.Calendar(firstweekday=0).monthdatescalendar(first.year,first.month):
            columns=st.columns(7)
            for col,d in zip(columns,week):
                if d.month!=first.month:
                    col.caption(d.strftime('%d %b'))
                    continue
                hours=[hour_info(d,h) for h in range(9,22)]
                bookable=[x for x in hours if x['Availability']!='Not bookable']
                available_hours=sum(x['Availability']=='Available' for x in bookable)
                col.markdown('**'+str(d.day)+'**')
                col.caption(f'{available_hours}/{len(bookable)} hours available' if bookable else 'Not bookable')
    if role in ('Scheduler','Admin'):
        st.subheader('Booking details')
        show_table([r for r in data if r['start'] and r.get('end') and
                    normalize_vehicle(r['mode'])==vehicle and
                    any(r['start'].date()<=d and r['end']>datetime.combine(d,time.min,TZ) for d in days)])

elif page=='My bookings':
    if not cols.get('requestor'):
        st.error('Requestor column is missing from the board.');st.stop()
    if role in ('Production','Purchasing','Logistics'):
        uid=str(st.session_state.get('oauth_user_id') or '')
        if not st.session_state.get('oauth_authenticated') or not uid:
            st.error('Sign in with monday.com to view your bookings.');st.stop()
        if cols['requestor']['type']!='people':
            st.error('Requestor must be a monday.com People column.');st.stop()
        mine=[r for r in data if uid in r['requestor_ids']]
    else:
        mine=list(data)
    # Rolling two-calendar-month window, while retaining every future/current booking.
    today=datetime.now(TZ)
    cutoff_day=(pd.Timestamp(today.date())-pd.DateOffset(months=2)).date()
    cutoff=datetime.combine(cutoff_day,datetime.min.time(),tzinfo=TZ)
    def keep_recent(r):
        end=r.get('end') or r.get('start')
        return end is None or end>=cutoff or (r.get('start') and r['start']>=today)
    mine=[r for r in mine if keep_recent(r)]
    mine.sort(key=lambda r:r.get('start') or today,reverse=True)
    def active_booking(r):
        status=(r.get('status') or '').strip().casefold()
        return status not in ('rejected','cancelled','canceled') and (r.get('end') or r.get('start') or today)>=today
    active=[r for r in mine if active_booking(r)]
    history=[r for r in mine if not active_booking(r)]
    st.caption(f'Showing the last two months of history (since {cutoff_day:%d %b %Y}) and all upcoming bookings. Older records remain in monday.com.')
    def booking_grid(rows):
        if not rows:
            st.info('No bookings in this section.');return
        entries=[]
        for r in rows:
            entry={'Booking':r['name'],'Requestor':r.get('requestor',''),
                   'Department':r.get('department',''),
                   'Start':r['start'].strftime('%d %b %Y %H:%M') if r.get('start') else '',
                   'End':r['end'].strftime('%d %b %Y %H:%M') if r.get('end') else '',
                   'Vehicle':r.get('vehicle',''),'Status':r.get('status',''),
                   'Assigned Lane':r.get('lane',''),'Assigned Bay / Area':r.get('bay','')}
            entries.append(entry)
        st.dataframe(pd.DataFrame(entries),hide_index=True,use_container_width=True)
    st.subheader(f'Active / upcoming bookings ({len(active)})')
    booking_grid(active)
    with st.expander(f'Past / rejected bookings ({len(history)})',expanded=False):
        visible=history
        if role in ('Scheduler','Admin'):
            query=st.text_input('Search recent booking history',key='my_booking_history_search',placeholder='Booking, requestor, vehicle, department, PO or transporter')
            if query.strip():
                q=query.strip().casefold()
                visible=[r for r in visible if any(q in str(r.get(k,'')).casefold() for k in ('name','requestor','vehicle','department','po','transporter','cargo','id'))]
        booking_grid(visible)
    # Actions remain subject to the original role/status and 24-hour restrictions.
    if mine:
        st.subheader('Booking details and actions')
        selected_id=st.selectbox('Select my booking',[r['id'] for r in mine],
            format_func=lambda i:next(f"{r['name']} | {r['status']} | {r['start']:%d %b %Y %H:%M}" if r['start'] else r['name'] for r in mine if r['id']==i))
        selected=next(r for r in mine if r['id']==selected_id)
        details={'Booking':selected['name'],'Department':selected['department'],'Requestor':selected['requestor'],
                 'Vehicle type':selected['mode'],'Vehicle number':selected['vehicle'],
                 'Transporter company':selected['transporter'],'PO / container number':selected['po'],
                 'Cargo / purpose':selected['cargo'],'Start':str(selected['start'] or ''),
                 'End':str(selected.get('end') or ''),'Duration':selected['duration'],
                 'Status':selected['status'],'Assigned lane':selected['lane'],
                 'Assigned bay / area':selected['bay'],'Delivery status':selected['delivery'],
                 'Requestor email':selected['email'],'Rejection reason':selected.get('remark','')}
        st.dataframe(pd.DataFrame([{'Field':k,'Value':v} for k,v in details.items()]),hide_index=True,use_container_width=True)
        # Changes to the time slot, date, vehicle type, department and requestor are prohibited.
        editable=selected['status']=='Submitted' and selected['start'] and selected['start']>=datetime.now(TZ)+timedelta(hours=24)
        if not editable:
            st.info('Only Submitted bookings can be edited or cancelled at least 24 hours before their start. For cancellation of a Confirmed booking, please contact Lestor directly.')
        else:
            with st.expander('Edit non-scheduling details'):
                with st.form('edit_booking_'+str(selected_id)):
                    edit_name=st.text_input('Booking description',value=selected['name'])
                    edit_vehicle=st.text_input('Vehicle number',value=selected['vehicle'])
                    edit_transporter=st.text_input('Transporter company',value=selected['transporter'])
                    edit_po=st.text_input('PO / container number',value=selected['po'])
                    edit_cargo=st.text_area('Cargo / purpose',value=selected['cargo'])
                    save=st.form_submit_button('Save changes')
                if save:
                    if not all(x.strip() for x in (edit_name,edit_vehicle,edit_transporter,edit_po,edit_cargo)):
                        st.error('Complete all required fields.')
                    else:
                        try:
                            _,fresh_cols,fresh_items=load_board(bid)
                            fresh=next((r for r in records(fresh_items,fresh_cols) if str(r['id'])==str(selected_id)),None)
                            authorized=role in ('Scheduler','Admin') or (fresh and uid in fresh['requestor_ids'])
                            if not fresh or not authorized or fresh['status']!='Submitted' or not fresh['start'] or fresh['start']<datetime.now(TZ)+timedelta(hours=24):
                                st.error('Booking changed or you no longer have permission to edit it.')
                            else:
                                update(bid,selected_id,values(fresh_cols,{'vehicle':edit_vehicle.strip(),'transporter':edit_transporter.strip(),'po':edit_po.strip(),'cargo':edit_cargo.strip()}))
                                if edit_name.strip()!=fresh['name']:
                                    graphql('mutation($id:ID!,$name:String!){change_item_name(item_id:$id,name:$name){id}}',{'id':str(selected_id),'name':edit_name.strip()})
                                cached_board.clear();st.success('Booking details updated.');st.rerun()
                        except RuntimeError as exc:st.error(str(exc))
            with st.expander('Cancel booking'):
                st.warning('Cancellation releases the reserved capacity and cannot be undone here.')
                confirmed=st.checkbox('I confirm cancellation of this booking',key='cancel_confirm_'+str(selected_id))
                if st.button('Cancel booking',disabled=not confirmed,key='cancel_'+str(selected_id)):
                    try:
                        _,fresh_cols,fresh_items=load_board(bid)
                        fresh=next((r for r in records(fresh_items,fresh_cols) if str(r['id'])==str(selected_id)),None)
                        authorized=role in ('Scheduler','Admin') or (fresh and uid in fresh['requestor_ids'])
                        if not fresh or not authorized or fresh['status']!='Submitted' or not fresh['start'] or fresh['start']<datetime.now(TZ)+timedelta(hours=24):
                            st.error('Booking changed or cancellation is no longer permitted.')
                        else:
                            update(bid,selected_id,values(fresh_cols,{'status':'Cancelled'}))
                            cached_board.clear();st.success('Booking cancelled.');st.rerun()
                    except RuntimeError as exc:st.error(str(exc))

elif page=='Pending approvals':
    pending=sorted([r for r in data if r['status']=='Submitted'],key=lambda r:r['start'] or now)
    show_table(pending,include_requestor=True)
    if pending:
        item_id=st.selectbox('Select booking',[r['id'] for r in pending],format_func=lambda i:next(f'{r["name"]} · {r["vehicle"]}' for r in pending if r['id']==i))
        selected=next(r for r in pending if r['id']==item_id)
        rules=capacity_rules()
        try:
            existing=booking_objects(data,exclude=item_id)
            if not selected['start'] or not selected.get('end'):raise RuntimeError('Booking is missing start or end time.')
            minutes=int((selected['end']-selected['start']).total_seconds()/60)
            locations=allowed_locations(rules,existing,normalize_vehicle(selected['mode']),
                selected['start'].replace(tzinfo=None),selected['end'].replace(tzinfo=None),minutes,selected['department'])
        except (RuntimeError,ValueError) as exc:
            st.error(str(exc));locations=[]
        # Scheduler allocation context uses the existing board snapshot.
        # Exclude the selected request itself from competing reservations.
        if selected.get('start') and selected.get('end') and 'existing' in locals():
            start_naive=selected['start'].replace(tzinfo=None)
            end_naive=selected['end'].replace(tzinfo=None)
            vehicle_type=normalize_vehicle(selected['mode'])
            stakeholder=selected['department']
            st.subheader('Selected booking')
            a,b,c=st.columns(3)
            a.metric('Vehicle',vehicle_type)
            b.metric('Department',stakeholder)
            c.metric('Duration',selected.get('duration') or 'Not set')
            st.caption(f"{selected['start']:%d %b %Y %H:%M} to {selected['end']:%d %b %Y %H:%M} (Singapore time)")
            valid_set=set(locations)
            candidates=list(dict.fromkeys(r.key for r in rules
                if r.stakeholder==stakeholder and r.vehicle==vehicle_type))
            occupancy_rows=[]
            for lane_name,location_name in candidates:
                location_rules=[r for r in rules if r.key==(lane_name,location_name)]
                matching=[r for r in location_rules if r.vehicle==vehicle_type and r.stakeholder==stakeholder]
                # Shared location capacity is physical, not the sum of per-vehicle rows.
                shared=[r.capacity for r in location_rules if r.shared]
                cap=max(shared) if shared else sum(r.capacity for r in matching)
                fixed=[b for b in existing if b.lane==lane_name and b.location==location_name
                    and b.start<end_naive and b.end>start_naive]
                boundaries=sorted({start_naive,end_naive} |
                    {max(start_naive,b.start) for b in fixed} |
                    {min(end_naive,b.end) for b in fixed})
                peak=max((sum(b.start<=t<b.end for b in fixed) for t in boundaries[:-1]),default=0)
                # Pending bookings have not been assigned to a specific location.
                pending_competitors=[b for b in existing if b.status.casefold()=='submitted'
                    and not (b.lane and b.location) and b.start<end_naive and b.end>start_naive]
                available=(lane_name,location_name) in valid_set
                occupancy_rows.append({
                    'Assigned Lane':lane_name,'Assigned Bay / Area':location_name,
                    'Peak assigned / Capacity':f'{peak} / {cap}',
                    'Pending unassigned (overall)':len(pending_competitors),
                    'Availability':'Available' if available else 'Unavailable'})
            st.subheader('Location availability')
            if occupancy_rows:
                st.dataframe(pd.DataFrame(occupancy_rows),hide_index=True,use_container_width=True)
                st.caption('Peak assigned occupancy is fixed-location usage. Pending unassigned bookings are considered only where their permitted locations compete.')
            else:
                st.warning('No lane/location combination is configured for this department and vehicle.')
            if st.button('Refresh availability from monday.com',key='scheduler_refresh_availability'):
                cached_board.clear()
                st.rerun()
        loc=st.selectbox('Assigned location',locations,
            format_func=lambda x:f'{x[0]} | {x[1]} | Available',
            key=f'scheduler_assigned_location_{item_id}') if locations else None
        # Show only reservations that can occupy the selected location's
        # physical capacity pool, not every booking overlapping the clock time.
        if loc and selected.get('start') and selected.get('end'):
            from gap_capacity_engine import booking_pools
            chosen_rules=[r for r in rules if r.key==loc and r.vehicle==vehicle_type]
            chosen_pools={((r.key,'shared') if r.shared else (r.key,r.vehicle)) for r in chosen_rules}
            relevant=[]
            for booking in existing:
                if not (booking.start<end_naive and booking.end>start_naive):continue
                if chosen_pools.intersection(booking_pools(rules,booking)):
                    relevant.append(booking)
            fixed=[b for b in relevant if b.lane and b.location]
            unassigned=[b for b in relevant if not (b.lane and b.location)]
            st.caption(f'{loc[0]} | {loc[1]}: {len(fixed)} assigned overlapping bookings; '
                       f'{len(unassigned)} unassigned pending bookings could compete for this location.')
            with st.expander('Bookings affecting this location',expanded=bool(relevant)):
                if relevant:
                    ids={str(b.id) for b in relevant}
                    display=[]
                    for r in data:
                        if str(r['id']) not in ids:continue
                        display.append({'Booking':r['name'],'Vehicle Type':r['mode'],
                            'Vehicle':r['vehicle'],'Start':str(r['start'] or ''),
                            'End':str(r.get('end') or ''),'Status':r['status'],
                            'Assigned Lane':r.get('lane',''),
                            'Assigned Bay / Area':r.get('bay',''),
                            'Allocation':'Assigned' if r.get('lane') and r.get('bay') else 'Pending allocation'})
                    st.dataframe(pd.DataFrame(display),hide_index=True,use_container_width=True)
                else:
                    st.info('No existing bookings affect this location during the selected period.')
        if not locations:st.warning('No compatible, available location. Approval is disabled.')
        remark=st.text_area('Rejection reason')
        a,b=st.columns(2)
        approve=a.button('Confirm booking',type='primary',disabled=not bool(locations))
        reject=b.button('Reject booking')
        if approve or reject:
            if reject and not remark.strip():st.error('Enter a rejection reason.')
            else:
                try:
                    _,fresh_cols,raw=load_board(bid)
                    fresh=records(raw,fresh_cols)
                    target=next((r for r in fresh if r['id']==item_id),None)
                    if not target or target['status']!='Submitted':st.error('Booking changed; refresh.')
                    elif approve:
                        remaining=booking_objects(fresh,exclude=item_id)
                        mins=int((target['end']-target['start']).total_seconds()/60)
                        valid=allowed_locations(rules,remaining,normalize_vehicle(target['mode']),
                            target['start'].replace(tzinfo=None),target['end'].replace(tzinfo=None),mins,target['department'])
                        if loc not in valid:st.error('Location is no longer available.')
                        else:
                            update(bid,item_id,values(fresh_cols,{'status':'Confirmed','bay':loc[1],'lane':loc[0]}))
                            cached_board.clear();st.success('Booking confirmed.');st.rerun()
                    else:
                        update(bid,item_id,values(fresh_cols,{'status':'Rejected',**({'remark':remark.strip()} if fresh_cols.get('remark') else {})}))
                        cached_board.clear()
                        try:post_rejection(item_id,remark.strip())
                        except RuntimeError as exc:st.error('Rejected, but monday.com Update failed: '+str(exc));st.stop()
                        st.success('Booking rejected.');st.rerun()
                except (RuntimeError,ValueError,TypeError) as exc:st.error(str(exc))
elif page=="Today's arrivals":
    today=sorted([r for r in data if r['start'] and r['start'].date()==now.date() and r['status']=='Confirmed'],key=lambda r:r['start'])
    show_table(today)
    if today:
        item_id=st.selectbox('Select vehicle',[r['id'] for r in today],format_func=lambda i:next(f'{r["vehicle"]} · {r["start"]:%H:%M}' for r in today if r['id']==i))
        selected=next(r for r in today if r['id']==item_id)
        a,b=st.columns(2)
        action='arrival' if a.button('Mark arrived') else 'departure' if b.button('Mark departed') else None
        if action:
            if selected[action]:st.warning('Already recorded; timestamp not overwritten.')
            elif action=='departure' and not selected['arrival']:st.error('Record arrival first.')
            elif not cols.get(action) or cols[action]['type']!='date':st.error(f'{FIELDS[action]} must be a Date column with time enabled.')
            else:
                try:
                    changes={action:datetime.now(TZ)}
                    if action=='departure' and cols.get('delivery'):changes['delivery']='Completed'
                    update(bid,item_id,values(cols,changes));cached_board.clear();st.success('Timestamp recorded.');st.rerun()
                except RuntimeError as exc:st.error(str(exc))

