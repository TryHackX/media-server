# shellcheck shell=bash
# The record of the installation and the last look at it.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

# What this run did, for the state file.
NEW_FILES=()
MODULES_ENABLED_NOW=()
PACKAGES_INSTALLED_NOW=()
SITES_DISABLED_NOW=()
SITES_ENABLED_NOW=()
FIREWALL_ENABLED_NOW=0
DATABASE_CREATED_NOW=0
ACCOUNT_CREATED_NOW=0
ADMIN_CREATED_NOW=""
BUNDLE_WRITTEN=0
CERTIFICATE_FINGERPRINT=""
# What the last look found that must not stay as it is: the run ends with an error.
BROKEN=()
FAILURE_HOOK=""

step_state() {
    local position count index item wanted_off seen
    step step.state
    req_new
    req state_file "$SYS$STATE_FILE"
    req dry_run "$DRY_RUN"
    req update.product_version "${E[version]:-}"
    req update.service_port "$(service_port)"
    if [[ "$FLOW" == "install" ]]; then req update.install_completed 1; fi
    if [[ -n "$ADMIN_CREATED_NOW" ]]; then req update.admin "$ADMIN_CREATED_NOW"; fi
    if [[ "$FLOW" == "install" || "$FLOW" == "access" ]]; then
        req update.access.mode "${A[access.mode]}"
        req update.access.host_name "${A[access.host_name]:-}"
        req update.access.home_address "${A[access.home_address]:-}"
        req update.access.allow_lan "${A[access.allow_lan]:-0}"
        req update.access.certificate "${A[access.certificate]:-none}"
        req update.access.certificate_file "${P[certificate.file]:-}"
        req update.access.key_file "${P[certificate.key]:-}"
        req update.access.acme_email "${A[access.acme_email]:-}"
        req update.access.acme_agree_tos "${A[access.acme_agree_tos]:-0}"
        count="${A[access.vps_addresses.count]:-0}"
        req update.access.vps_addresses.count "$count"
        for ((position = 0; position < count; position++)); do
            req "update.access.vps_addresses.$position" "${A[access.vps_addresses.$position]}"
        done
        count="${P[sites.count]:-0}"
        req update.apache.sites.count "$count"
        for ((position = 0; position < count; position++)); do
            req "update.apache.sites.$position" "${P[sites.$position]}"
        done
        # Sites of the system this installer switched off, in this run or an earlier one, and still wants off.
        index=0
        wanted_off=" $(list_items P disable_sites | tr '\n' ' ')"
        seen=" "
        for item in "${SITES_DISABLED_NOW[@]:-}" $(list_items ST apache.disabled_sites); do
            if [[ -n "$item" && "$wanted_off" == *" $item "* && "$seen" != *" $item "* ]]; then
                req "update.apache.disabled_sites.$index" "$item"
                index=$((index + 1))
                seen="$seen$item "
            fi
        done
        req update.apache.disabled_sites.count "$index"
        req update.firewall.managed "${P[firewall.manage]:-0}"
        # What was answered, for the next change; "managed" is what this machine allowed.
        req update.firewall.manage "${A[firewall.manage]:-1}"
        req update.firewall.trust_lan "${A[firewall.trust_lan]:-1}"
        for item in lan_subnets extra_ports; do
            count="${A[firewall.$item.count]:-0}"
            req "update.firewall.$item.count" "$count"
            for ((position = 0; position < count; position++)); do
                req "update.firewall.$item.$position" "${A[firewall.$item.$position]}"
            done
        done
        if [[ "$FIREWALL_ENABLED_NOW" -eq 1 || "${ST[firewall.enabled_by_installer]:-0}" == "1" ]]; then
            req update.firewall.enabled_by_installer 1
        else
            req update.firewall.enabled_by_installer 0
        fi
        if [[ "${P[firewall.manage]:-0}" == "1" ]]; then
            # An unmanaged firewall keeps the record of what an earlier run added, so that an uninstall can still take it away.
            count="${P[firewall.rules.count]:-0}"
            req update.firewall.rules.count "$count"
            for ((position = 0; position < count; position++)); do
                req "update.firewall.rules.$position" "${P[firewall.rules.$position]}"
            done
        fi
        req update.fail2ban.installed "${P[fail2ban]:-0}"
        if [[ "${A[access.mode]}" == "vps" ]]; then req update.bundle_dir "$BUNDLE_DIR"; else req update.bundle_dir ""; fi
    fi
    if [[ "$FLOW" == "install" ]]; then
        req update.database.name "${A[database.name]}"
        req update.database.user "${A[database.user]}"
        req update.database.ddl_user "${P[migrate_user]:-}"
        if [[ "$DATABASE_CREATED_NOW" -eq 1 || "${ST[database.created_by_installer]:-0}" == "1" ]]; then
            req update.database.created_by_installer 1
        else
            req update.database.created_by_installer 0
        fi
        req update.database.account_by_installer "$([[ "$ACCOUNT_CREATED_NOW" -eq 1 || "${ST[database.account_by_installer]:-0}" == "1" ]] && printf 1 || printf 0)"
    fi
    index=0
    for item in "${NEW_FILES[@]:-}"; do
        if [[ -n "$item" ]]; then req "update.files.$index" "$item"; index=$((index + 1)); fi
    done
    req update.files.count "$index"
    index=0
    for item in "${NEW_FILES[@]:-}"; do
        if [[ -n "$item" && -f "$SYS$item" ]]; then
            req "update.sums.$index.path" "$item"
            req "update.sums.$index.sum" "$(file_sum "$item")"
            index=$((index + 1))
        fi
    done
    req update.sums.count "$index"
    index=0
    for item in "${MODULES_ENABLED_NOW[@]:-}"; do
        if [[ -n "$item" ]]; then req "update.modules_enabled.$index" "$item"; index=$((index + 1)); fi
    done
    req update.modules_enabled.count "$index"
    index=0
    for item in "${PACKAGES_INSTALLED_NOW[@]:-}"; do
        if [[ -n "$item" ]]; then req "update.packages_installed.$index" "$item"; index=$((index + 1)); fi
    done
    req update.packages_installed.count "$index"
    ask_helper debian-state
    # The record holds the home address and nothing outside this installer reads it: root's alone.
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) $(t log.file.write "$STATE_FILE" 0600 "root:root")"
    else
        emit "    \$ $(t log.file.write "$STATE_FILE" 0600 "root:root")"
        chown root:root "$SYS$STATE_FILE"
        chmod 0600 "$SYS$STATE_FILE"
    fi
    return 0
}

