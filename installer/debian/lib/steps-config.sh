# shellcheck shell=bash
# Steps on the private configuration, the folders in it and the first account.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

service_port() {
    printf '%s' "${A[options.service_port]:-8765}"
}

state_put() {
    # state_put KEY VALUE [KEY VALUE...] - noted in the state file right away, so that a later failure or an uninstall still knows it.
    if [[ "$DRY_RUN" -eq 1 ]]; then return 0; fi
    req_new
    req state_file "$SYS$STATE_FILE"
    while [[ $# -ge 2 ]]; do
        req "update.$1" "$2"
        shift 2
    done
    ask_helper debian-state
    chown root:root "$SYS$STATE_FILE"
    chmod 0600 "$SYS$STATE_FILE"
    return 0
}

as_service() {
    # A command of the application, as the account of the service, from a directory that account can stand in.
    (
        cd "$SYS/" 2>/dev/null || cd /
        run runuser -u "$SERVICE_USER" -- "$@"
    )
}

assign_root_ids() {
    # Readable identifiers for new folders; a folder that is already known keeps its own.
    local count position
    req_new
    req case_sensitive 1
    count="${A[folders.count]:-0}"
    req folders.count "$count"
    for ((position = 0; position < count; position++)); do
        req "folders.$position.path" "${A[folders.$position.path]}"
        req "folders.$position.kind" "${A[folders.$position.kind]}"
        req "folders.$position.id" "${A[folders.$position.id]:-}"
    done
    count="${EXISTING_ROOTS[count]:-0}"
    req existing.count "$count"
    for ((position = 0; position < count; position++)); do
        req "existing.$position.id" "${EXISTING_ROOTS[$position.id]}"
        req "existing.$position.path" "${EXISTING_ROOTS[$position.path]}"
    done
    # Libraries removed in earlier runs stay in the catalogue, switched off. When the service cannot list them, root asks the database.
    if [[ "${RECORDED[count]:-0}" -eq 0 && "$DRY_RUN" -eq 0 && -n "${DB_CLIENT:-}" && "${A[database.name]:-}" =~ ^[A-Za-z0-9_]{1,64}$ ]] \
        && [[ "$(db_count "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = '${A[database.name]}' AND table_name = 'media_roots'")" == "1" ]]; then
        local listed slug place
        count=0
        if listed="$(db_root --raw -e "SELECT slug, filesystem_path FROM \`${A[database.name]}\`.media_roots" 2>/dev/null)"; then
            while IFS=$'\t' read -r slug place; do
                [[ "$slug" =~ ^[A-Za-z0-9_-]{1,32}$ ]] || continue
                RECORDED[$count.id]="$slug"
                RECORDED[$count.path]="${place%$'\r'}"
                count=$((count + 1))
            done <<< "$listed"
            RECORDED[count]="$count"
        else
            warn log.roots.catalogUnknown
        fi
    fi
    count="${RECORDED[count]:-0}"
    req recorded.count "$count"
    for ((position = 0; position < count; position++)); do
        req "recorded.$position.id" "${RECORDED[$position.id]}"
        req "recorded.$position.path" "${RECORDED[$position.path]:-}"
    done
    ask_helper assign-ids
    count="${R[roots.count]:-0}"
    for ((position = 0; position < count; position++)); do
        A[folders.$position.id]="${R[roots.$position.id]}"
    done
    return 0
}

step_config() {
    local arguments position count password status
    step step.config
    make_dir "$CONFIG_DIR" 0750 "root:$SERVICE_GROUP"
    if [[ -f "$SYS$CONFIG" ]]; then
        # An earlier attempt got this far. Its file holds the password of the accounts, so it stays; the folders follow the answers given now.
        ok log.config.kept "$CONFIG"
        apply_roots_config
    else
        # -B: no __pycache__ left by root in the unpacked package.
        arguments=(-B "$INSTALL_PY" --config-only --non-interactive --config "$SYS$CONFIG" --port "$(service_port)"
            --db-name "${A[database.name]}" --db-user "${A[database.user]}" --ffmpeg-path ffmpeg)
        count="${A[folders.count]:-0}"
        for ((position = 0; position < count; position++)); do
            arguments+=(--root "${A[folders.$position.id]}=${A[folders.$position.path]}")
        done
        if [[ -n "${P[config.base_url]:-}" ]]; then arguments+=(--base-url "${P[config.base_url]}"); fi
        if [[ -n "${P[config.proxy_trusted]:-}" ]]; then arguments+=(--proxy-trusted "${P[config.proxy_trusted]}"); fi
        if [[ "${A[options.title_lookup]:-1}" == "0" ]]; then arguments+=(--no-title-lookup); fi
        if [[ "$DRY_RUN" -eq 1 ]]; then
            emit "    (dry-run) MEDIA_SERVER_DB_PASSWORD=******** $(quote_command "$PYTHON" "${arguments[@]}")"
        else
            # The password of the application's account: made here, handed to install.py in its environment and kept only in the private configuration.
            req_new
            ask_helper debian-password
            password="${R[password]}"
            add_secret "$password"
            emit "    \$ MEDIA_SERVER_DB_PASSWORD=******** $(quote_command "$PYTHON" "${arguments[@]}")"
            local runtime_was=0
            if [[ -e "$THX_ROOT/runtime" ]]; then runtime_was=1; fi
            set +e
            MEDIA_SERVER_DB_PASSWORD="$password" PYTHONIOENCODING=utf-8 "$PYTHON" "${arguments[@]}" 2>&1 | log_stream
            status=${PIPESTATUS[0]}
            set -e
            password=""
            # install.py makes its default cache folders in the unpacked package, owned by root; the empty ones made just now go.
            if [[ "$runtime_was" -eq 0 && -d "$THX_ROOT/runtime" ]]; then
                rmdir "$THX_ROOT/runtime/thumbnails" "$THX_ROOT/runtime/subtitles" "$THX_ROOT/runtime" 2>/dev/null || true
            fi
            [[ "$status" -eq 0 && -f "$SYS$CONFIG" ]] || die_t error.config.create "$CONFIG"
        fi
    fi
    # install.py writes the file for root alone; the service and the bridge run as www-data.
    run chown "root:$SERVICE_GROUP" "$SYS$CONFIG" || die_t error.config.owner "$CONFIG"
    run chmod 0640 "$SYS$CONFIG" || die_t error.config.owner "$CONFIG"
    # From here on a failed run is an unfinished installation, and says so to the next run.
    state_put install_completed 0
    apply_access_config
    refresh_migrate_config
}

apply_access_config() {
    # The three keys the bridge reads about how it is reached; the rest of the file stays as it was.
    if [[ ! -f "$SYS$CONFIG" ]]; then
        emit "    (dry-run) config.local.toml: [app] base_url=${P[config.base_url]:-/} [proxy] trusted=${P[config.proxy_trusted]:--} [session] require_https=${P[config.require_https]:-1}"
        return 0
    fi
    req_new
    req config "$SYS$CONFIG"
    req project_root "$THX_ROOT"
    req base_url "${P[config.base_url]:-}"
    req proxy_trusted "${P[config.proxy_trusted]:-}"
    req require_https "${P[config.require_https]:-1}"
    req dry_run "$DRY_RUN"
    ask_helper config-access
    report_config_change
}

report_config_change() {
    local change
    if [[ "${R[changed]:-0}" != "1" ]]; then
        ok log.config.unchanged
        return 0
    fi
    while IFS= read -r change; do
        if [[ "$DRY_RUN" -eq 1 ]]; then emit "    (dry-run) config.local.toml: $change"; else emit "    config.local.toml: $change"; fi
    done < <(list_items R changes)
    if [[ -n "${R[backup]:-}" ]]; then note log.config.backup "${R[backup]}"; fi
    return 0
}

folders_rollback() {
    # The service did not come back with the new folders: the old list again, or every later release would be undone because of them.
    if [[ "$DRY_RUN" -eq 1 ]]; then return 0; fi
    emit "  [!]  $(t log.folders.rollback)"
    restore_files "$CONFIG"
    refresh_migrate_config || true
    run systemctl restart "$SERVICE.service" || true
}

step_config_roots() {
    step step.configRoots
    remember_file "$CONFIG"
    apply_roots_config
    refresh_migrate_config
    ensure_migration_account
}

apply_roots_config() {
    # The [roots.*] tables become exactly the folders of the answers; nothing else in the file moves.
    local position count
    req_new
    req config "$SYS$CONFIG"
    req project_root "$THX_ROOT"
    req dry_run "$DRY_RUN"
    count="${A[folders.count]:-0}"
    req roots.count "$count"
    for ((position = 0; position < count; position++)); do
        req "roots.$position.id" "${A[folders.$position.id]}"
        req "roots.$position.path" "${A[folders.$position.path]}"
    done
    if [[ "$FLOW" == "install" ]]; then req title_lookup "${A[options.title_lookup]:-1}"; fi
    ask_helper config-roots
    report_config_change
}

step_config_access() {
    step step.configAccess
    # Kept until the new shape stands: see access_rollback.
    remember_file "$CONFIG"
    apply_access_config
    refresh_migrate_config
    ensure_migration_account
}

step_roots() {
    local arguments position count
    step step.roots
    arguments=("$VENV_PYTHON" -m media_server --config "$CONFIG" roots sync --disable-unconfigured)
    count="${A[folders.count]:-0}"
    for ((position = 0; position < count; position++)); do
        # One folder that is not there would have the whole command refused.
        [[ -d "$SYS${A[folders.$position.path]}" ]] || continue
        arguments+=(--kind "${A[folders.$position.id]}=${A[folders.$position.kind]}")
    done
    as_service "${arguments[@]}" || die_t error.roots
}

step_admin() {
    local username="${A[admin.username]}" arguments status again=0
    step step.admin
    # Made by a run of this same installation that stopped later: what counts is the password given now.
    if [[ -n "$username" && "${ST[admin]:-}" == "$username" && "$FLOW" == "install" ]]; then
        if [[ -z "$ADMIN_PASSWORD" ]]; then ok log.admin.exists "$username"; return 0; fi
        again=1
    fi
    # The account is there, and stays with its own password: from a kept database, or from a run that stopped before recording it.
    if [[ "$DRY_RUN" -eq 0 && "$again" -eq 0 && "$FLOW" == "install" && "$username" =~ ^[A-Za-z0-9._-]{3,32}$
          && "${A[database.name]:-}" =~ ^[A-Za-z0-9_]{1,64}$ ]]; then
        local taken
        taken="$(db_count "SELECT COUNT(*) FROM \`${A[database.name]}\`.users WHERE username = '$username'")"
        if [[ "${taken:-0}" -gt 0 ]]; then
            warn log.admin.kept "$username"
            state_put admin "$username"
            return 0
        fi
    fi
    arguments=(runuser -u "$SERVICE_USER" -- "$VENV_PYTHON" -m media_server --config "$CONFIG")
    if [[ "$again" -eq 1 ]]; then
        arguments+=(account-password --username "$username" --password-stdin)
    else
        arguments+=(account-create --username "$username" --role "${A[admin.role]:-super_admin}" --password-stdin)
        if [[ -n "${A[admin.email]:-}" ]]; then arguments+=(--email "${A[admin.email]}"); fi
    fi
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) $(quote_command "${arguments[@]}")   <<< $(t log.stdin.adminPassword)"
        return 0
    fi
    emit "    \$ $(quote_command "${arguments[@]}")   <<< $(t log.stdin.adminPassword)"
    set +e
    printf '%s\n' "$ADMIN_PASSWORD" | (cd "$SYS/" 2>/dev/null || cd /; "${arguments[@]}") 2>&1 | log_stream
    status=${PIPESTATUS[1]}
    set -e
    [[ "$status" -eq 0 ]] || die_t error.admin "$username"
    if [[ "$again" -eq 1 ]]; then ok log.admin.password "$username"; return 0; fi
    # The record names the first account; one added later must not take its place.
    if [[ "$FLOW" == "install" ]]; then
        ADMIN_CREATED_NOW="$username"
        state_put admin "$username"
    fi
    ok log.admin.created "$username"
}
