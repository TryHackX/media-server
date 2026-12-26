# shellcheck shell=bash
# Steps on the system itself: packages, PHP, the release, the units and the timers.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

install_missing() {
    # install_missing PACKAGE... - what is not here yet comes from apt.
    local package missing=() status
    for package in "$@"; do
        # shellcheck disable=SC2016  # ${Status} is dpkg-query's own placeholder, not a shell variable
        status="$(probe dpkg-query -W -f='${Status}' "$package")"
        if [[ "$status" != *"install ok installed"* ]]; then missing+=("$package"); fi
    done
    if [[ "${#missing[@]}" -eq 0 ]]; then
        ok log.packages.present
        return 0
    fi
    note log.packages.missing "${missing[*]}"
    run env DEBIAN_FRONTEND=noninteractive apt-get update || die_t error.apt.update
    run env DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing[@]}" || die_t error.apt.install
    PACKAGES_INSTALLED_NOW+=("${missing[@]}")
    return 0
}

step_packages() {
    step step.packages
    # shellcheck disable=SC2046  # one package a word
    install_missing $(list_items P packages)
    if [[ -n "${P[php_fpm]:-}" && " ${PACKAGES_INSTALLED_NOW[*]} " == *" php${P[php_fpm]}-"* ]]; then
        # PHP-FPM reads its extensions when it starts: the bridge's new ones only after a reload.
        run systemctl reload "php${P[php_fpm]}-fpm" || warn log.php.fpmReload "php${P[php_fpm]}-fpm"
    fi
    run systemctl enable --now mariadb || die_t error.service.start mariadb
    run systemctl enable --now apache2 || die_t error.service.start apache2
    if [[ "$DRY_RUN" -eq 1 ]]; then return 0; fi
    DB_CLIENT=""
    if have mariadb; then DB_CLIENT="mariadb"; elif have mysql; then DB_CLIENT="mysql"; fi
    [[ -n "$DB_CLIENT" ]] || die_t error.db.noClient
    check_php
}

step_build_tools() {
    # Node.js and npm from Debian, unless both are there: NodeSource's nodejs carries npm and conflicts with Debian's.
    step step.buildTools
    if [[ "${E[has_node]:-0}" -eq 1 ]]; then ok log.packages.present; else install_missing nodejs npm; fi
}

check_php() {
    # The bridge needs these five; `php -l` passes without them and the first request does not.
    local report missing binary="php"
    # Behind PHP-FPM the bridge runs in that PHP version, whichever one /usr/bin/php points at.
    if [[ -n "${P[php_fpm]:-}" ]] && have "php${P[php_fpm]}"; then binary="php${P[php_fpm]}"; fi
    # shellcheck disable=SC2016  # the dollar signs belong to PHP
    report="$(probe "$binary" -r 'foreach (["pdo_mysql","mbstring","curl","xmlreader","openssl"] as $e) { if (!extension_loaded($e)) { echo $e, " "; } }')"
    missing="${report%$'\r'}"
    if [[ -n "${missing// /}" ]]; then
        die_t error.php.extensions "$missing"
    fi
    ok log.php.extensions
    return 0
}

step_release() {
    local arguments=(--source "$THX_ROOT" --migrate --migrate-config "$SYS$MIGRATE_CONFIG")
    step step.release
    if [[ -n "$SYS" ]]; then
        arguments+=(--prefix "$SYS$PREFIX" --config "$SYS$CONFIG" --state-dir "$SYS$STATE_DIR" --log-dir "$SYS$LOG_DIR"
            --backup-dir "$SYS$BACKUP_ROOT/database")
    fi
    # The copy of this run is made already, or the database is minutes old and empty.
    if [[ "$DATABASE_COPIED" -eq 1 || "$DATABASE_CREATED_NOW" -eq 1 ]]; then arguments+=(--no-backup); fi
    if [[ "${P[build_frontend]:-0}" == "1" ]]; then arguments+=(--build-frontend); fi
    if [[ ! -f "$SYS$SYSTEMD_DIR/$SERVICE.service" ]]; then
        # No unit yet, so nothing to restart and nothing to ask whether it is healthy.
        arguments+=(--no-service --no-health)
    fi
    run bash "$RELEASE_SCRIPT" "${arguments[@]}" || die_t error.release
}

install_command() {
    # `sudo media-server check` instead of the long line with the interpreter and the configuration.
    req_new
    req source "$THX_ROOT/deploy/debian/media-server"
    req output "$WORK_DIR/media-server"
    ask_helper debian-mark
    if [[ -e "$SYS$COMMAND" ]]; then
        if ! is_ours "$COMMAND"; then warn log.file.foreign "$COMMAND"; return 0; fi
        if same_text "$WORK_DIR/media-server" "$SYS$COMMAND"; then return 0; fi
    fi
    install_file "$WORK_DIR/media-server" "$COMMAND" 0755
}

