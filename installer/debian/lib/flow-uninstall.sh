# shellcheck shell=bash
# The uninstall: what is removed, what stays, and in what order.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

installation_traces() {
    # Anything an earlier run left, even one that stopped before writing the configuration.
    local unit site
    [[ -e "$SYS$CONFIG_DIR" || -e "$SYS$PREFIX" || -e "$SYS$STATE_DIR" ]] && return 0
    for unit in "${UNITS[@]}"; do
        [[ -e "$SYS$SYSTEMD_DIR/$unit" ]] && return 0
    done
    for site in "$SITES_AVAILABLE/$HTTP_SITE.conf" "$SITES_AVAILABLE/$HTTPS_SITE.conf" "$QUIET_CONF" "$FAIL2BAN_JAIL" "$FAIL2BAN_FILTER"; do
        is_ours "$site" && return 0
    done
    return 1
}

uninstall_summary() {
    local stays=() there=() folder copies
    copies="$(database_copies)"
    t uninstall.summary.units "${UNITS[*]}"
    printf '\n'
    t uninstall.summary.apache "$SITES_AVAILABLE/$HTTP_SITE.conf, $SITES_AVAILABLE/$HTTPS_SITE.conf"
    printf '\n'
    if [[ "${ST[firewall.rules.count]:-0}" -gt 0 ]]; then t uninstall.summary.firewall "${ST[firewall.rules.count]}"; printf '\n'; fi
    if [[ "${ST[firewall.enabled_by_installer]:-0}" == "1" ]]; then
        # What happens to the firewall itself, said in so many words.
        if [[ "${A[uninstall.disable_firewall]:-0}" == "1" ]]; then t uninstall.summary.firewallOff; else t uninstall.summary.firewallStays; fi
        printf '\n'
    fi
    t uninstall.summary.release "$PREFIX"
    printf '\n'
    if [[ "${A[uninstall.remove_data]:-0}" == "1" ]]; then t uninstall.summary.data "$STATE_DIR" "$LOG_DIR" "$BACKUP_ROOT"; printf '\n'; fi
    if [[ "${A[uninstall.remove_config]:-0}" == "1" ]]; then t uninstall.summary.config "$CONFIG_DIR"; printf '\n'; fi
    if [[ "${A[uninstall.remove_copies]:-0}" == "1" && "$copies" -gt 0 ]]; then t uninstall.summary.copies "$copies" "$DATABASE_COPIES"; printf '\n'; fi
    if [[ "${A[uninstall.drop_database]:-0}" == "1" ]]; then
        t uninstall.summary.database "${A[database.name]}"
    elif [[ -n "${A[database.name]:-}" ]] && ! database_is_ours; then
        t uninstall.summary.databaseForeign "${A[database.name]}" "${A[database.name]}"
    else
        t uninstall.summary.databaseKept "${A[database.name]}" "${A[database.user]}" "${A[database.user]}_ddl"
    fi
    printf '\n'
    t uninstall.summary.kept
    printf '\n'
    if [[ "${A[uninstall.remove_data]:-0}" != "1" ]]; then stays+=("$STATE_DIR" "$LOG_DIR" "$BACKUP_ROOT"); fi
    if [[ "${A[uninstall.remove_config]:-0}" != "1" ]]; then stays+=("$CONFIG_DIR"); fi
    for folder in "${stays[@]}"; do
        if [[ -e "$SYS$folder" ]]; then there+=("$folder"); fi
    done
    if [[ "${#there[@]}" -gt 0 ]]; then t uninstall.summary.folders "$(IFS=,; printf '%s' "${there[*]}" | sed 's/,/, /g')"; printf '\n'; fi
    if [[ "${A[uninstall.remove_copies]:-0}" != "1" && "$copies" -gt 0 ]]; then t uninstall.summary.copiesStay "$copies" "$DATABASE_COPIES"; printf '\n'; fi
    # What lives outside this machine, or outside what an uninstall may touch.
    if [[ "${A[access.mode]:-}" == "vps" ]]; then t uninstall.summary.vps; printf '\n'; fi
    if [[ "${A[access.mode]:-}" == "direct" && "${A[access.certificate]:-}" == "letsencrypt" && -n "${A[access.host_name]:-}" ]]; then
        t uninstall.summary.letsencrypt "${A[access.host_name]}" "${A[access.host_name]}"
        printf '\n'
    fi
    return 0
}

flow_uninstall() {
    local steps text line
    FLOW="uninstall"
    preflight || { emit ""; say preflight.failed; QUIET_EXIT=1; exit 2; }
    if [[ "${E[existing]}" -eq 1 ]]; then
        load_installation
    elif ! installation_traces; then
        # Nothing of ours on this machine: no questions about things that are not there.
        emit ""
        say uninstall.nothing
        exit 0
    else
        answers_defaults
        # Without the configuration only the record of the installation knows what the database is called.
        A[database.name]="${ST[database.name]:-}"
        A[database.user]="${ST[database.user]:-}"
    fi
    if [[ "$UNATTENDED" -eq 1 ]]; then
        merge_file_answers uninstall
        if [[ "${A[uninstall.drop_database]:-0}" == "1" ]]; then
            if [[ -z "${A[database.name]}" ]]; then stop_t error.uninstall.unknownDatabase; fi
            if ! database_is_ours; then stop_t uninstall.summary.databaseForeign "${A[database.name]}" "${A[database.name]}"; fi
        fi
    else
        wizard_uninstall || abort_unchanged
    fi
    if [[ "${A[uninstall.drop_database]:-0}" == "1" && "${A[uninstall.confirm_database]:-}" != "${A[database.name]}" ]]; then
        die_t error.uninstall.confirm "${A[database.name]}"
    fi
    text="$(uninstall_summary)"
    emit ""
    say uninstall.summary.title
    while IFS= read -r line; do
        if [[ -n "$line" ]]; then emit "  * $line"; fi
    done <<< "$text"
    if [[ "$UNATTENDED" -eq 0 ]]; then
        ui_yesno "$(t uninstall.summary.title)" "$text"$'\n\n'"$(t uninstall.confirm)" no || abort_unchanged
    fi
    steps=(step_remove_units step_remove_apache step_remove_firewall step_fail2ban_off)
    if [[ "${A[uninstall.drop_database]:-0}" == "1" ]]; then steps+=(step_remove_database); fi
    steps+=(step_remove_files)
    run_steps "${steps[@]}"
    emit ""
    if [[ "$DRY_RUN" -eq 1 ]]; then say finish.dry; else say finish.uninstall; fi
    if [[ "${ST[packages_installed.count]:-0}" -gt 0 ]]; then
        say uninstall.packages "$(list_items ST packages_installed | tr '\n' ' ')"
    fi
    if [[ "${ST[access.certificate]:-}" == "letsencrypt" && -n "${ST[access.host_name]:-}" ]]; then
        say uninstall.letsencrypt "${ST[access.host_name]}"
    fi
    return 0
}
