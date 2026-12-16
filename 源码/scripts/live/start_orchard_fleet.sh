#!/usr/bin/env bash
# 果园 v2 多机 PX4 SITL：只启动、只读预检，绝不 Arm/起飞。
# 用法：FLEET_COUNT=8 ENABLE_MISSION=false HEADLESS=1 bash start_orchard_fleet.sh
# 兼容 VEHICLE_COUNT；DETACH=1 时 ready 后保留独立进程组并退出，交由 stop_orchard_fleet.sh 停止。
set -euo pipefail
unset PYTHONPATH

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
TRIAL_DIR="$SOURCE_ROOT/scene/showcase/sculta_orchard_trial"
LAYOUT_VERSION="${ORCHARD_FLEET_LAYOUT:-v3}"
case "$LAYOUT_VERSION" in
  v2|v3) LAYOUT="$TRIAL_DIR/live_web/drone_layout_${LAYOUT_VERSION}.json" ;;
  "$TRIAL_DIR/live_web/drone_layout_v2.json"|"$TRIAL_DIR/live_web/drone_layout_v3.json")
    LAYOUT="$LAYOUT_VERSION"; LAYOUT_VERSION="v2" ;;
  *) echo "ORCHARD_FLEET_LAYOUT 只允许 v2 或 v3" >&2; exit 2;;
esac
case "$(realpath -m "$LAYOUT")" in
  "$TRIAL_DIR/live_web/drone_layout_v2.json"|"$TRIAL_DIR/live_web/drone_layout_v3.json") ;;
  *) echo "只允许 drone_layout_v2.json 或 v3.json：$LAYOUT" >&2; exit 2;;
esac
IMPORT_DIR="$TRIAL_DIR/gazebo_import"
PX4_ROOT="${PX4_ROOT:-/home/mango/PX4-Autopilot}"
PX4_BIN="${PX4_BIN:-$PX4_ROOT/build/px4_sitl_default/bin/px4}"
PX4_ETC="${PX4_ETC:-$PX4_ROOT/build/px4_sitl_default/etc}"
ROS_WS="${ROS_WS:-/home/mango/mango_ros_ws}"
AGENT_BIN="${AGENT_BIN:-/home/mango/Micro-XRCE-DDS-Agent/build/MicroXRCEAgent}"
TOKEN_FILE="$SOURCE_ROOT/platform/runtime/control_token"
RESULT_ROOT="$SOURCE_ROOT/results/orchard_live/fleet_runs"

if [ "${1:-}" = "--help" ] || [ "${1:-}" = "-h" ]; then
  sed -n '2,12p' "${BASH_SOURCE[0]}"
  exit 0
fi
COUNT="${1:-${FLEET_COUNT:-${VEHICLE_COUNT:-1}}}"
if ! [[ "$COUNT" =~ ^[1-8]$ ]]; then
  echo "FLEET_COUNT 必须为 1..8（也可用 VEHICLE_COUNT）" >&2
  exit 2
fi
if [ "${ENABLE_MISSION:-false}" != "false" ]; then
  echo "B1 安全限制：ENABLE_MISSION 只能为 false；本入口不接受任务/Arm/起飞" >&2
  exit 2
fi
if [ "${AUTO_START:-false}" != "false" ]; then
  echo "B1 安全限制：AUTO_START 只能为 false" >&2
  exit 2
fi
export ENABLE_MISSION=false
export AUTO_START=false

RUN_ID="${RUN_ID:-b1_n${COUNT}_$(date +%Y%m%d_%H%M%S)_$$}"
RUN_DIR="${RUN_DIR:-$RESULT_ROOT/$RUN_ID}"
case "$(realpath -m "$RUN_DIR")" in
  "$SOURCE_ROOT/results/orchard_live/"*) ;;
  *) echo "RUN_DIR 必须位于 results/orchard_live 下：$RUN_DIR" >&2; exit 2;;
esac
if [ -e "$RUN_DIR/manifest.json" ]; then
  echo "拒绝复用已有 run：$RUN_DIR" >&2
  exit 2