step_units() {
    local unit
    step step.units
    for unit in "${UNITS[@]}"; do
        req_new
        req source "$THX_ROOT/deploy/systemd/$unit"
        req output "$WORK_DIR/units/$unit"
        ask_helper debian-mark
        install_file "$WORK_DIR/units/$unit" "$SYSTEMD_DIR/$unit" 0644
    done
    install_command
    run systemctl daemon-reload || die_t error.systemd
    run systemctl enable "$SERVICE.service" || die_t error.systemd
    run systemctl restart "$SERVICE.service" || die_t error.service.start "$SERVICE"
    wait_for_service || die_t error.service.health "$(service_port)" "$SERVICE"
}

step_units_refresh() {
    if units_differ; then
        step_units
        run systemctl enable --now "${TIMERS[@]}" || true
    else
        step step.units
        ok log.units.same
        install_command
    fi
    return 0
}

units_differ() {
    # Whether the units of this tree differ from the installed ones.
    local unit
    for unit in "${UNITS[@]}"; do
        req_new
        req source "$THX_ROOT/deploy/systemd/$unit"
        req output "$WORK_DIR/units/$unit"
        ask_helper debian-mark
        if ! cmp -s "$WORK_DIR/units/$unit" "$SYS$SYSTEMD_DIR/$unit"; then return 0; fi
    done
    return 1
}

restart_service() {
    step step.restart
    run systemctl restart "$SERVICE.service" || die_t error.service.start "$SERVICE"
    wait_for_service || die_t error.service.health "$(service_port)" "$SERVICE"
}

only_away_folders() {
    # only_away_folders ANSWER - whether health/ready misses nothing but folders that are not there at all: a disk that is not plugged in.
    local missing id position away=" " count="${A[folders.count]:-0}"
    missing="$(sed -n 's/.*"unavailable_roots":\[\([^]]*\)\].*/\1/p' <<< "$1" | tr -d '" ' | tr ',' ' ')"
    [[ -n "$missing" ]] || return 1
    for ((position = 0; position < count; position++)); do
        if [[ ! -d "$SYS${A[folders.$position.path]}" ]]; then away+="${A[folders.$position.id]} "; fi
    done
    for id in $missing; do
        [[ "$away" == *" $id "* ]] || return 1
    done
    return 0
}

wait_for_service() {
    # health/ready answers only when the service can really read the folders, which is what a folder under /home fails at.
    local url deadline body
    url="http://127.0.0.1:$(service_port)/health/ready"
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) curl --fail $url"
        return 0
    fi
    deadline=$((SECONDS + ${TRYHACKX_SERVICE_WAIT:-60}))
    while true; do
        if curl --fail --silent --max-time 5 "$url" >/dev/null 2>&1; then
            ok log.service.ready "$url"
            return 0
        fi
        body="$(curl --silent --max-time 5 "$url" 2>/dev/null)" || true
        if only_away_folders "$body"; then
            ok log.service.away "$url"
            return 0
        fi
        if [[ "$SECONDS" -ge "$deadline" ]]; then break; fi
        sleep 1
    done
    if [[ -n "$body" ]]; then emit "      $body"; fi
    return 1
}

step_timers() {
    step step.timers
    run systemctl enable --now "${TIMERS[@]}" || die_t error.systemd
    if [[ "${A[options.start_scan]:-1}" == "1" ]]; then
        # The first cataloguing of a large library takes long, so it runs in the background.
        run systemctl start --no-block tryhackx-media-maintenance.service || warn log.scan.notStarted
    fi
    return 0
}

start_scan() {
    step step.scan
    run systemctl start --no-block tryhackx-media-maintenance.service || warn log.scan.notStarted
    return 0
}

same_text() {
    # same_text A B - the two files say the same, apart from the line with the date they were written.
    cmp -s <(grep -v -e '^# Wygenerowano: ' -e '^# Wygenerowane przez ' -e '^# Generated by ' "$1" 2>/dev/null) \
           <(grep -v -e '^# Wygenerowano: ' -e '^# Wygenerowane przez ' -e '^# Generated by ' "$2" 2>/dev/null)
}

refresh_file() {
    # refresh_file STAGED TARGET MODE - the new version of a file of ours. One edited by hand stays, with the new version beside it.
    if edited_by_hand "$2"; then
        if [[ "$DRY_RUN" -eq 0 ]]; then install -m "$3" "$1" "$SYS$2.new"; fi
        warn log.refresh.kept "$2" "$2.new"
        return 1
    fi
    if [[ -z "${ST[sums.count]:-}" && "$DRY_RUN" -eq 0 ]]; then note log.refresh.copy "$2" "$BACKUP_ROOT/$STAMP$2"; fi
    install_file "$1" "$2" "$3"
}

