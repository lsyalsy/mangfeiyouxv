#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通过控制网关 status.jsonl 连续记录静止位姿（Windows 可运行）。"""
import json, sys, time
from pathlib import Path
run_id = sys.argv[1] if len(sys.argv)>1 else None
duration = float(sys.argv[2]) if len(sys.argv)>2 else 30
runtime = Path(r'd:\ExperimentTRAE\芒飞有序\源码\platform\runtime\live_flight_session.json')
if run_id is None:
    run_id = json.loads(runtime.read_text(encoding='utf-8'))['run_id']
out = Path(r'd:\ExperimentTRAE\芒飞有序\源码\results\orchard_live') / run_id / 'static_pose_samples.jsonl'
end=time.monotonic()+duration
last=None
with out.open('w',encoding='utf-8') as f:
    while time.monotonic()<end:
        try:
            d=json.loads(runtime.read_text(encoding='utf-8'))
        except Exception as exc:
            print('read error',exc); time.sleep(.2); continue
        row={'t':time.time(),'run_id':d.get('run_id'),'seq':d.get('odom_seq'),
             'position_ned':d.get('position_ned'),'velocity_ned':d.get('velocity_ned'),
             'home_ned':d.get('home_ned'),'armed':d.get('armed'),
             'preflight':d.get('preflight_pass'),'home_stable':d.get('home_stable'),
             'reason':d.get('home_stable_reason'),'yaw':d.get('yaw_ned_rad')}
        if row['seq']!=last:
            f.write(json.dumps(row,ensure_ascii=False)+'\n'); f.flush()
            p=row['position_ned']; v=row['velocity_ned']
            if p and v:
                print(f"seq={row['seq']} p=({p[0]:+.3f},{p[1]:+.3f},{p[2]:+.3f}) "
                      f"v=({v[0]:+.3f},{v[1]:+.3f},{v[2]:+.3f}) home={row['home_ned']} "
                      f"stable={row['home_stable']} {row['reason']}",flush=True)
            last=row['seq']
        time.sleep(.25)
print('SAMPLES_WRITTEN',out)