fi
mkdir -p "$RUN_DIR"/{logs,rootfs,control,runtime,world}
export MANGO_ORCHARD_RUN_DIR="$RUN_DIR"
export MANGO_ORCHARD_FLEET=1
SESSION_FILE="$SOURCE_ROOT/platform/runtime/orchard_fleet_session.json"
LATEST_FILE="$SOURCE_ROOT/results/orchard_live/latest_fleet_run_id"
AGENT_PORT="${AGENT_PORT:-8888}"
CONTROL_PORT_BASE="${CONTROL_PORT_BASE:-8790}"
GZ_WORLD="mango_orchard_live"
export GZ_PARTITION="mango_orchard_b1_$(printf '%s' "$RUN_ID" | tr -c 'A-Za-z0-9_' '_')"
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-$((20 + $$ % 70))}"
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export GZ_SIM_RESOURCE_PATH="$RUN_DIR/scene_assets:$IMPORT_DIR:$IMPORT_DIR/orchard_static:$IMPORT_DIR/orchard_live:$PX4_ROOT/Tools/simulation/gz/models:${GZ_SIM_RESOURCE_PATH:-}"
export PX4_GZ_MODELS="$PX4_ROOT/Tools/simulation/gz/models"
export PX4_GZ_WORLDS="$PX4_ROOT/Tools/simulation/gz/worlds"
export PX4_GZ_STANDALONE=1
export PX4_GZ_WORLD="$GZ_WORLD"
export PX4_SIM_MODEL=gz_x500
export PX4_SYS_AUTOSTART=4001
# 必须显式指定 gz：仅 PX4_SIM_MODEL 不会让 rcS 进入 px4-rc.simulator 的
# Gazebo 分支；缺失时日志停在 dataman，Gazebo 中不会生成任何 x500_i。
export PX4_SIMULATOR=gz
export PX4_UXRCE_DDS_PORT="$AGENT_PORT"
export DISPLAY="${DISPLAY:-:0}"
unset PX4_GZ_MODEL_NAME

json_dump() { python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin),ensure_ascii=False,indent=2))'; }

write_preflight_blocked() {
  local reason="$1"
  python3 - "$RUN_DIR/preflight.json" "$reason" <<'PY'
import json,sys,time
p, reason = sys.argv[1:]
json.dump({"status":"BLOCKED","reason":reason,"checked_at":time.time(),
           "kill_other_processes":False}, open(p,"w",encoding="utf-8"),
          ensure_ascii=False, indent=2)
PY
  echo "FLEET_BLOCKED $reason；未清理任何他人进程" >&2
  exit 2
}

for path in "$PX4_BIN" "$PX4_ETC/init.d-posix/rcS" "$AGENT_BIN" "$LAYOUT" \
            "$IMPORT_DIR/orchard_live.sdf" "$IMPORT_DIR/orchard_live/model.sdf" \
            "$IMPORT_DIR/x500_base/model.sdf" "$IMPORT_DIR/prepare_m300_visual.sh" \
            "$ROS_WS/install/setup.bash" "$TOKEN_FILE"; do
  [ -e "$path" ] || write_preflight_blocked "missing_path:$path"
done
command -v gz >/dev/null 2>&1 || write_preflight_blocked "gz_not_found"
command -v ss >/dev/null 2>&1 || write_preflight_blocked "ss_not_found"
bash "$IMPORT_DIR/prepare_m300_visual.sh" || write_preflight_blocked "m300_asset_prepare_failed"

# 只记录外部进程，绝不按名字 pkill。相同 run 的残留只可能来自异常退出的本脚本。
if [ -f "$SESSION_FILE" ]; then
  old_session="$(python3 - "$SESSION_FILE" <<'PY' 2>/dev/null || true
import json,os,sys
try:
 d=json.load(open(sys.argv[1],encoding='utf-8'))
 pid=int(d.get('pid',0))
 alive=os.path.exists(f'/proc/{pid}') if pid else False
 print(d.get('run_id',''),pid,int(alive))
except Exception:
 print('',0,1)
PY
)"
  read -r old_run old_pid old_alive <<< "$old_session"
  if [ "${old_alive:-1}" = "0" ]; then
    echo "removing stale fleet session marker (pid ${old_pid:-unknown} absent): $old_run"
    rm -f "$SESSION_FILE"
  else
    [ "$old_run" = "$RUN_ID" ] || write_preflight_blocked "active_fleet_session:$old_run:pid=$old_pid"
  fi
fi
# ps args 通常不显示环境变量；通过 /proc 环境标记识别本入口的其他活动 run。
for proc in /proc/[0-9]*; do
  pid="${proc##*/}"
  [ "$pid" = "$$" ] && continue
  [ -r "$proc/environ" ] || continue
  if tr '\0' '\n' < "$proc/environ" 2>/dev/null | grep -Fxq 'MANGO_ORCHARD_FLEET=1'; then
    write_preflight_blocked "another_fleet_process_active:$pid"
  fi
