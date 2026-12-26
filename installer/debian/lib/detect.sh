# shellcheck shell=bash
# What is on this machine. Everything here only looks; the facts land in E, and preflight turns them into the list a person sees first.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

detect_system() {
    local key value
    E[os_id]=""
    E[os_like]=""
    E[os_version]=""
    E[os_name]=""
    if [[ -r "$SYS/etc/os-release" ]]; then
        while IFS='=' read -r key value || [[ -n "$key" ]]; do
            value="${value%$'\r'}"
            value="${value%\"}"
            value="${value#\"}"
            case "$key" in
                ID) E[os_id]="$value" ;;
                ID_LIKE) E[os_like]="$value" ;;
                VERSION_ID) E[os_version]="$value" ;;
                PRETTY_NAME) E[os_name]="$value" ;;
            esac
        done < "$SYS/etc/os-release"
    fi
    E[is_root]=0
    # For the tests, which have no root to be.
    if [[ "${EUID:-$(id -u)}" -eq 0 || ( -n "$SYS" && "${TRYHACKX_ASSUME_ROOT:-0}" == "1" ) ]]; then E[is_root]=1; fi
    E[systemd]=0
    if [[ -d "$SYS/run/systemd/system" ]]; then E[systemd]=1; fi
    E[python_version]="$(probe "$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    E[python_version]="${E[python_version]%$'\r'}"
    E[version]="$(sed -n 's/^version = "\(.*\)".*/\1/p' "$THX_ROOT/pyproject.toml" 2>/dev/null | head -n 1)"
    E[has_build]=0
    if [[ -f "$THX_ROOT/public/assets/build/index.html" ]]; then E[has_build]=1; fi
    # A clone is built from its sources every time: a build left in it is the interface of an older pull.
    E[has_sources]=0
    if [[ -f "$THX_ROOT/frontend/package-lock.json" ]]; then E[has_sources]=1; fi
    # The tests run this installer out of the repository itself and say which kind of tree it stands for.
    case "${TRYHACKX_SOURCE_LAYOUT:-}" in
        package) E[has_build]=1; E[has_sources]=0 ;;
        clone) E[has_build]=0; E[has_sources]=1 ;;
        built-clone) E[has_build]=1; E[has_sources]=1 ;;
    esac
    E[has_node]=0
    if have npm && have node; then E[has_node]=1; fi
    # The packs in frontend/vendor go into an interface built here. Dot folders are no packs.
    E[vendor_packs]=""
    if [[ -d "$THX_ROOT/frontend/vendor" ]]; then
        local pack packs=()
        for pack in "$THX_ROOT"/frontend/vendor/*/; do
            [[ -d "$pack" ]] || continue
            pack="${pack%/}"
            packs+=("${pack##*/}")
        done
        if [[ ${#packs[@]} -gt 0 ]]; then
            E[vendor_packs]="$(printf '%s, ' "${packs[@]}")"
            E[vendor_packs]="${E[vendor_packs]%, }"
        fi
    fi
    return 0
}

free_megabytes() {
    # Free space where PATH lives (or will live): its nearest existing parent decides.
    local path="$SYS$1"
    while [[ ! -d "$path" && "$path" != "/" && "$path" == */* ]]; do
        path="${path%/*}"
        if [[ -z "$path" ]]; then path="/"; fi
    done
    probe df -Pm "$path" | awk 'NR == 2 { print $4 }'
}

detect_disk() {
    E[disk_opt_mb]="$(free_megabytes "$PREFIX")"
    E[disk_var_mb]="$(free_megabytes "$STATE_DIR")"
    return 0
}

detect_network() {
    local line address index=0 source
    while IFS= read -r line; do
        # 2: eth0    inet 192.168.1.20/24 brd 192.168.1.255 scope global dynamic eth0
        address="$(awk '{ for (i = 1; i < NF; i++) if ($i == "inet" || $i == "inet6") { print $(i + 1); exit } }' <<< "$line")"
        if [[ -n "$address" ]]; then
            E[lan_cidrs.$index]="$address"
            index=$((index + 1))
        fi
    done < <(probe ip -o addr show scope global)
    E[lan_cidrs.count]="$index"
    # The address this machine uses towards the world; no packet is sent to find it.
    source="$(probe ip -4 route get 203.0.113.1 | awk '{ for (i = 1; i < NF; i++) if ($i == "src") { print $(i + 1); exit } }')"
    if [[ -z "$source" && "$index" -gt 0 ]]; then
        source="${E[lan_cidrs.0]%%/*}"
    fi
    E[lan_address]="$source"
    E[network_ok]=0
    if [[ -n "$(probe getent hosts deb.debian.org)" ]]; then E[network_ok]=1; fi
    return 0
}

detect_ssh() {
    local port index=0 client="" current=""
    if [[ -n "${SSH_CONNECTION:-}" ]]; then
        # client-address client-port server-address server-port
        read -r client _ _ current <<< "$SSH_CONNECTION"
    fi
    # The configuration may have changed since sshd started, and with ssh.socket it is systemd that listens.
    while IFS= read -r port; do
        E[ssh_ports.$index]="$port"
        index=$((index + 1))
    done < <({
            printf '%s\n' "$current"
            probe sshd -T | awk '$1 == "port" { print $2 }'
            probe ss -H -tlnp | awk '/users:\(\("sshd"/ { n = split($4, part, ":"); print part[n] }'
            systemctl is-active --quiet ssh.socket 2>/dev/null && probe systemctl show --property=Listen --value ssh.socket | awk '{ for (i = 1; i <= NF; i++) if ($i ~ /:[0-9]+$/) { n = split($i, part, ":"); print part[n] } }'
        } | awk '/^[0-9]+$/ && !seen[$1]++')
    if [[ -z "$client" ]]; then
        # sudo drops SSH_CONNECTION; the terminal still knows where it was opened from.
        client="$(probe who am i | sed -n 's/.*(\([^)]*\)).*/\1/p' | head -n 1)"
    fi
    if [[ "$index" -eq 0 ]]; then
        E[ssh_ports.0]=22
        index=1
    fi
    E[ssh_ports.count]="$index"
    E[ssh_client]="$client"
    detect_ssh_peers
    return 0
}

detect_ssh_peers() {
    # Who is connected over SSH right now: without a terminal under sudo the session names no client, and the firewall must not shut out the person running this.
    local receive send local_address peer port number host index=0 seen=" "
    # With a state filter ss leaves the state column out: Recv-Q Send-Q Local:Port Peer:Port.
    while read -r receive send local_address peer _; do
        : "$receive" "$send"
        number="${local_address##*:}"
        for port in $(list_items E ssh_ports); do
            [[ "$port" == "$number" ]] || continue
            host="${peer%:*}"
            host="${host#\[}"
            host="${host%\]}"
            host="${host#::ffff:}"
            if [[ -n "$host" && "$seen" != *" $host "* ]]; then
                seen="$seen$host "
                E[ssh_peers.$index]="$host"
                index=$((index + 1))
            fi
        done
    done < <(probe ss -H -tn state established)
    E[ssh_peers.count]="$index"
    return 0
}

port_owner() {
    # The program listening on TCP port $1: empty when the port is free, "?" when taken by something unnamed.
    local output pattern='users:\(\("([^"]+)"'
    output="$(probe ss -H -tlnp "sport = :$1")"
    if [[ -z "$output" ]]; then return 0; fi
    if [[ "$output" =~ $pattern ]]; then
        printf '%s' "${BASH_REMATCH[1]}"
    else
        printf '?'
    fi
}

detect_ports() {
    local port state receive send address rest index=0 seen=" " host number protocol
    E[port80_owner]="$(port_owner 80)"
    E[port443_owner]="$(port_owner 443)"
    # What else answers the network here, UDP too: switching a firewall on closes it.
    for protocol in tcp udp; do
        while read -r state receive send address rest; do
            : "$state" "$receive" "$send" "$rest"
            number="${address##*:}"
            host="${address%:*}"
            [[ "$number" =~ ^[0-9]+$ ]] || continue
            case "$host" in
                127.*|"[::1]"|::1|"[::ffff:127."*) continue ;;
            esac
            if [[ "$protocol" == "udp" ]]; then
                # A DHCP client: ufw lets its replies in.
                case "$number" in
                    68|546) continue ;;
                esac
            fi
            if [[ "$protocol" == "tcp" ]]; then
                case "$number" in
                    80|443) continue ;;
                esac
                for port in $(list_items E ssh_ports); do
                    if [[ "$port" == "$number" ]]; then continue 2; fi
                done
            fi
            if [[ "$seen" != *" $number/$protocol "* ]]; then
                seen="$seen$number/$protocol "
                E[listeners.$index]="$number/$protocol"
                index=$((index + 1))
            fi
        done < <(if [[ "$protocol" == "tcp" ]]; then probe ss -H -tln; else probe ss -H -uln; fi)
    done
    E[listeners.count]="$index"
    return 0
}

free_service_port() {
    # The port of the transfer service: the usual one, or the next that nobody holds.
    local port
    for port in 8765 8766 8767 8768 8769 8770 8771 8772; do
        if [[ -z "$(port_owner "$port")" ]]; then
            printf '%s' "$port"
            return 0
        fi
    done
    printf '8765'
}

detect_firewall() {
    E[ufw_active]=0
    E[ufw_open_443]=0
    if have ufw; then
        # ufw is translated: without the C locale a firewall that is on would be taken for one that is off, and widened.
        LC_ALL=C probe ufw status > "$WORK_DIR/ufw-status"
        LC_ALL=C probe ufw show added > "$WORK_DIR/ufw-added"
        if grep -q '^Status: active' "$WORK_DIR/ufw-status"; then E[ufw_active]=1; fi
    fi
    # Without root the rule set cannot be read (only a dry run gets that far).
    if [[ "${E[is_root]:-0}" == "1" ]] && have nft; then probe nft list ruleset > "$WORK_DIR/nft-ruleset"; fi
    req_new
    if [[ -s "$WORK_DIR/nft-ruleset" ]]; then req ruleset "$WORK_DIR/nft-ruleset"; fi
    if [[ -s "$WORK_DIR/ufw-status" ]]; then req ufw_status "$WORK_DIR/ufw-status"; fi
    if [[ -s "$WORK_DIR/ufw-added" ]]; then req ufw_added "$WORK_DIR/ufw-added"; fi
    ask_helper debian-firewall
    # The guide for the VPS must not say that it is the only one let in when it is not.
    E[ufw_open_443]="${R[open_443]}"
    E[docker]="${R[docker]}"
    copy_list R ufw_rules E ufw_rules
    E[foreign_firewall]=""
    if [[ "${E[ufw_active]}" -ne 1 ]]; then E[foreign_firewall]="$(other_firewall "${R[filters]}")"; fi
    E[fail2ban_active]=0
    if systemctl is-active --quiet fail2ban >/dev/null 2>&1; then E[fail2ban_active]=1; fi
    return 0
}

other_firewall() {
    # other_firewall FILTERS - a firewall that already filters this machine: firewalld or somebody's own nftables. ufw on top would be a second "drop the rest".
    if systemctl is-active --quiet firewalld >/dev/null 2>&1; then
        printf 'firewalld'
        return 0
    fi
    if [[ "$1" == "1" ]] || { [[ "${E[is_root]:-0}" != "1" ]] && systemctl is-active --quiet nftables >/dev/null 2>&1; }; then
        printf 'nftables'
    fi
    return 0
}

detect_apache() {
    local file name index=0
    E[apache_installed]=0
    if have apache2ctl; then E[apache_installed]=1; fi
    # Behind a VPS ours must be the first site on 443. On 80, a site read before ours answers every request made by address.
    local plain=0
    for file in "$SYS$SITES_ENABLED"/*.conf; do
        [[ -e "$file" ]] || continue
        name="$(basename -- "$file" .conf)"
        if [[ "$name" == "$HTTP_SITE" || "$name" == "$HTTPS_SITE" ]]; then continue; fi
        if grep -Eiq '^[[:space:]]*<VirtualHost[^>]*:443[[:space:]>]' "$file" 2>/dev/null; then
            E[https_sites.$index]="$name"
            index=$((index + 1))
        fi
        if [[ "$name" != "000-default" ]] && grep -Eiq '^[[:space:]]*<VirtualHost[^>]*:80[[:space:]>]' "$file" 2>/dev/null; then
            E[http_sites.$plain]="$name"
            plain=$((plain + 1))
        fi
    done
    E[https_sites.count]="$index"
    E[http_sites.count]="$plain"
    # An Apache that hands PHP to PHP-FPM keeps doing so: libapache2-mod-php would switch the whole server to prefork.
    E[php_fpm]=""
    if ! compgen -G "$SYS/etc/apache2/mods-enabled/php*.load" > /dev/null; then
        for file in "$SYS/etc/apache2/conf-enabled"/php*-fpm.conf; do
            [[ -e "$file" ]] || continue
            name="$(basename -- "$file" .conf)"
            name="${name#php}"
            name="${name%-fpm}"
            if [[ "$name" =~ ^[0-9]\.[0-9]{1,2}$ ]]; then E[php_fpm]="$name"; fi
        done
    fi
    return 0
}

detect_installation() {
    E[existing]=0
    E[has_release]=0
    E[has_state]=0
    E[service_active]=0
    if [[ -f "$SYS$CONFIG" ]]; then E[existing]=1; fi
    # The directory is root's and the service group's: any other account sees that it is there and nothing inside it.
    E[unreadable]=0
    if [[ "${E[is_root]}" -ne 1 && -d "$SYS$CONFIG_DIR" && ! -r "$SYS$CONFIG_DIR" ]]; then E[unreadable]=1; fi
    if [[ -e "$SYS$CURRENT" || -L "$SYS$CURRENT" ]]; then E[has_release]=1; fi
    if [[ -f "$SYS$STATE_FILE" ]]; then E[has_state]=1; fi
    if [[ "$(probe systemctl is-active "$SERVICE")" == "active" ]]; then E[service_active]=1; fi
    DB_CLIENT=""
    if have mariadb; then DB_CLIENT="mariadb"; elif have mysql; then DB_CLIENT="mysql"; fi
    return 0
}

detect_machine() {
    detect_system
    detect_disk
    detect_network
    detect_ssh
    detect_ports
    detect_firewall
    detect_apache
    detect_installation
    return 0
}

# ---------------------------------------------------------------- the list a person sees

PREFLIGHT_ERRORS=0
PREFLIGHT_NEEDS_CONSENT=0

preflight_row() {
    # preflight_row ok|warn|error KEY [ARG...]
    local level="$1"
    shift
    case "$level" in
        ok) ok "$@" ;;
        warn) warn "$@" ;;
        error)
            fail "$@"
            PREFLIGHT_ERRORS=$((PREFLIGHT_ERRORS + 1)) ;;
    esac
    return 0
}

preflight() {
    # The checks that depend on no answer, as far as this run (FLOW) needs them. Returns 1 when it cannot go on.
    local system="${E[os_name]:-${E[os_id]:-?}}" major minor
    PREFLIGHT_ERRORS=0
    PREFLIGHT_NEEDS_CONSENT=0
    emit ""
    say preflight.title

    if [[ "${E[os_id]}" == "debian" && "${E[os_version]}" == "13" ]]; then
        preflight_row ok preflight.os.ok "$system"
    elif [[ "${E[os_id]}" == "debian" || "${E[os_id]}" == "ubuntu" || " ${E[os_like]} " == *" debian "* ]]; then
        preflight_row warn preflight.os.other "$system"
        PREFLIGHT_NEEDS_CONSENT=1
    else
        preflight_row error preflight.os.unsupported "$system"
    fi

    if [[ "${E[is_root]}" -eq 1 ]]; then
        preflight_row ok preflight.root.ok
    elif [[ "$DRY_RUN" -eq 1 ]]; then
        preflight_row warn preflight.root.dry
    else
        preflight_row error preflight.root.missing
    fi

    if [[ "${E[systemd]}" -eq 1 ]]; then
        preflight_row ok preflight.systemd.ok
    else
        preflight_row error preflight.systemd.missing
    fi

    major="${E[python_version]%%.*}"
    minor="${E[python_version]#*.}"
    if [[ "$major" =~ ^[0-9]+$ && "$minor" =~ ^[0-9]+$ ]] && ((major > 3 || (major == 3 && minor >= 11))); then
        preflight_row ok preflight.python.ok "${E[python_version]}"
    else
        preflight_row error preflight.python.old "${E[python_version]:-?}"
    fi

    if [[ "$FLOW" != "uninstall" ]]; then
        if [[ "${E[disk_opt_mb]}" =~ ^[0-9]+$ ]]; then
            if [[ "${E[disk_opt_mb]}" -lt 1500 && ( "$FLOW" == "install" || "$FLOW" == "update" ) ]]; then
                preflight_row error preflight.disk.low "$PREFIX" "${E[disk_opt_mb]}" 1500
            elif [[ "${E[disk_opt_mb]}" -lt 1500 ]]; then
                preflight_row warn preflight.disk.low "$PREFIX" "${E[disk_opt_mb]}" 1500
            else
                preflight_row ok preflight.disk.ok "$PREFIX" "${E[disk_opt_mb]}"
            fi
        fi
        if [[ "${E[disk_var_mb]}" =~ ^[0-9]+$ && "${E[disk_var_mb]}" -lt 2000 ]]; then
            preflight_row warn preflight.disk.cache "$STATE_DIR" "${E[disk_var_mb]}"
        fi
    fi

    case "$FLOW" in
        install|update|access|vps|rotate)
            if [[ "${E[network_ok]}" -eq 1 ]]; then
                preflight_row ok preflight.network.ok
            else
                preflight_row warn preflight.network.missing
            fi ;;
    esac

    if [[ "$FLOW" == "install" || ( "$FLOW" == "update" && "${E[has_sources]:-0}" -ne 1 ) ]]; then
        if [[ "${E[has_build]}" -eq 1 ]]; then
            preflight_row ok preflight.build.ok
        else
            preflight_row warn preflight.build.missing
        fi
    fi

    if [[ -n "${E[lan_address]}" ]]; then
        preflight_row ok preflight.address "${E[lan_address]}"
    fi
    if [[ "$PREFLIGHT_ERRORS" -gt 0 ]]; then return 1; fi
    return 0
}

port_problems() {
    # The ports the chosen shape needs must be free or Apache's own. Prints one sentence per conflict.
    local mode="$1" port owner needed=()
    case "$mode" in
        # Debian's Apache listens on 80 too: with that port held by another program it does not start at all.
        direct|vps) needed=(80 443) ;;
        lan|local) needed=(80) ;;
    esac
    for port in "${needed[@]}"; do
        if [[ "$port" == "80" ]]; then owner="${E[port80_owner]:-}"; else owner="${E[port443_owner]:-}"; fi
        if [[ -n "$owner" && "$owner" != "apache2" && "$owner" != "?" ]]; then
            t problem.port.taken "$port" "$owner"
            printf '\n'
        fi
    done
    return 0
}
