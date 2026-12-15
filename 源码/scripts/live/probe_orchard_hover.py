#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""命令行专用低空探针：直接向现有飞控网关提交已保存的 hover3 请求。

不是网页接口，不扩大生产任务白名单。必须在全新、静止、preflight 通过的
网关运行上使用；每个 run 仍只允许一次 start。
"""
import json, sys, time
from pathlib import Path
SOURCE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SOURCE / 'platform'))
import live_control as lc

run_id = sys.argv[1] if len(sys.argv) > 1 else None
status = lc.read_session()
if not status:
    raise SystemExit('no session')
if run_id and status.get('run_id') != run_id:
    raise SystemExit(f"stale session {status.get('run_id')} != {run_id}")
if status.get('armed') is not False or not status.get('home_stable') or not status.get('preflight_pass'):
    raise SystemExit('preflight not ready')
path = SOURCE / 'results' / 'orchard_live' / status['run_id'] / 'hover3_request.json'
if path.exists():
    body = json.loads(path.read_text(encoding='utf-8'))
else:
    # 新 run 的独立探针不依赖旧 run 产物；仍由飞控逐点校验。
    body = {
        'frame': 'home_relative_ned', 'takeoff_altitude_m': 3.0,
        'geofence_radius_m': 20, 'max_altitude_m': 8,
        'waypoint_timeout_s': 45, 'default_hold_s': 3,
        'waypoints': [
            {'name': 'hover3_home', 'x': 0, 'y': 0, 'relative_z': 3.0, 'hold_s': 3.0},
            {'name': 'hover3_home_return', 'x': 0, 'y': 0, 'relative_z': 3.0, 'hold_s': 1.0},
        ],
    }
    path.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding='utf-8')
body.update({'action':'start','request_id':f"hover3-{status['run_id']}-01",'timestamp':time.time()})
print('SUBMIT', json.dumps(body, ensure_ascii=False), flush=True)
print(json.dumps(lc._run_wsl('POST','/v1/commands',body,timeout=8),ensure_ascii=False), flush=True)
deadline=time.monotonic()+150
last=None
while time.monotonic()<deadline:
    d=lc.read_session() or {}
    state=d.get('mission_state'); armed=d.get('armed')
    p=d.get('position_ned'); h=d.get('home_ned')
    up=None if not p or not h else -(p[2]-h[2])
    if state!=last or int(time.time()*2)%4==0:
        print(f"{time.strftime('%H:%M:%S')} state={state} armed={armed} landed={d.get('landed')} "
              f"nav={d.get('nav_state_name')} up={up} reason={d.get('failure_reason')}",flush=True)
        last=state
    if state=='COMPLETE' and armed is False and d.get('landed'):
        print('HOVER3_COMPLETE',json.dumps({'home':h,'position':p,'scene':d.get('scene_pose')},ensure_ascii=False)); break
    if state=='FAILED':
        print('HOVER3_FAILED',d.get('failure_reason')); break
    time.sleep(1)
else:
    print('HOVER3_TIMEOUT_SEND_RTL')
    try:
        print(lc._run_wsl('POST','/v1/commands',{'action':'rtl','request_id':f"hover3-{status['run_id']}-rtl",'timestamp':time.time()},timeout=8))
    except Exception as exc: print('RTL_ERROR',exc)
