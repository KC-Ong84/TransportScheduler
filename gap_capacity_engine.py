from dataclasses import dataclass
from datetime import datetime, date, time, timedelta
from collections import defaultdict
import csv,re
ACTIVE={'submitted','confirmed','approved'}
@dataclass(frozen=True)
class Rule:
 lane:str;location:str;stakeholder:str;vehicle:str;capacity:int;durations:tuple;shared:bool=True
 @property
 def key(self):return (self.lane,self.location)
@dataclass(frozen=True)
class Booking:
 id:str;vehicle:str;start:datetime;end:datetime;status:str='Submitted';lane:str='';location:str='';department:str=''
def normalize_vehicle(s):
 s=' '.join(str(s).upper().split()).replace('20 FT','20FT').replace('40 FT','40FT')
 return {'TRUCK':'Truck','ISO TANK':'ISO Tank','ROAD TANKER':'Road Tanker','FLEXIBAG':'Flexibag','20FT CONTAINER':'20FT Container','40FT CONTAINER':'40FT Container'}.get(s,s)
def load_rules(path):
 with open(path,encoding='utf-8-sig',newline='') as f:
  return [Rule(x['Lane'],x['Assigned Location'],x['Stakeholder'],normalize_vehicle(x['Vehicle Type']),int(x['No. of Vehicle per Slot']),tuple(d for d,key in [(30,'30 min'),(60,'1 hour'),(180,'3 hour'),(1440,'24 hour')] if key in x['Duration'].lower()),x.get('Shared Capacity','Yes').lower()=='yes') for x in csv.DictReader(f)]
def options(rules,department):return sorted({r.vehicle for r in rules if r.stakeholder==department or department in ('Scheduler','Admin')})
def durations(rules,vehicle,department):return sorted({d for r in rules if r.vehicle==vehicle and (r.stakeholder==department or department in ('Scheduler','Admin')) for d in r.durations})
def slots(day,duration):
 if duration==1440:return [('Whole Day',datetime.combine(day,time.min),datetime.combine(day+timedelta(days=1),time.min))]
 starts=[(h,0) for h in ([9,12,15,18] if duration==180 else range(9,21))] if duration!=30 else [(h,m) for h in range(9,21) for m in (0,30)]
 return [(f'{a:%H:%M} - {b:%H:%M}',a,b) for h,m in starts for a,b in [(datetime.combine(day,time(h,m)),datetime.combine(day,time(h,m))+timedelta(minutes=duration))]]
def parse_slot(day,label):
 if not day or not label:return None
 if label.strip().casefold()=='whole day':return datetime.combine(day,time.min),datetime.combine(day+timedelta(days=1),time.min)
 m=re.fullmatch(r'\s*(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})\s*',label)
 if not m:return None
 try:
  h1,n1,h2,n2=map(int,m.groups());start=datetime.combine(day,time(h1,n1));end=datetime.combine(day,time(h2,n2))
  if end<=start:end+=timedelta(days=1)
  if int((end-start).total_seconds()/60) not in (30,60,180):return None
  return start,end
 except ValueError:return None
def overlap(a,b,c,d):return a<d and c<b
def pools(rules):
 grouped=defaultdict(list)
 for r in rules:grouped[r.key].append(r)
 result={}
 for key,rr in grouped.items():
  shared={r.capacity for r in rr if r.shared}
  if len(shared)>1:raise ValueError('Inconsistent shared location capacity: '+str(key))
  if shared:result[(key,'shared')]=next(iter(shared))
  for r in rr:
   if not r.shared:result[(key,r.vehicle)]=r.capacity
 return result
def choices(rules,vehicle,duration=None,department=None,restrict=False):
 physical=pools(rules)
 return {k:physical[k] for r in rules if r.vehicle==vehicle and (not restrict or r.stakeholder==department) for k in [((r.key,'shared') if r.shared else (r.key,r.vehicle))]}
def booking_pools(rules,b):
 if b.lane and b.location:
  return {((r.key,'shared') if r.shared else (r.key,r.vehicle)) for r in rules if r.key==(b.lane,b.location) and r.vehicle==b.vehicle}
 return set(choices(rules,b.vehicle,department=b.department,restrict=bool(b.department)))
def relevant_bookings(rules, bookings, candidate_pools, start, end):
 """Find the connected component of competing physical pools.
 Unrelated reservations must never veto a booking at another location.
 """
 overlapping=[b for b in bookings if b.status.casefold() in ACTIVE and overlap(b.start,b.end,start,end)]
 connected=set(candidate_pools)
 selected=[]
 remaining=list(overlapping)
 changed=True
 while changed:
  changed=False
  for b in remaining[:]:
   bp=booking_pools(rules,b)
   if bp & connected:
    selected.append(b)
    connected.update(bp)
    remaining.remove(b)
    changed=True
 return selected

def can_fit(rules,bookings,candidate,restrict=True):
 physical=pools(rules)
 if candidate.lane and candidate.location:
  permitted=booking_pools(rules,candidate)
 else:
  permitted=set(choices(rules,candidate.vehicle,department=candidate.department,
                        restrict=bool(candidate.department) or restrict))
 if not permitted:return False
 relevant=relevant_bookings(rules,bookings,permitted,candidate.start,candidate.end)
 boundaries=sorted({candidate.start,candidate.end} |
     {max(candidate.start,b.start) for b in relevant} |
     {min(candidate.end,b.end) for b in relevant})
 for t in boundaries[:-1]:
  active=[b for b in relevant if b.start<=t<b.end]+[candidate]
  possibilities=[permitted if b is candidate else booking_pools(rules,b) for b in active]
  if any(not p for p in possibilities):return False
  units=[(k,n) for k,cap in physical.items() if k in set().union(*possibilities) for n in range(cap)]
  match={}
  def assign(i,seen):
   for u in units:
    if u[0] not in possibilities[i] or u in seen:continue
    seen.add(u)
    if u not in match or assign(match[u],seen):match[u]=i;return True
   return False
  if not all(assign(i,set()) for i in range(len(active))):return False
 return True

def feasible(rules,bookings,vehicle,start,end,duration,department='',restrict_department=True):
 restrict=bool(department) or restrict_department
 eligible=choices(rules,vehicle,duration,department,restrict)
 cap=sum(eligible.values())
 candidate=Booking('__candidate__',vehicle,start,end,department=department)
 ok=can_fit(rules,bookings,candidate,restrict)
 competing=relevant_bookings(rules,bookings,set(eligible),start,end)
 count=len(competing)
 return ok,cap,count

def allowed_locations(rules,bookings,vehicle,start,end,duration,department):
 result=[]
 for r in rules:
  if r.vehicle!=vehicle or r.stakeholder!=department:continue
  b=Booking('__candidate__',vehicle,start,end,department=department,lane=r.lane,location=r.location)
  if can_fit(rules,bookings,b) and r.key not in result:result.append(r.key)
 return result


def period_from_start_duration(day, start_label, duration_label):
    if not day or not start_label or not duration_label:return None
    m=re.fullmatch(r'\s*(09|1[0-9]|20|21):00\s*',str(start_label))
    minutes={'1 Hour':60,'3 Hours':180,'24 Hours':1440}.get(str(duration_label).strip())
    if not m or minutes is None:return None
    start=datetime.combine(day,time(int(m.group(1)),0))
    return start,start+timedelta(minutes=minutes)


def start_options(day,duration):
    if duration not in (60,180,1440):raise ValueError('Unsupported duration')
    return [(f'{h:02d}:00',datetime.combine(day,time(h)),datetime.combine(day,time(h))+timedelta(minutes=duration)) for h in range(9,22)]