done

python3 - "$RUN_DIR/preflight_processes.json" <<'PY'
import json, subprocess, sys
p = sys.argv[1]
out = subprocess.run(["ps","-eo","pid,ppid,pgid,stat,args"], capture_output=True,
                     text=True, check=False).stdout
keywords = ("px4", "gz sim", "MicroXRCEAgent", "flight_control_node", "parameter_bridge")
rows = [line for line in out.splitlines() if any(k in line for k in keywords)
        and "preflight_processes" not in line]
json.dump({"foreign_process_snapshot": rows, "note": "recorded only; never killed by preflight"},
          open(p,"w",encoding="utf-8"), ensure_ascii=False, indent=2)
PY

# 端口检查覆盖 Agent、控制 HTTP 与 PX4 v1.15 的本机 MAVLink 端口。
port_in_use() {
  local proto="$1" port="$2"
  if [ "$proto" = tcp ]; then
    ss -ltnH 2>/dev/null | awk '{print $4}' | grep -Eq "[:.]$port$"
  else
    ss -lunH 2>/dev/null | awk '{print $4}' | grep -Eq "[:.]$port$"
  fi
}
blockers=()
if port_in_use udp "$AGENT_PORT" || port_in_use tcp "$AGENT_PORT"; then
  blockers+=("agent_udp_tcp_$AGENT_PORT")
fi
for ((i=0; i<COUNT; i++)); do
  cp=$((CONTROL_PORT_BASE+i))
  port_in_use tcp "$cp" && blockers+=("control_tcp_$cp")
  for port in $((14580+i)) $((18570+i)) $((14280+i)) $((13030+i)); do
    port_in_use udp "$port" && blockers+=("px4_udp_$port")
  done
  if [ -e "/tmp/px4-sock-$i" ] && pgrep -f "px4 .*-i $i( |$)" >/dev/null 2>&1; then
    blockers+=("px4_instance_${i}_lock_active")
  fi
done
avail_mb="$(awk '/MemAvailable:/ {print int($2/1024)}' /proc/meminfo)"
disk_mb="$(df -Pm "$RUN_DIR" | awk 'NR==2 {print $4}')"
if [ "${SKIP_RESOURCE_CHECK:-0}" != "1" ]; then
  [ "${avail_mb:-0}" -ge "${MIN_AVAILABLE_MB:-2048}" ] || blockers+=("low_memory_available_mb=$avail_mb")
  [ "${disk_mb:-0}" -ge "${MIN_FREE_DISK_MB:-2048}" ] || blockers+=("low_disk_mb=$disk_mb")
fi
if [ "${#blockers[@]}" -gt 0 ]; then
  python3 - "$RUN_DIR/preflight.json" "${blockers[@]}" <<'PY'
import json,sys,time
p=sys.argv[1]; blockers=sys.argv[2:]
json.dump({"status":"BLOCKED","blockers":blockers,"checked_at":time.time(),
           "kill_other_processes":False},open(p,"w",encoding="utf-8"),ensure_ascii=False,indent=2)
PY
  echo "FLEET_BLOCKED ${blockers[*]}；未清理任何他人进程" >&2
  exit 2
fi
python3 - "$RUN_DIR/preflight.json" "$COUNT" "$avail_mb" "$disk_mb" <<'PY'
import json,sys,time
p=sys.argv[1]
json.dump({"status":"PASS","checked_at":time.time(),"fleet_count":int(sys.argv[2]),
           "available_memory_mb":int(sys.argv[3] or 0),"free_disk_mb":int(sys.argv[4] or 0),
           "kill_other_processes":False},open(p,"w",encoding="utf-8"),ensure_ascii=False,indent=2)
