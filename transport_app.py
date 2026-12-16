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

TZ = ZoneInfo('Asia/Singapore')
ACTIVE = {'Submitted', 'Confirmed', 'Approved'}
FIELDS = {'status':'Booking Status','department':'Department','requestor':'Requestor',
          'transporter':'Transporter Company','mode':'Transport Mode','vehicle':'Vehicle Number',
          'date':'Planned Arrival Date','slot':'Planned Timeslot','scheduled':'Scheduled Date',
          'cargo':'Cargo / Purpose','po':'PO / Container No','bay':'Assigned Bay / Area',
          'arrival':'Actual Arrival Time','departure':'Actual Departure Time',
          'delivery':'Delivery Status','remark':'Rejection Remark','email':'App Requestor Email'}
ROLE_PAGES = {
 'Production':['Book transport','My bookings','Slot calendar'],
 'Purchasing':['Book transport','My bookings','Slot calendar'],
 'Scheduler':['Book transport','My bookings','Slot calendar','Pending approvals',"Today's arrivals"],
 'Gate':["Today's arrivals"],
 'Admin':['Book transport','My bookings','Slot calendar','Pending approvals',"Today's arrivals",'Dashboard']}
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
    q='''query($ids:[ID!]){boards(ids:$ids){name columns{id title type settings} items_page(limit:500){cursor items{id name url column_values{id text value}}}}}'''
    boards=graphql(q,{'ids':[str(board_id)]})['boards']
    if not boards: raise RuntimeError('Board not found or API token lacks permission.')
    board=boards[0]; page=board['items_page']; items=list(page['items'])
    while page['cursor']:
        page=graphql('query($cursor:String!){next_items_page(cursor:$cursor,limit:500){cursor items{id name url column_values{id text value}}}}',{'cursor':page['cursor']})['next_items_page']
        items+=page['items']
    cols={c['title'].strip().casefold():c for c in board['columns']}
    mapped={key:cols.get(title.casefold()) for key,title in FIELDS.items()}
    return board,mapped,items


def location_options(column):
    """Read allowed labels from monday.com dropdown/status column settings."""
    if not column or column.get('type') not in ('dropdown','status'):
        return []
    settings=column.get('settings') or {}
    if isinstance(settings,str):
        try:settings=json.loads(settings)
        except ValueError:return []
    if not isinstance(settings,dict):return []
    labels=settings.get('labels',{})
    if isinstance(labels,dict):
        return list(dict.fromkeys(str(v).strip() for v in labels.values() if str(v).strip()))
    if isinstance(labels,list):
        return list(dict.fromkeys(str(v.get('label') or v.get('name') or '').strip()
            for v in labels if isinstance(v,dict) and (v.get('label') or v.get('name'))))
    return []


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


def start_of(item,cols):
    # Planned Arrival Date + Planned Timeslot is the authoritative booking pair.
    # monday date `text` is localized; use the ISO date in column `value`.
    day=planned_date(item,cols)
    slot=val(item,cols,'slot')
    m=re.search(r'(\d{1,2}):(\d{2})',slot)
    if day and m:
        try:return datetime.combine(day,time(int(m.group(1)),int(m.group(2))),TZ)
        except ValueError:pass
    # Only use Scheduled Date as fallback if it includes an explicit time.
    raw=raw_json(item,cols.get('scheduled'))
    if isinstance(raw,dict) and raw.get('time'):
        return dt(raw)
    return None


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


def records(items,cols):
    return [dict(id=i['id'],name=i['name'],url=i.get('url',''),start=start_of(i,cols),requestor_ids=requestor_ids(i,cols),
                 **{key:val(i,cols,key) for key in ['status','department','requestor','transporter','mode','vehicle','cargo','po','bay','delivery','email']},
                 arrival=stamp(i,cols,'arrival'),departure=stamp(i,cols,'departure')) for i in items]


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


