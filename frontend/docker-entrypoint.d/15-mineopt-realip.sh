#!/bin/sh
set -eu
set -f

# Generate Nginx real_ip directives strictly from explicitly trusted outer reverse proxies.
# When OUTER_TRUSTED_PROXIES is unset/empty, write an empty file so direct peer $remote_addr
# is never spoofable via client-supplied X-Forwarded-For headers (DEP-9-02).
OUT_CONF="${REALIP_CONF_PATH:-/tmp/mineopt-realip.conf}"
: > "${OUT_CONF}"

is_valid_ipv4() {
  ip="$1"
  old_ifs="${IFS}"
  IFS='.'
  set -- ${ip}
  IFS="${old_ifs}"
  [ "$#" -eq 4 ] || return 1
  for octet in "$1" "$2" "$3" "$4"; do
    case "${octet}" in
      ''|*[!0-9]*) return 1 ;;
    esac
    [ "${octet}" -le 255 ] || return 1
  done
  return 0
}

is_valid_ipv6() {
  ip="$1"
  case "${ip}" in
    ''|*[!0-9a-fA-F:]*) return 1 ;;
    *:::*) return 1 ;;
  esac
  # Must contain at least one colon and at most one '::' compression marker
  case "${ip}" in
    *:*) ;;
    *) return 1 ;;
  esac
  rest="${ip#*::}"
  if [ "${rest}" != "${ip}" ]; then
    case "${rest}" in
      *::*) return 1 ;;
    esac
  fi
  # Validate hextet group lengths (<= 4 hex digits) and total count (<= 8)
  old_ifs="${IFS}"
  IFS=':'
  count=0
  for grp in ${ip}; do
    if [ -n "${grp}" ]; then
      [ "${#grp}" -le 4 ] || { IFS="${old_ifs}"; return 1; }
      count=$((count + 1))
    fi
  done
  IFS="${old_ifs}"
  [ "${count}" -le 8 ] || return 1
  if [ "${rest}" = "${ip}" ]; then
    [ "${count}" -eq 8 ] || return 1
  else
    [ "${count}" -lt 8 ] || return 1
  fi
  return 0
}

is_valid_cidr() {
  entry="$1"
  case "${entry}" in
    0.0.0.0/0|::/0)
      echo "[realip] ERROR: refusing wildcard trust entry: ${entry}" >&2
      return 1
      ;;
  esac
  case "${entry}" in
    */*/*) return 1 ;;
    */*)
      addr="${entry%/*}"
      prefix="${entry#*/}"
      case "${prefix}" in
        ''|*[!0-9]*) return 1 ;;
      esac
      ;;
    *)
      addr="${entry}"
      prefix=""
      ;;
  esac
  if is_valid_ipv4 "${addr}"; then
    if [ -n "${prefix}" ]; then
      [ "${prefix}" -ge 1 ] && [ "${prefix}" -le 32 ] || return 1
    fi
    return 0
  fi
  if is_valid_ipv6 "${addr}"; then
    if [ -n "${prefix}" ]; then
      [ "${prefix}" -ge 1 ] && [ "${prefix}" -le 128 ] || return 1
    fi
    return 0
  fi
  return 1
}

if [ -n "${OUTER_TRUSTED_PROXIES:-}" ]; then
  PROXIES="$(printf '%s' "${OUTER_TRUSTED_PROXIES}" | tr ',' ' ')"
  FOUND=0
  for cidr in ${PROXIES}; do
    if ! is_valid_cidr "${cidr}"; then
      echo "[realip] ERROR: invalid proxy IP/CIDR entry: ${cidr}" >&2
      exit 1
    fi
    printf 'set_real_ip_from %s;\n' "${cidr}" >> "${OUT_CONF}"
    FOUND=1
  done
  if [ "${FOUND}" -eq 1 ]; then
    printf 'real_ip_header X-Forwarded-For;\nreal_ip_recursive on;\n' >> "${OUT_CONF}"
  fi
fi
