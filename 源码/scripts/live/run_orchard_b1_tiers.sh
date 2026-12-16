#!/usr/bin/env bash
# B1 1→2→4→8 分级实测。每级独立 run、独立证据；失败后后续规模 NOT_RUN。
# 不会 Arm/起飞；不会清理非本 run 进程。
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
EVIDENCE_DIR="$SOURCE_ROOT/results/orchard_live/evidence"
EVIDENCE="${B1_EVIDENCE:-$EVIDENCE_DIR/orchard_v2_b1_sitl.json}"
case "$EVIDENCE" in
  /*) ;;
  *) EVIDENCE="$SOURCE_ROOT/$EVIDENCE" ;;
esac
RUN_ROOT="$SOURCE_ROOT/results/orchard_live/fleet_runs"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
TIERS="${TIERS:-1 2 4 8}"
FINAL_COUNT=0
mkdir -p "$EVIDENCE_DIR" "$RUN_ROOT"

overall_started="$(date -Is)"
python3 - "$EVIDENCE" "$TIMESTAMP" "$overall_started" <<'PY'
import json,sys,time
from pathlib import Path
p,stamp,started=sys.argv[1:]
Path(p).parent.mkdir(parents=True,exist_ok=True)
tiers=[int(x) for x in __import__('os').environ.get('TIERS','1 2 4 8').split()]
d={"schema":"mango-orchard-v2-b1-evidence-v1","task":"B1",
   "generated_at":time.time(),"started_at":started,"command":"run_orchard_b1_tiers.sh",
   "safety":{"enable_mission":False,"auto_start":False,"arm":False,"takeoff":False,
             "readonly_check":True,"foreign_processes_killed":False},
   "target_count":8,"max_verified_count":0,"overall":"NOT_RUN",
   "evidence_path":"results/orchard_live/evidence/orchard_v2_b1_sitl.json",
   "tiers":{str(n):{"requested_count":n,"status":"NOT_RUN","result":"NOT_RUN",
                    "run_id":None,"run_dir":None,"instances":[]} for n in tiers},
   "limitations":[]}
open(p,'w',encoding='utf-8').write(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
PY

update_tier() {
  local count="$1" status="$2" run_id="$3" run_dir="$4" detail="$5"
  python3 - "$EVIDENCE" "$count" "$status" "$run_id" "$run_dir" "$detail" <<'PY'
import json,sys,time
p,n,status,run_id,run_dir,detail=sys.argv[1:]
d=json.load(open(p,encoding='utf-8'))
t=d['tiers'][n]
t.update({"status":status,"result":status,"run_id":run_id or None,
          "run_dir":run_dir or None,"detail":detail,"updated_at":time.time()})
if status in ('FAIL','BLOCKED'):
    d['overall']='FAIL' if status=='FAIL' else 'BLOCKED'
open(p,'w',encoding='utf-8').write(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
PY
}

for count in $TIERS; do
  run_id="b1_n${count}_${TIMESTAMP}"
  run_dir="$RUN_ROOT/$run_id"
  echo "===== B1 TIER $count run=$run_id ====="
  update_tier "$count" "RUNNING" "$run_id" "$run_dir" "start requested"
  RUN_ID="$run_id" RUN_DIR="$run_dir" FLEET_COUNT="$count" ENABLE_MISSION=false \
    AUTO_START=false DETACH=1 HEADLESS=1 bash "$SCRIPT_DIR/start_orchard_fleet.sh" \
    > "$run_dir.driver_start.log" 2>&1
  rc=$?
  # 启动器将自身输出写到 stdout；若目录已建，同时保留驱动副本。
  if [ ! -d "$run_dir" ]; then
    mkdir -p "$run_dir"
    mv "$run_dir.driver_start.log" "$run_dir/driver_start.log" 2>/dev/null || true
  else
    cat "$run_dir.driver_start.log" >> "$run_dir/driver_start.log"
    rm -f "$run_dir.driver_start.log"
  fi
  if [ "$rc" -ne 0 ]; then
    reason="start_exit_$rc"
    [ -f "$run_dir/preflight.json" ] && reason="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d.get("reason") or ",".join(d.get("blockers",[])))' "$run_dir/preflight.json" 2>/dev/null || echo "$reason")"
    update_tier "$count" "BLOCKED" "$run_id" "$run_dir" "$reason"
    echo "TIER_$count START_BLOCKED $reason"
    # 若已有部分进程，只停止本 run；保留日志。
    bash "$SCRIPT_DIR/stop_orchard_fleet.sh" --run-dir "$run_dir" >> "$run_dir/driver_stop.log" 2>&1 || true
    break
  fi

  # 给 EKF/preflight 留出稳定窗口；检查器自身采样 25s。
  sleep "${PRECHECK_SETTLE_S:-12}"
  set +e
  set +u
  source /opt/ros/jazzy/setup.bash
  source "${ROS_WS:-/home/mango/mango_ros_ws}/install/setup.bash"
  set -u
  set -e
  set +e
  GZ_PARTITION="$(python3 -c 'import json; print(json.load(open("'"$run_dir"'/manifest.json"))["gz_partition"])')" \
  ROS_DOMAIN_ID="$(python3 -c 'import json; print(json.load(open("'"$run_dir"'/manifest.json"))["ros_domain_id"])')" \
  PYTHONPATH="$SCRIPT_DIR:${PYTHONPATH:-}" \
    python3 "$SCRIPT_DIR/check_orchard_fleet.py" --run-dir "$run_dir" \
      --duration "${CHECK_DURATION_S:-25}" \
      --preflight-timeout "${PREFLIGHT_TIMEOUT_S:-120}" \
      --output "$run_dir/isolation_check.json" \
      > "$run_dir/checker_stdout.log" 2>&1
  check_rc=$?
  set -e
  if [ "$check_rc" -eq 0 ]; then
    status=PASS
    FINAL_COUNT="$count"
  else
    status=FAIL
  fi
  python3 - "$EVIDENCE" "$count" "$status" "$run_dir" "$check_rc" <<'PY'
import json,sys,time
p,n,status,run_dir,rc=sys.argv[1:]
d=json.load(open(p,encoding='utf-8')); t=d['tiers'][n]
t.update({"status":status,"result":status,"checker_exit_code":int(rc),
          "checked_at":time.time()})
try:
 c=json.load(open(run_dir+'/isolation_check.json',encoding='utf-8'))
 t["overall_check"]=c.get('overall')
 t["instances"]=list(c.get('instances',{}).values())
 t["duplicate_odom_position_groups"]=c.get('duplicate_odom_position_groups')
except Exception as e:
 t["check_read_error"]=repr(e)
if status=='PASS':
 d['max_verified_count']=max(int(d.get('max_verified_count',0)),int(n))
 if int(n)==8: d['overall']='PASS'
else:
 d['overall']='FAIL'
open(p,'w',encoding='utf-8').write(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
PY
  echo "TIER_$count CHECK_$status"
  bash "$SCRIPT_DIR/stop_orchard_fleet.sh" --run-dir "$run_dir" >> "$run_dir/driver_stop.log" 2>&1 || true
  python3 - "$EVIDENCE" "$count" "$run_dir" <<'PY'
import json,sys
p,n,run_dir=sys.argv[1:]
d=json.load(open(p,encoding='utf-8'))
try: d['tiers'][n]['stop_report']=json.load(open(run_dir+'/stop_report.json',encoding='utf-8'))
except Exception as e: d['tiers'][n]['stop_report_error']=repr(e)
open(p,'w',encoding='utf-8').write(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
PY
  [ "$status" = PASS ] || break
done

# 未执行规模显式 NOT_RUN；绝不复用前一级实例冒充更高规模。
python3 - "$EVIDENCE" "$FINAL_COUNT" <<'PY'
import json,sys,time
p,last=sys.argv[1:]; last=int(last)
d=json.load(open(p,encoding='utf-8'))
for n,t in d['tiers'].items():
 if t['status']=='NOT_RUN':
  t['reason']=f'前序已执行规模未全部通过；未启动 {n} 机，不得由低规模推断'
if d['overall']=='NOT_RUN': d['overall']='FAIL' if last else 'BLOCKED'
d['finished_at']=time.time()
d['limitations'].append('只验证 idle/disarmed PX4、命名空间、odom、pose、参数与进程隔离；不验证 Arm、起飞、航点、协同或避障。')
d['limitations'].append('控制节点为 B1 只读包装器：GET 状态可用，所有 POST 命令拒绝；未修改 flight_control_node.py/live_control.py。')
d['limitations'].append('外围机位若缺少碰撞平台或 pose 误差超限，对应规模 FAIL；这属于场景/物理前置问题，不由脚本伪造通过。')
open(p,'w',encoding='utf-8').write(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
PY
echo "B1_EVIDENCE $EVIDENCE"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print("B1_OVERALL",d["overall"],"max_verified",d["max_verified_count"]); [print(n,t["status"],t.get("detail","")) for n,t in d["tiers"].items()]' "$EVIDENCE"
[ "$(python3 -c 'import json; print(json.load(open("'"$EVIDENCE"'"))["overall"])')" = PASS ]