def show_table(rows, include_requestor=False):
    if not rows:st.info('No matching bookings.');return
    table_rows=[]
    for r in rows:
        entry={'Booking':r['name'],'Start':r['start'].strftime('%d %b %Y %H:%M') if r['start'] else 'Missing',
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
    if production and purchasing:
        return None  # Ambiguous roles must be resolved by administrator.
    if production:return 'Production'
    if purchasing:return 'Purchasing'
    return None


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
            return 'Your monday.com account is not assigned to exactly one authorized Production or Procurement team.'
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
    st.markdown('**Production / Purchasing**')
    st.caption('Use your own monday.com account. Access is determined from your GAP Production or Procurement team membership.')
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
            landing={'Scheduler':'Pending approvals','Gate':"Today's arrivals",'Admin':'Dashboard'}[choice]
            go(landing)
            st.rerun()
        else:st.error('Incorrect access code.')
    st.stop()


# The OAuth callback returns to the root Streamlit URL with code and state.
# Handle it before showing any page, and do not echo tokens or codes.
auth_error=finish_monday_oauth()
if auth_error:
    st.error(auth_error)

if 'role' not in st.session_state:login()
role=st.session_state['role']
if role in ('Production','Purchasing') and not st.session_state.get('oauth_authenticated'):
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
missing=[FIELDS[k] for k in ['status','department','transporter','mode','vehicle','date','slot','cargo','po'] if not cols.get(k)]
if missing:st.error('Missing columns: '+', '.join(missing));st.stop()
now=datetime.now(TZ)
st.title(page)
st.caption(f'{board["name"]} · Live monday.com records · Singapore time')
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

elif page=='Book transport':
    st.info('Choose an arrival date and start time to retrieve current bookings from monday.com. Each booking reserves one hour, with a maximum of three overlapping reservations.')
    # Date and time must be OUTSIDE st.form: Streamlit forms only send changed values on submit.
    a,b=st.columns(2)
    day=a.date_input('Arrival date',now.date()+timedelta(days=2),key='booking_day')
    slots=[time(h,0) for h in range(9,21)]
    t=b.selectbox('Start time',slots,format_func=lambda x:x.strftime('%H:%M'),key='booking_time')
    start=datetime.combine(day,t,TZ)
    end=start+timedelta(hours=1)
    # Every selection change reruns this script and fetches a fresh board snapshot.
    try:
        _,availability_cols,availability_items=board,cols,items
        availability_rows=records(availability_items,availability_cols)
    except RuntimeError as exc:
        st.error(f'Unable to check live capacity: {exc}')
        st.stop()
    conflicting=sorted([r for r in availability_rows if is_active(r['status']) and r['start']
                        and r['start']<end and r['start']+timedelta(hours=1)>start],
                       key=lambda r:r['start'])
    unresolved=unresolved_on_day(availability_items,availability_cols,day)
    peak=occupied(availability_rows,start)
    remaining=max(0,3-peak)
    c1,c2,c3=st.columns(3)
    c1.metric('Available capacity for selected hour',remaining)
    c2.metric('Peak overlapping bookings',f'{peak} / 3')
    c3.metric('Existing bookings intersecting window',len(conflicting))
    st.caption(f'Window: {start:%d %b %Y %H:%M} to {end:%H:%M} (Singapore time). Pending and confirmed bookings reserve capacity.')
    if unresolved:
        st.error(f'{len(unresolved)} active booking(s) on this date have unreadable time data. Booking is disabled until corrected.')
        st.write('Affected booking IDs: '+', '.join(str(i['id']) for i in unresolved))
    if peak>=3:
        st.error('This window is FULL. Choose another start time.')
    elif start<datetime.now(TZ)+timedelta(hours=24):
        st.warning('This window is less than 24 hours away and cannot be booked.')
    else:
        st.success(f'{remaining} of 3 concurrent slots available for the entire selected hour.')
    if st.button('Refresh availability from monday.com',key='refresh_capacity'):
        st.rerun()
    st.divider()
    if role in ('Scheduler','Admin'):
        dept=st.selectbox('Booking department',['Production','Purchasing'],key='booking_department')
    else:
        dept=role
        st.caption(f'Booking department: {dept}')
    try:
        monday_users=requestor_users_for(role,dept,load_monday_users())
    except RuntimeError as exc:
        st.error(f'Unable to retrieve permitted monday.com requestors: {exc}')
        st.stop()
    if not monday_users:
        st.error('No eligible active requestors in the selected monday.com team(s). Submission is disabled.')
        st.stop()
    user_lookup={str(u['id']):u for u in monday_users}
    with st.form('booking'):
        a,b=st.columns(2)
        a.text_input('Department',value=dept,disabled=True)
        mode=b.selectbox('Transport mode',['Road Tanker','ISO Tank','Container','Flexibag','Truck'])
        vehicle=a.text_input('Vehicle number')
        transporter=b.text_input('Transporter company')
        po=st.text_input('PO / container number')
        cargo=st.text_area('Cargo / purpose')
        name=st.text_input('Booking description')
        requestor_id=st.selectbox('Requestor (monday.com users)',list(user_lookup),
            format_func=lambda uid:f"{user_lookup[uid]['name']} ({user_lookup[uid].get('email') or 'no email'})")
        requester=user_lookup[requestor_id]['name']
        email=user_lookup[requestor_id].get('email') or ''
        st.caption('Requestor email is taken from the selected monday.com account.')
        submit=st.form_submit_button('Submit booking',type='primary',disabled=(bool(unresolved) or peak>=3 or start<datetime.now(TZ)+timedelta(hours=24)))
    if submit:
        if not all(x.strip() for x in [vehicle,transporter,po,cargo,name,requester]):
            st.error('Complete all required fields.')
        elif start<datetime.now(TZ)+timedelta(hours=24):
            st.error('Book at least 24 hours in advance.')
        else:
            try:
                # Final fresh read before write. Not atomic across simultaneous users.
                _,fresh_cols,fresh_items=load_board(bid)
                if unresolved_on_day(fresh_items,fresh_cols,day):
                    st.error('Some active bookings on this date have unreadable time data. Submission blocked.')
                elif occupied(records(fresh_items,fresh_cols),start)>=3:
                    st.error('Slot has filled. Choose another time.')
                else:
                    fields={'status':'Submitted','department':dept,'mode':mode,'vehicle':vehicle.strip(),
                            'transporter':transporter.strip(),'date':day,'slot':f'{t:%H:%M} - {end:%H:%M}',
                            'scheduled':start,'cargo':cargo.strip(),'po':po.strip(),'email':email.strip()}
                    if fresh_cols.get('requestor'):
                        if fresh_cols['requestor']['type']=='people':
                            fields['requestor']=requestor_id
                        elif fresh_cols['requestor']['type'] in ('text','long_text'):
                            fields['requestor']=requester.strip()
                    result=create(bid,name.strip(),values(fresh_cols,fields))
                    cached_board.clear()
                    st.success(f'Booking submitted: {result["id"]}')
                    if result.get('url'):st.link_button('Open booking in monday.com',result['url'])
            except RuntimeError as exc:st.error(str(exc))

elif page=='Slot calendar':
    view=st.radio('View',['Day','Week','Month'],horizontal=True)
    chosen=st.date_input('Reference date',now.date(),key='calendar_date')
    detail_allowed=role in ('Scheduler','Admin')

    def active_at(tick):
        return [r for r in data if is_active(r['status']) and r['start']
                and r['start'] <= tick < r['start']+timedelta(hours=1)]

    def peak_for_hour(day,h):
        # Still inspect quarter-hour boundaries internally to account for
        # historical monday.com bookings that started at 09:15, 09:30, etc.
        return max(len(active_at(datetime.combine(day,time(h,m),TZ)))
                   for m in (0,15,30,45))

    def daily_peak(day):
        return max(peak_for_hour(day,h) for h in range(9,21))

    if view=='Day':
        grid=[]
        for h in range(9,21):
            peak=peak_for_hour(chosen,h)
            entry={'Hour':f'{h:02d}:00 - {h+1:02d}:00',
                   'Peak occupied':peak,'Minimum available':max(0,3-peak)}
            if detail_allowed:
                # Details only for scheduler/admin; counts for bookers.
                matches=[r for r in data if is_active(r['status']) and r['start']
                         and r['start'] < datetime.combine(chosen,time(h,0),TZ)+timedelta(hours=1)
                         and r['start']+timedelta(hours=1)>datetime.combine(chosen,time(h,0),TZ)]
                entry['Vehicles']=', '.join(r['vehicle'] or r['name'] for r in matches)
            grid.append(entry)
        st.dataframe(pd.DataFrame(grid),hide_index=True,use_container_width=True)
        if detail_allowed:
            show_table(sorted([r for r in data if r['start'] and r['start'].date()==chosen],key=lambda r:r['start']))
    elif view=='Week':
        monday=chosen-timedelta(days=chosen.weekday())
        days=[monday+timedelta(days=i) for i in range(7)]
        grid=[]
        for h in range(9,21):
            entry={'Hour':f'{h:02d}:00 - {h+1:02d}:00'}
            for d in days:
                entry[d.strftime('%a %d %b')]=f'{peak_for_hour(d,h)}/3'
            grid.append(entry)
        st.dataframe(pd.DataFrame(grid),hide_index=True,use_container_width=True)
        if detail_allowed:
            st.dataframe(pd.DataFrame([{'Date':d.strftime('%a %d %b'),
                'Active bookings':sum(is_active(r['status']) and r['start'] is not None and r['start'].date()==d for r in data),
                'Peak occupied':daily_peak(d)} for d in days]),hide_index=True,use_container_width=True)
    else:
        import calendar as cal
        first=chosen.replace(day=1)
        st.subheader(first.strftime('%B %Y'))
        for week in cal.Calendar(firstweekday=0).monthdatescalendar(first.year,first.month):
            columns=st.columns(7)
            for idx,d in enumerate(week):
                if d.month!=first.month:
                    columns[idx].caption(d.strftime('%d %b'))
                    continue
                count=sum(is_active(r['status']) and r['start'] is not None and r['start'].date()==d for r in data)
                columns[idx].metric(d.strftime('%a %d'),f'{count} bookings',f'Peak {daily_peak(d)}/3',delta_color='off')
        st.caption('Hourly peak occupancy summary. Historical quarter-hour bookings are included.')

elif page=='My bookings':
    st.caption('Select an active monday.com Requestor. Shared role codes do not verify personal identity.')
    if not cols.get('requestor'):st.error('Requestor column is missing from the board.')
    else:
        try:
            # Match Book transport: role-scoped team membership for bookers,
            # unrestricted active-user directory for Scheduler and Admin.
            users=requestor_users_for(role, role if role in ('Production','Purchasing') else 'Production', load_monday_users())
            lookup={str(u['id']):u for u in users}
            if not lookup:st.info('No eligible requestors in your monday.com team(s).')
            else:
                uid=st.selectbox('Requestor',list(lookup),format_func=lambda x:f"{lookup[x]['name']} ({lookup[x].get('email') or 'no email'})")
                if cols['requestor']['type']=='people':
                    show_table([r for r in data if uid in r['requestor_ids']])
                else:
                    name=lookup[uid]['name'].strip().casefold()
                    show_table([r for r in data if r['requestor'].strip().casefold()==name])
        except RuntimeError as exc:st.error(f'Unable to retrieve permitted monday.com requestors: {exc}')

elif page=='Pending approvals':
    pending=sorted([r for r in data if r['status']=='Submitted'],key=lambda r:r['start'] or now)
    show_table(pending,include_requestor=True)
    if pending:
        item_id=st.selectbox('Select booking',[r['id'] for r in pending],format_func=lambda i:next(f'{r["name"]} · {r["vehicle"]}' for r in pending if r['id']==i))
        selected=next(r for r in pending if r['id']==item_id)
        bay_col=cols.get('bay')
        bay_options=location_options(bay_col)
        if bay_options:
            # Preserve the existing location when it is still a valid option.
            # Explicitly allow an unassigned location for rejection.
            options=['']+bay_options
            current=selected['bay'].strip()
            if current and current not in bay_options:
                st.warning('Previously assigned location is not among the current monday.com options. Choose a valid location.')
            bay=st.selectbox('Assigned location',options,
                index=options.index(current) if current in options else 0,
                format_func=lambda x:x if x else 'Select a location',
                key=f'assigned_location_{item_id}')
        else:
            bay=''
            st.error('Assigned Bay / Area must be a monday.com Dropdown or Status column with configured options. Approval is disabled.')
        remark=st.text_area('Decision remark (mandatory for rejection)')
        a,b=st.columns(2)
        action='approve' if a.button('Confirm booking',type='primary') else 'reject' if b.button('Reject booking') else None
        if action:
            if action=='approve' and not bay_options:
                st.error('Cannot approve without configured monday.com location options.')
            elif action=='approve' and not bay:
                st.error('Select an assigned location before approving.')
            elif action=='reject' and not remark.strip():st.error('Enter a rejection remark.')
            else:
                try:
                    _,fresh_cols,raw=load_board(bid);fresh=records(raw,fresh_cols)
                    target=next((r for r in fresh if r['id']==item_id),None)
                    if not target or target['status']!='Submitted':st.error('Booking changed; refresh.')
                    elif action=='approve' and (not target['start'] or occupied(fresh,target['start'],item_id)>=3):
                        st.error('Booking time invalid or capacity exceeded.')
                    else:
                        # Validate again against fresh monday.com column settings.
                        fresh_options=location_options(fresh_cols.get('bay'))
                        if action=='approve' and bay not in fresh_options:
                            st.error('The location options changed in monday.com. Refresh and select a valid location.')
                            st.stop()
                        changes={'status':'Confirmed' if action=='approve' else 'Rejected'}
                        if action=='approve':
                            changes['bay']=bay
                        # Rejecting a booking must not clear or overwrite its location.
                        update(bid,item_id,values(fresh_cols,changes))
                        cached_board.clear()
                        if action=='reject':
                            try:post_rejection(item_id,remark.strip())
                            except RuntimeError as exc:
                                st.error(f'Status changed to Rejected but monday.com update failed: {exc}. Add the reason manually.')
                                st.stop()
                        st.success('Decision saved.');st.rerun()
                except RuntimeError as exc:st.error(str(exc))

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

