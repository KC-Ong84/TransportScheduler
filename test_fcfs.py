from datetime import datetime,timedelta,date
from gap_capacity_engine import Rule,Booking,feasible,allowed_locations,choices,durations,slots
r=[Rule('Lane 3 (Small Warehouse)','Additive Decant Area','Production','ISO Tank',1,(180,1440)),
   Rule('Lane 1 (Warehouse)','Warehouse 1','Purchasing','Truck',1,(60,)),
   Rule('Lane 1 (Warehouse)','Warehouse 2','Purchasing','Truck',1,(60,))]
d=date(2026,12,19)
_,whole_start,whole_end=slots(d,1440)[0]
_,three_start,three_end=slots(d,180)[0]
assert sum(choices(r,'ISO Tank',180).values())==sum(choices(r,'ISO Tank',1440).values())==1
assert durations(r,'ISO Tank','Production')==[180,1440]
assert feasible(r,[],'ISO Tank',three_start,three_end,180,'Production')[:2]==(True,1)
whole=[Booking('one','ISO Tank',whole_start,whole_end,'Confirmed','Lane 3 (Small Warehouse)','Additive Decant Area','Production')]
assert not feasible(r,whole,'ISO Tank',three_start,three_end,180,'Production')[0]
assert allowed_locations(r,whole,'ISO Tank',three_start,three_end,180,'Production')==[]
three=[Booking('two','ISO Tank',three_start,three_end,'Submitted',department='Production')]
assert not feasible(r,three,'ISO Tank',whole_start,whole_end,1440,'Production')[0]
assert allowed_locations(r,three,'ISO Tank',whole_start,whole_end,1440,'Production')==[]
assert feasible(r,three,'ISO Tank',datetime(2026,12,19,12),datetime(2026,12,19,15),180,'Production')[0]
# 2 truck positions; one booking leaves the other, no double allocation.
t1=datetime(2026,12,19,9);t2=t1+timedelta(hours=1)
b=[Booking('truck','Truck',t1,t2,'Confirmed','Lane 1 (Warehouse)','Warehouse 1','Purchasing')]
assert allowed_locations(r,b,'Truck',t1,t2,60,'Purchasing')==[('Lane 1 (Warehouse)','Warehouse 2')]
assert len(allowed_locations(r,[],'Truck',t1,t2,60,'Production'))==0
# Different vehicle types sharing one location contend for the same capacity.
shared=[Rule('L','Bay','Production','ISO Tank',1,(180,1440)),Rule('L','Bay','Production','Road Tanker',1,(180,1440))]
assert not feasible(shared,[Booking('x','Road Tanker',whole_start,whole_end,'Submitted',department='Production')],
                    'ISO Tank',three_start,three_end,180,'Production')[0]
print('PASS: FCFS cross-duration, shared pool, adjacent slots, stakeholder locations')