step_system_files_refresh() {
    # The files this installer generated follow the new version: only the ones with its marker, and see refresh_file.
    local site replace=() name changed=0
    step step.refresh
    make_plan
    render_sites
    for site in "$HTTP_SITE" "$HTTPS_SITE"; do
        [[ -f "$WORK_DIR/sites/$site.conf" ]] && is_ours "$SITES_AVAILABLE/$site.conf" || continue
        same_text "$WORK_DIR/sites/$site.conf" "$SYS$SITES_AVAILABLE/$site.conf" || replace+=("$site")
    done
    if [[ ${#replace[@]} -eq 0 ]]; then
        ok log.refresh.sitesSame
    else
        apache_snapshot
        for site in "${replace[@]}"; do
            if refresh_file "$WORK_DIR/sites/$site.conf" "$SITES_AVAILABLE/$site.conf" 0644; then changed=1; fi
        done
        if [[ "$changed" -eq 1 ]]; then
            apache_test || apache_refuse error.apache.syntax
            apache_reload || apache_refuse error.apache.reload
            achieved log.refresh.sites "${replace[*]}"
        fi
    fi
    if is_ours "$FAIL2BAN_JAIL"; then
        for name in filter jail; do
            req_new
            if [[ "$name" == "filter" ]]; then
                req source "$THX_ROOT/deploy/fail2ban/filter.d/tryhackx-media-auth.conf.example"
            else
                req source "$THX_ROOT/deploy/fail2ban/jail.d/tryhackx-media.conf.example"
            fi
            req output "$WORK_DIR/fail2ban-$name.conf"
            ask_helper debian-mark
        done
        changed=0
        if ! same_text "$WORK_DIR/fail2ban-filter.conf" "$SYS$FAIL2BAN_FILTER" \
            && refresh_file "$WORK_DIR/fail2ban-filter.conf" "$FAIL2BAN_FILTER" 0644; then changed=1; fi
        if ! same_text "$WORK_DIR/fail2ban-jail.conf" "$SYS$FAIL2BAN_JAIL" \
            && refresh_file "$WORK_DIR/fail2ban-jail.conf" "$FAIL2BAN_JAIL" 0644; then changed=1; fi
        if [[ "$changed" -eq 1 ]]; then run systemctl reload fail2ban || warn log.fail2ban.inactive; fi
    fi
    if is_ours "$RENEW_HOOK"; then
        req_new
        req output "$WORK_DIR/renew-hook.sh"
        ask_helper debian-renew-hook
        same_text "$WORK_DIR/renew-hook.sh" "$SYS$RENEW_HOOK" || refresh_file "$WORK_DIR/renew-hook.sh" "$RENEW_HOOK" 0755 || true
    fi
    return 0
}

step_remove_units() {
    local unit
    step step.remove.units
    run systemctl disable --now "${TIMERS[@]}" || true
    run systemctl disable --now tryhackx-media-maintenance.service tryhackx-media-digest.service "$SERVICE.service" || true
    for unit in "${UNITS[@]}"; do
        remove_file "$SYSTEMD_DIR/$unit"
    done
    run systemctl daemon-reload || true
    return 0
}

remove_tree() {
    # Only the directories this installation owns, by name - never a path that was typed or computed.
    local path="$1"
    case "$path" in
        "$PREFIX"|"$STATE_DIR"|"$LOG_DIR"|"$CACHE_DIR"|"$CONFIG_DIR"|"$ACME_WEBROOT"|"$DATABASE_COPIES") ;;
        *) die "remove_tree: $path" ;;
    esac
    if [[ ! -e "$SYS$path" ]]; then return 0; fi
    run rm -rf -- "$SYS$path"
}

step_remove_files() {
    step step.remove.files
    remove_tree "$PREFIX"
    remove_file "$COMMAND"
    remove_tree "$CACHE_DIR"
    remove_tree "$ACME_WEBROOT"
    if [[ "${A[uninstall.remove_data]:-0}" == "1" ]]; then
        remove_tree "$STATE_DIR"
        remove_tree "$LOG_DIR"
        # Copies of the files each run replaced; the copies of the database have an answer of their own.
        local old
        for old in "$SYS$BACKUP_ROOT"/*; do
            if [[ -e "$old" && "$old" != "$SYS$DATABASE_COPIES" ]]; then run rm -rf -- "$old"; fi
        done
        # The installer's own logs of earlier runs; this run's stays as the record of the uninstall.
        for old in "$SYS"/var/log/tryhackx-media-setup-*.log; do
            [[ -f "$old" && "$old" != "$LOG_FILE" ]] || continue
            run rm -f -- "$old"
        done
    fi
    if [[ "${A[uninstall.remove_copies]:-0}" == "1" ]]; then remove_tree "$DATABASE_COPIES"; fi
    if [[ -d "$SYS$BACKUP_ROOT" && "$DRY_RUN" -eq 0 ]]; then rmdir --ignore-fail-on-non-empty "$SYS$BACKUP_ROOT"; fi
    if [[ "${A[uninstall.remove_config]:-0}" == "1" ]]; then
        remove_tree "$CONFIG_DIR"
    elif [[ -f "$SYS$STATE_FILE" ]]; then
        # The configuration and the keys stay; the record of an installation that is gone does not.
        run rm -f -- "$SYS$STATE_FILE"
    fi
    return 0
}
