#!/bin/bash
# 하원 퀘스트 Temi · 라즈베리파이 부팅 자동 시작 서비스 설치 (SPEC 21.4·22). 라즈베리파이에서 sudo 로 실행한다.
#
#   sudo bash install_services.sh                # 카메라·손·UPS 서비스 모두 설치하고 켠다
#   sudo bash install_services.sh camera hand    # 고른 것만 (camera | hand | ups)
#   sudo bash install_services.sh --uninstall    # 서비스를 멈추고 지운다 (temi.env·venv·그룹은 남김)
#
# 몇 번 다시 실행해도 된다: 없는 것만 설치하고, 유닛·temi.env 는 새로 덮고, 서비스는 다시 시작한다(새 코드 반영).
# temi.env 는 ~/temi-quest/server_url·device_token 파일에서 만든다(600 권한, team3 소유). 토큰은 화면에 찍지 않는다.
set -euo pipefail

PI_USER="team3"
BASE="/home/${PI_USER}/temi-quest"
UNIT_DIR="/etc/systemd/system"
HERE="$(cd "$(dirname "$0")" && pwd)"
ALL_SERVICES="camera hand ups"
NEEDED_GROUPS="video gpio i2c"
PIP_PACKAGES_HAND="websocket-client>=1.6,<2"
PIP_PACKAGES_UPS="smbus2>=0.4,<1"
APT_UPDATED=""

say() { printf '%s\n' "$*"; }
die() { printf '중단: %s\n' "$*" >&2; exit 1; }

usage() {
    sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
}

unit_of() { printf 'temi-%s.service' "$1"; }
script_of() {
    case "$1" in
        camera) printf 'camera_push.py' ;;
        hand) printf 'rps_hand.py' ;;
        ups) printf 'ups_status.py' ;;
    esac
}
wants() { case " $SERVICES " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }

# ---- 확인 (아무것도 바꾸기 전에) ----

check_platform() {
    [ "$(uname -s)" = "Linux" ] || die "라즈베리파이에서만 실행해요 (지금: $(uname -s))"
    local model=""
    [ -r /proc/device-tree/model ] && model="$(tr -d '\0' < /proc/device-tree/model)"
    case "$model" in
        *"Raspberry Pi"*) ;;
        *) die "라즈베리파이가 아니에요 (model: ${model:-알 수 없음})" ;;
    esac
    [ "$(id -u)" -eq 0 ] || die "sudo bash install_services.sh 로 실행해 주세요"
    id "$PI_USER" >/dev/null 2>&1 || die "사용자 $PI_USER 가 없어요"
    command -v systemctl >/dev/null 2>&1 || die "systemctl 이 없어요"
}

check_files() {
    [ -d "$BASE" ] || die "$BASE 폴더가 없어요 (README 의 scp 순서대로 먼저 복사)"
    local s
    for s in $SERVICES; do
        [ -f "$HERE/systemd/$(unit_of "$s")" ] || die "$HERE/systemd/$(unit_of "$s") 가 없어요"
        [ -f "$BASE/$(script_of "$s")" ] || die "$BASE/$(script_of "$s") 가 없어요"
    done
    [ -s "$BASE/server_url" ] || die "$BASE/server_url 이 없거나 비었어요 (예: http://192.168.1.4:8000)"
    [ -s "$BASE/device_token" ] || die "$BASE/device_token 이 없거나 비었어요 (서버 DEVICE_SHARED_TOKEN 과 같은 값)"
    local g
    for g in $NEEDED_GROUPS; do
        getent group "$g" >/dev/null || die "그룹 $g 가 없어요 — 서비스의 SupplementaryGroups 가 실패해요"
    done
}

# ---- 패키지·venv ----

apt_install() {
    local pkg="$1"
    dpkg -s "$pkg" >/dev/null 2>&1 && return 0
    if [ -z "$APT_UPDATED" ]; then
        apt-get update -qq
        APT_UPDATED=1
    fi
    say "apt 설치: $pkg"
    apt-get install -y -qq "$pkg"
}

ensure_venv() {
    [ -x "$BASE/venv/bin/python" ] && return 0
    say "venv 만들기: $BASE/venv (시스템 패키지 같이 보기)"
    sudo -u "$PI_USER" -H python3 -m venv --system-site-packages "$BASE/venv"
}

enable_system_site() {
    local cfg="$BASE/venv/pyvenv.cfg"
    if grep -q '^include-system-site-packages' "$cfg"; then
        sed -i 's/^include-system-site-packages.*/include-system-site-packages = true/' "$cfg"
    else
        printf 'include-system-site-packages = true\n' >> "$cfg"
    fi
    say "venv: include-system-site-packages = true (apt 의 python3-lgpio 를 venv 에서 쓰기 위해)"
}

pip_install() {
    [ "$#" -gt 0 ] || return 0
    say "venv pip 설치: $*"
    sudo -u "$PI_USER" -H "$BASE/venv/bin/pip" install --quiet --disable-pip-version-check "$@"
}