PY
# 端口规划独立落盘，便于逐机核对，即使检查器的 ss/gz 查询超时也不丢预期值。
python3 - "$RUN_DIR" "$COUNT" "$AGENT_PORT" "$CONTROL_PORT_BASE" <<'PY'
import json,sys
from pathlib import Path
run=Path(sys.argv[1]); count=int(sys.argv[2]); agent=int(sys.argv[3]); base=int(sys.argv[4])
rows=[]
for i in range(count):
 rows.extend([
  {"instance":i,"protocol":"udp","port":14580+i,"label":"mavlink_offboard_local","source":"PX4 rc.mavlink"},
  {"instance":i,"protocol":"udp","port":18570+i,"label":"mavlink_gcs_local","source":"PX4 rc.mavlink"},
  {"instance":i,"protocol":"udp","port":14280+i,"label":"mavlink_payload_local","source":"PX4 rc.mavlink"},
  {"instance":i,"protocol":"udp","port":13030+i,"label":"mavlink_gimbal_local","source":"PX4 rc.mavlink"},
  {"instance":i,"protocol":"tcp","port":base+i,"label":"readonly_control_http","source":"fleet launcher"},
  {"instance":i,"protocol":"udp","port":agent,"label":"shared_uxrce_agent","source":"single agent"},
 ])
