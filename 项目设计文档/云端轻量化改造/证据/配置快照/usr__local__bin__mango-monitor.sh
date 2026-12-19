#!/bin/bash
# Lightweight health/resource sampler for Mango Orchard ECS (no secrets).
LOG=/var/log/mango-orchard/monitor.log
mkdir -p "$(dirname "$LOG")"
ts=$(date -Is)
read -r m_total m_used m_free m_shared m_buf m_avail < <(free -m | awk '/^Mem:/{print $2,$3,$4,$5,$6,$7}')
read -r s_total s_used s_free < <(free -m | awk '/^Swap:/{print $2,$3,$4}')
read -r d_total d_used d_avail d_pct < <(df -Pm / | awk 'NR==2{gsub("%","",$5); print $2,$3,$4,$5}')
read -r l1 l5 l15 _ < /proc/loadavg
svc() { local s; s=$(systemctl is-active "$1" 2>/dev/null); echo "${s:-inactive}"; }
health() { local c; c=$(curl -sS -m 5 -o /dev/null -w '%{http_code}' "$1" 2>/dev/null); echo "${c:-000}"; }
h8787=$(health http://127.0.0.1:8787/api/health)
h80=$(health http://127.0.0.1:80/api/health)
pid=$(systemctl show -p MainPID --value mango-orchard 2>/dev/null)
rss_mb=$(ps -o rss= -p "${pid:-0}" 2>/dev/null | awk '{printf "%.1f", $1/1024}')
[ -z "$rss_mb" ] && rss_mb=0
mango=$(svc mango-orchard); bridge=$(svc mango-mqtt-bridge); mqtt=$(svc mango-mqtt); mysql=$(svc mysql); nginx_main=$(svc nginx); nginx_mango=$(svc mango-nginx)
warn=""
[ "$mango" != "active" ] && warn="${warn}WARN:mango-orchard_down "
[ "$bridge" != "active" ] && warn="${warn}WARN:mango-bridge_down "
[ "$mqtt" != "active" ] && warn="${warn}WARN:mango-mqtt_down "
[ "$mysql" != "active" ] && warn="${warn}WARN:mysql_down "
[ "$h8787" != "200" ] && warn="${warn}WARN:health_8787_$h8787 "
[ "$nginx_mango" = "active" ] && [ "$h80" != "200" ] && warn="${warn}WARN:health_80_$h80 "
[ "${m_avail:-0}" -lt 200 ] && warn="${warn}WARN:mem_avail_low "
[ "${s_used:-0}" -gt 1024 ] && warn="${warn}WARN:swap_used_high "
[ "${d_pct:-0}" -ge 85 ] && warn="${warn}WARN:disk_use_high "
printf '%s %s mem_mb=%s/%s avail=%s swap_mb=%s/%s disk_mb=%s/%s(%s%%) load=%s,%s,%s mango=%s rss_mb=%s bridge=%s mqtt=%s mysql=%s nginx=%s mango_nginx=%s health8787=%s health80=%s\n' \
  "$ts" "${warn:-OK}" "$m_used" "$m_total" "$m_avail" "$s_used" "$s_total" "$d_used" "$d_total" "$d_pct" "$l1" "$l5" "$l15" \
  "$mango" "$rss_mb" "$bridge" "$mqtt" "$mysql" "$nginx_main" "$nginx_mango" "$h8787" "$h80" >> "$LOG"