install_packages() {
    local pip_pkgs=()
    if wants hand; then
        apt_install python3-lgpio
        pip_pkgs+=("$PIP_PACKAGES_HAND")
    fi
    if wants ups; then
        apt_install python3-smbus2 || say "apt 에 python3-smbus2 가 없어 venv pip 로만 설치해요"
        pip_pkgs+=("$PIP_PACKAGES_UPS")
    fi
    ensure_venv
    if wants hand; then
        enable_system_site
    fi
    pip_install "${pip_pkgs[@]+"${pip_pkgs[@]}"}"
}

add_groups() {
    local g
    for g in $NEEDED_GROUPS; do
        if ! id -nG "$PI_USER" | tr ' ' '\n' | grep -qx "$g"; then
            usermod -aG "$g" "$PI_USER"
            say "$PI_USER 를 $g 그룹에 넣었어요 (손으로 실행할 때 필요, 다시 로그인하면 적용)"
        fi
    done
}

ensure_i2c() {
    wants ups || return 0
    [ -e /dev/i2c-1 ] && return 0
    if command -v raspi-config >/dev/null 2>&1; then
        say "I2C 가 꺼져 있어 켭니다: raspi-config nonint do_i2c 0 (UPS 를 읽으려면 필요, 안 되면 재부팅)"
        raspi-config nonint do_i2c 0
    else
        say "주의: I2C 가 꺼져 있어요 — sudo raspi-config → Interface Options → I2C 를 켜야 UPS 를 읽어요"
    fi
}

# ---- temi.env ----

write_env() {
    local server_url token tmp
    server_url="$(tr -d '[:space:]' < "$BASE/server_url")"
    token="$(tr -d '[:space:]' < "$BASE/device_token")"
    case "$server_url" in
        http://*|https://*) ;;
        *) die "server_url 은 http:// 또는 https:// 로 시작해야 해요" ;;
    esac
    [ -n "$token" ] || die "device_token 이 비었어요"
    printf '%s' "$token" | grep -Eq '^[A-Za-z0-9._~+/=-]+$' \
        || die "device_token 에 쓸 수 없는 글자가 있어요 (영문·숫자·._~+/=- 만, systemd 환경 파일용)"
    tmp="$(mktemp "$BASE/.temi.env.XXXXXX")"
    printf 'SERVER_URL=%s\nDEVICE_TOKEN=%s\n' "$server_url" "$token" > "$tmp"
    chown "$PI_USER:$PI_USER" "$tmp"
    chmod 600 "$tmp"
    mv -f "$tmp" "$BASE/temi.env"
    say "temi.env 만듦 (600, $PI_USER): SERVER_URL=$server_url, DEVICE_TOKEN=(숨김)"
}

# ---- 유닛 ----

stop_manual_camera() {
    wants camera || return 0
    systemctl stop "$(unit_of camera)" 2>/dev/null || true
    if pkill -f "$BASE/camera_push.py" 2>/dev/null; then
        say "start_camera.sh 로 켠 camera_push 를 멈췄어요 (이제 서비스가 켠다)"
    fi
}

install_units() {
    local s
    for s in $SERVICES; do
        install -m 644 "$HERE/systemd/$(unit_of "$s")" "$UNIT_DIR/$(unit_of "$s")"
    done
    systemctl daemon-reload
    for s in $SERVICES; do
        systemctl enable "$(unit_of "$s")" >/dev/null
        systemctl restart "$(unit_of "$s")"
        say "켬: $(unit_of "$s")"
    done
}

show_status() {
    sleep 3
    say ""
    say "== 상태 (자세한 로그: journalctl -u temi-camera|temi-hand|temi-ups -f) =="
    local s unit
    for s in $SERVICES; do
        unit="$(unit_of "$s")"
        printf '%-22s %s / %s\n' "$unit" \
            "$(systemctl is-enabled "$unit" 2>/dev/null || true)" "$(systemctl is-active "$unit" 2>/dev/null || true)"
        journalctl -u "$unit" -n 4 --no-pager -o cat 2>/dev/null | sed 's/^/    /' || true
    done
}

uninstall() {
    local s unit
    for s in $SERVICES; do
        unit="$(unit_of "$s")"
        systemctl disable --now "$unit" 2>/dev/null || true
        rm -f "$UNIT_DIR/$unit"
        say "지움: $unit"
    done
    systemctl daemon-reload
    systemctl reset-failed 2>/dev/null || true
    say "temi.env·venv·그룹·pyvenv.cfg 는 그대로 둡니다. 카메라는 ./start_camera.sh 로 예전처럼 켤 수 있어요."
}

# ---- 시작 ----

parse_args() {
    MODE="install"
    SERVICES=""
    local a
    for a in "$@"; do
        case "$a" in
            -h|--help) usage; exit 0 ;;
            --uninstall) MODE="uninstall" ;;
            camera|hand|ups) SERVICES="$SERVICES $a" ;;
            *) die "모르는 인자: $a (camera | hand | ups | --uninstall)" ;;
        esac
    done
    SERVICES="${SERVICES:-$ALL_SERVICES}"
    SERVICES="$(printf '%s' "$SERVICES" | tr ' ' '\n' | awk 'NF && !seen[$0]++' | tr '\n' ' ')"
}

main() {
    parse_args "$@"
    check_platform
    if [ "$MODE" = "uninstall" ]; then
        uninstall
        return 0
    fi
    check_files
    install_packages
    add_groups
    ensure_i2c
    write_env
    stop_manual_camera
    install_units
    show_status
}

main "$@"