(run/'ports.planned.json').write_text(json.dumps({"ports":rows},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
PY

# 逐机布局直接来自 layout_v2：px4_instance 与 drones 顺序必须一致。
python3 - "$LAYOUT" "$COUNT" "$RUN_DIR/instances.planned.json" "$RUN_DIR/instances.tsv" <<'PY'
import json, math, sys
from pathlib import Path
layout_path, count, json_path, tsv_path = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
layout=json.loads(Path(layout_path).read_text(encoding="utf-8"))
assert layout.get("schema") in {"mango-drone-layout-v2", "mango-drone-layout-v3-docks"}, "不支持的机队布局"
drones=sorted(layout["drones"], key=lambda d:int(d["px4_instance"]))
assert len(drones)==8, "布局必须有 8 机"
rows=[]
for expected_i in range(count):
    d=drones[expected_i]
    i=int(d["px4_instance"])
    assert i==expected_i, (i,expected_i)
    pad=next(p for z in layout["zones"] for p in z["pads"] if p["id"]==d["pad_id"])
    x,y=float(d["x"]),float(d["y"])
    z=float(d.get("z", float(pad["pad_top_z"])+0.235))
    yaw=float(pad["yaw"])
    assert math.isclose(x,float(pad["x"]),abs_tol=1e-6)
    assert math.isclose(y,float(pad["y"]),abs_tol=1e-6)
    assert math.isclose(yaw,float(d.get("yaw_gazebo",0.0)),abs_tol=1e-5)
    pose=f"{x:.9f},{y:.9f},{z:.9f},0,0,{yaw:.9f}"
    rows.append({"instance":i,"drone_id":d["id"],"pad_id":d["pad_id"],"zone_id":d["zone_id"],
                 "namespace":f"px4_{i}","system_id":i+1,"uxrce_dds_key_expected":i+1,
                 "x":x,"y":y,"spawn_z":z,"pad_top_z":float(pad["pad_top_z"]),
                 "world_support_top_z":pad.get("world_support_top_z"),
                 "yaw_gazebo":yaw,"pose":pose,"control_port":8790+i})
Path(json_path).write_text(json.dumps({"schema":"mango-orchard-fleet-instances-v1","instances":rows},
                                      ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
with open(tsv_path,"w",encoding="utf-8",newline="\n") as f:
    for r in rows:
        f.write("\t".join(str(r[k]) for k in ("instance","drone_id","pad_id","zone_id","namespace",
                                              "system_id","control_port","pose"))+"\n")
PY

# 复制本次 world，并移除唯一的旧 x500_live include；其余场景文件不改。
# 默认 V3；复现 B1/V2 证据时显式设置 ORCHARD_FLEET_LAYOUT=v2。
# model.sdf 用本次快照，meshes/materials 仍引用只读资产目录并记录哈希。
python3 - "$IMPORT_DIR/orchard_live.sdf" "$RUN_DIR/world/orchard_fleet.sdf" "$RUN_DIR" <<'PY'
import hashlib, json, re, shutil, sys, xml.etree.ElementTree as ET
from pathlib import Path
src,dst,run_dir=map(Path,sys.argv[1:])
text=src.read_text(encoding="utf-8")
root=ET.fromstring(text)
removed=[]
for include in list(root.iter("include")):
    name=include.findtext("name")
    uri=include.findtext("uri") or ""
    if name=="x500_live" or uri.rstrip("/").endswith("x500_vision"):
        removed.append({"name":name,"uri":uri})
        for parent in root.iter():
            if include in list(parent):
                parent.remove(include)
                break
for model in root.iter("model"):
    name=model.attrib.get("name","")
    if name.startswith(("uav_display_","uav_v2_")):
        raise SystemExit(f"WORLD_STATIC_DRONE_CONFLICT:{name}; 先由场景负责人移除重复展示机")
ET.ElementTree(root).write(dst,encoding="utf-8",xml_declaration=True)
live_src=src.parent/"orchard_live"
asset_dst=run_dir/"scene_assets"/"orchard_live"
asset_dst.mkdir(parents=True,exist_ok=True)
shutil.copy2(live_src/"model.sdf",asset_dst/"model.sdf")
shutil.copy2(live_src/"model.config",asset_dst/"model.config")
for name in ("meshes","materials"):
    link=asset_dst/name
    if not link.exists():
        link.symlink_to(live_src/name,target_is_directory=True)
static_link=run_dir/"scene_assets"/"orchard_static"
if not static_link.exists():
    static_link.symlink_to(src.parent/"orchard_static",target_is_directory=True)
hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (src,live_src/"model.sdf",live_src/"model.config",Path(__file__) if False else dst) if p.is_file()}
json.dump({"source_world":str(src),"world_sha256":hashes[src.name],
           "snapshot_world":str(dst),"snapshot_world_sha256":hashlib.sha256(dst.read_bytes()).hexdigest(),
           "live_model_sdf_sha256":hashes["model.sdf"],"removed_includes":removed,
           "note":"仅复制 world/model.sdf 快照；未修改源场景，网格和材质链接到源资产"},
          open(run_dir/"world_snapshot.json","w",encoding="utf-8"),ensure_ascii=False,indent=2)
PY

LAYOUT_SHA="$(sha256sum "$LAYOUT" | awk '{print $1}')"
cat > "$RUN_DIR/manifest.json" <<JSON
{"schema":"mango-orchard-fleet-run-v1","run_id":"$RUN_ID","fleet_count":$COUNT,
 "enable_mission":false,"auto_start":false,"arm_requested":false,"takeoff_requested":false,
 "world":"$GZ_WORLD","world_file":"$RUN_DIR/world/orchard_fleet.sdf",
 "gz_partition":"$GZ_PARTITION","ros_domain_id":$ROS_DOMAIN_ID,"agent_port":$AGENT_PORT,
 "control_port_base":$CONTROL_PORT_BASE,"layout":"$LAYOUT","layout_sha256":"$LAYOUT_SHA",
 "started_epoch":$(date +%s),"started_at":"$(date -Is)","run_dir":"$RUN_DIR",
 "px4_bin":"$PX4_BIN","px4_etc":"$PX4_ETC","ros_ws":"$ROS_WS"}
JSON
cat > "$RUN_DIR/environment.txt" <<EOF
run_id=$RUN_ID
fleet_count=$COUNT
ENABLE_MISSION=false
auto_start=false
arm=NEVER
world=$GZ_WORLD
GZ_PARTITION=$GZ_PARTITION
ROS_DOMAIN_ID=$ROS_DOMAIN_ID
layout=$LAYOUT
layout_version=$LAYOUT_VERSION
layout_sha256=$LAYOUT_SHA
EOF
cat > "$SESSION_FILE" <<JSON
{"schema":"mango-orchard-fleet-session-v1","run_id":"$RUN_ID","pid":$$,"run_dir":"$RUN_DIR","fleet_count":$COUNT,"started_at":"$(date -Is)","enable_mission":false}
JSON
printf '%s\n' "$RUN_ID" > "$LATEST_FILE"

PIDS_FILE="$RUN_DIR/pids.tsv"
: > "$PIDS_FILE"
start_group() {
  local name="$1" cwd="$2"; shift 2
  (
    cd "$cwd"
    setsid "$@" > "$RUN_DIR/logs/$name.log" 2>&1 < /dev/null &
    local pid=$!
    printf '%s\t%s\n' "$name" "$pid" >> "$PIDS_FILE"
    echo "started $name pid=$pid"
  )
}

cleanup() {
  local rc=$?
  trap - EXIT INT TERM
  if [ "$rc" -ne 0 ]; then
    python3 - "$RUN_DIR" "$rc" <<'PY'
import json,sys,time
from pathlib import Path
run=Path(sys.argv[1])
try:
 p=run/"startup_status.json"
 old=json.loads(p.read_text()) if p.exists() else {}
 old.update({"status":"FAILED","exit_code":int(sys.argv[2]),"failed_at":time.time()})
 p.write_text(json.dumps(old,ensure_ascii=False,indent=2),encoding="utf-8")
except Exception: pass
PY
    # 失败时保留日志/rootfs 和进程现场，由分级驱动或人工显式停止。
    echo "FLEET_START_FAILED run_dir=$RUN_DIR；现场保留，停止：bash stop_orchard_fleet.sh --run-dir $RUN_DIR" >&2
  elif [ "${DETACH:-0}" != "1" ]; then
    bash "$SCRIPT_DIR/stop_orchard_fleet.sh" --run-dir "$RUN_DIR" || true
  fi
  exit "$rc"
}
trap cleanup EXIT INT TERM

start_group gz "$RUN_DIR" gz sim --verbose=1 -r -s "$RUN_DIR/world/orchard_fleet.sdf"
echo "waiting for Gazebo clock/create service"
gz_ready=0
for _ in $(seq 1 90); do
  if timeout 3 gz topic -e -t "/world/$GZ_WORLD/clock" -n 1 >/dev/null 2>&1; then
    if timeout 8 gz service -l 2>/dev/null | grep -q "^/world/$GZ_WORLD/create$"; then
      gz_ready=1; break
    fi
  fi
  gz_pid="$(awk -F '\t' '$1=="gz" {print $2}' "$PIDS_FILE" | tail -n1)"
  if [ -n "${gz_pid:-}" ] && ! kill -0 "$gz_pid" 2>/dev/null; then
    echo "GZ_EXITED"; tail -n 80 "$RUN_DIR/logs/gz.log" || true; exit 3
  fi
  sleep 1
done
[ "$gz_ready" = 1 ] || { echo "GZ_READY_TIMEOUT"; tail -n 60 "$RUN_DIR/logs/gz.log" || true; exit 3; }
echo GZ_READY

start_group agent "$RUN_DIR" "$AGENT_BIN" udp4 -p "$AGENT_PORT"
sleep 2

while IFS=$'\t' read -r i _drone _pad _zone ns sysid cport pose; do
  work="$RUN_DIR/rootfs/px4_$i"
  mkdir -p "$work"
  ln -sfn "$PX4_ETC" "$work/etc"
  init_file="$RUN_DIR/runtime/initialize_ned_$i.json"
  cat > "$init_file" <<'JSON'
{"frame":"ned","notice":"B1_READONLY_AUTO_START_FALSE","waypoints":[{"name":"init_only","x":0,"y":0,"z":0,"hold_s":0}]}
JSON
  start_group "px4_$i" "$work" env \
    PX4_GZ_MODEL_POSE="$pose" PX4_UXRCE_DDS_NS="$ns" \
    "$PX4_BIN" -d -i "$i" "$PX4_ETC" -s etc/init.d-posix/rcS
  echo "INSTANCE=$i NS=/$ns SYSID=$sysid UXRCE_KEY=$sysid ROOTFS=$work POSE=$pose CONTROL=$cport"
  # V3 双机对照：1s 错峰曾同时卡在 dataman，5s 时两架均正常生成/预检。
  sleep "${PX4_STAGGER_S:-5}"
done < "$RUN_DIR/instances.tsv"

set +u
source /opt/ros/jazzy/setup.bash
source "$ROS_WS/install/setup.bash"
set -u

start_group clock_bridge "$RUN_DIR" ros2 run ros_gz_bridge parameter_bridge --ros-args \
  -p config_file:="$ROS_WS/install/mango_bridge/share/mango_bridge/config/ros_gz_bridge.yaml"

while IFS=$'\t' read -r i _drone _pad _zone ns sysid cport pose; do
  init_file="$RUN_DIR/runtime/initialize_ned_$i.json"
  session="$RUN_DIR/runtime/live_session_$i.json"
  start_group "control_$i" "$RUN_DIR" env ROS_NAMESPACE="/$ns" PYTHONPATH="$SCRIPT_DIR:${PYTHONPATH:-}" \
    python3 "$SCRIPT_DIR/run_orchard_fleet_control.py" --ros-args \
    -r "__ns:=/$ns" -r "__node:=flight_control_$i" \
    -p waypoints_file:="$init_file" -p auto_start:=false -p use_sim_time:=true \
    -p target_system:="$sysid" -p control_port:="$cport" \
    -p control_token_file:="$TOKEN_FILE" \
    -p control_run_dir:="$RUN_DIR/control/px4_$i" \
    -p control_session_file:="$session"
  sleep 0.5
done < "$RUN_DIR/instances.tsv"

# 控制端口就绪不等于 preflight 通过；这里只等 HTTP 可查询，最终由只读检查判定。
cat > "$RUN_DIR/runtime/wait_ready.py" <<'PY'
import json,sys,time,urllib.request
from pathlib import Path
run=Path(sys.argv[1]); count=int(sys.argv[2]); base=int(sys.argv[3]); token=Path(sys.argv[4]).read_text().strip()
deadline=time.monotonic()+180
last={}
while time.monotonic()<deadline:
    ok=0
    for i in range(count):
        try:
            req=urllib.request.Request(f"http://127.0.0.1:{base+i}/v1/status",
                                       headers={"X-Control-Token":token})
            with urllib.request.urlopen(req,timeout=1.5) as r:
                d=json.load(r)
            last[i]={k:d.get(k) for k in ("connected","odom_fresh","status_fresh","armed","preflight_pass","home_stable")}
            if d.get("connected") and d.get("odom_fresh") and d.get("status_fresh"):
                ok+=1
        except Exception as exc:
            last[i]={"waiting":type(exc).__name__}
    if ok==count:
        (run/"control_ready.json").write_text(json.dumps({"status":"READY","instances":last},ensure_ascii=False,indent=2),encoding="utf-8")
        print(f"CONTROL_TELEMETRY_READY {ok}/{count}",flush=True)
        raise SystemExit(0)
    time.sleep(1)
(run/"control_ready.json").write_text(json.dumps({"status":"TIMEOUT","instances":last},ensure_ascii=False,indent=2),encoding="utf-8")
print("CONTROL_TELEMETRY_TIMEOUT",json.dumps(last,ensure_ascii=False),file=sys.stderr)
raise SystemExit(4)
PY
# 等待器也使用独立进程组；轮询其明确结果，不把固定 sleep 当 ready。
rm -f "$RUN_DIR/control_ready.json"
start_group readiness "$RUN_DIR" python3 "$RUN_DIR/runtime/wait_ready.py" \
  "$RUN_DIR" "$COUNT" "$CONTROL_PORT_BASE" "$TOKEN_FILE"
readiness_pid="$(awk -F '\t' '$1=="readiness" {print $2}' "$PIDS_FILE" | tail -n1)"
readiness_state=""
for _ in $(seq 1 190); do
  if [ -f "$RUN_DIR/control_ready.json" ]; then
    readiness_state="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("status"))' "$RUN_DIR/control_ready.json" 2>/dev/null || true)"
    [ "$readiness_state" = READY ] && break
    [ "$readiness_state" = TIMEOUT ] && break
  fi
  kill -0 "$readiness_pid" 2>/dev/null || { sleep 0.3; [ -f "$RUN_DIR/control_ready.json" ] || readiness_state=EXITED; break; }
  sleep 1
done
[ "$readiness_state" = READY ] || { echo "CONTROL_TELEMETRY_WAIT_FAILED state=${readiness_state:-TIMEOUT}"; tail -n 30 "$RUN_DIR/logs/readiness.log" || true; exit 4; }

cat > "$RUN_DIR/ready.json" <<JSON
{"ready":true,"run_id":"$RUN_ID","fleet_count":$COUNT,"ready_at":"$(date -Is)","enable_mission":false,"auto_start":false,"armed":false}
JSON
python3 - "$RUN_DIR/manifest.json" <<'PY'
import json,sys,time
p=sys.argv[1]; d=json.load(open(p,encoding="utf-8")); d["ready_epoch"]=time.time()
open(p,"w",encoding="utf-8").write(json.dumps(d,ensure_ascii=False,indent=2)+"\n")
PY
echo "ORCHARD_FLEET_READY count=$COUNT run_id=$RUN_ID run_dir=$RUN_DIR"

if [ "${DETACH:-0}" = "1" ]; then
  trap - EXIT INT TERM
  exit 0
fi
while true; do
  if [ -f "$RUN_DIR/stop_requested" ]; then exit 0; fi
  while IFS=$'\t' read -r name pid; do
    # readiness 是一次性等待器，写完 control_ready.json 后正常退出，不是常驻服务。
    [ "$name" = "readiness" ] && continue
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "$name EXITED"; tail -n 50 "$RUN_DIR/logs/$name.log" || true; exit 6
    fi
  done < "$PIDS_FILE"
  sleep 2
done