http_status() {
    # http_status CURL-ARG... - the status code of one request (000 when nothing answered).
    local code
    code="$(curl --silent --output /dev/null --write-out '%{http_code}' --max-time 15 "$@" 2>/dev/null)" || true
    code="${code%$'\r'}"
    printf '%s' "${code:-000}"
}

page_is_ours() {
    # page_is_ours CURL-ARG... - every page of the application names its base; Debian's default page answers 200 as well.
    [[ "$(curl --silent --max-time 15 "$@" 2>/dev/null)" == *'name="media-app-base"'* ]]
}

step_verify() {
    local mode="${A[access.mode]}" host="${A[access.host_name]:-}" base arguments=() code
    step step.verify
    case "$mode" in
        direct)
            base="https://$host"
            arguments=(--resolve "$host:443:127.0.0.1")
            # A certificate signed by this machine cannot be checked against anybody.
            if [[ "${A[access.certificate]:-}" != "letsencrypt" ]]; then arguments+=(--insecure); fi ;;
        vps)
            # The certificate names nobody on purpose, so there is no name to check it against.
            base="https://127.0.0.1"
            arguments=(--insecure --header "Host: $host") ;;
        *)
            base="http://127.0.0.1" ;;
    esac
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) curl http://127.0.0.1:$(service_port)/health/ready ; curl $base/ ; curl $base/media-next-api?action=auth_state ; curl $base/media-transfer/health/ready (403)"
        return 0
    fi
    code="$(http_status "http://127.0.0.1:$(service_port)/health/ready")"
    if [[ "$code" == "200" ]] || only_away_folders "$(curl --silent --max-time 5 "http://127.0.0.1:$(service_port)/health/ready" 2>/dev/null)"; then
        ok log.verify.service
    else
        warn log.verify.service.failed "$code"
    fi
    code="$(http_status "${arguments[@]}" "$base/")"
    if [[ "$code" != "200" ]]; then
        warn log.verify.page.failed "$base/" "$code"
    elif page_is_ours "${arguments[@]}" "$base/"; then
        ok log.verify.page "$base/"
    else
        warn log.verify.page.foreign "$base/"
    fi
    code="$(http_status "${arguments[@]}" "$base/media-next-api?action=auth_state")"
    if [[ "$code" == "200" ]]; then ok log.verify.bridge; else warn log.verify.bridge.failed "$code"; fi
    code="$(http_status "${arguments[@]}" "$base/media-transfer/health/ready")"
    if [[ "$code" == "403" ]]; then
        ok log.verify.internal
    elif [[ "$code" == "000" ]]; then
        warn log.verify.internal.failed "$code"
    else
        # Open to whoever reaches the site.
        BROKEN+=("$(t log.verify.internal.failed "$code")")
        fail log.verify.internal.failed "$code"
    fi
    return 0
}
