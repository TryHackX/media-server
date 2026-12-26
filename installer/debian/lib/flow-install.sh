# shellcheck shell=bash
# The first installation, also one that did not reach its end.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

installation_unfinished() {
    # The run that made the configuration never reached its end, or an uninstall kept it. Both are finished with what is kept.
    [[ "${E[existing]}" -eq 1 ]] || return 1
    [[ "${ST[install_completed]:-}" == "0" ]] && return 0
    [[ "${E[has_state]:-0}" -eq 0 && "${E[has_release]:-0}" -eq 0 ]]
}

flow_install() {
    local steps kept_database="" kept_user="" kept_port=0
    FLOW="install"
    if [[ "${E[existing]}" -eq 1 ]] && ! installation_unfinished; then stop_t error.alreadyInstalled "$CONFIG"; fi
    preflight || { emit ""; say preflight.failed; QUIET_EXIT=1; exit 2; }
    if installation_unfinished; then
        emit ""
        if [[ "${E[has_state]:-0}" -eq 1 ]]; then say install.resume; else say install.reuse "$CONFIG"; fi
    fi
    if [[ "$UNATTENDED" -eq 1 ]]; then
        load_admin_password
    else
        answers_defaults
        require_consent_for_system
    fi
    if installation_unfinished; then
        # The folders and the database of the first attempt are in the configuration it wrote.
        req_new
        req config "$SYS$CONFIG"
        ask_helper debian-installed
        take summary.roots EXISTING_ROOTS
        kept_database="${R[summary.database.name]:-}"
        kept_user="${R[summary.database.user]:-}"
        kept_port="${R[summary.server_port]:-0}"
        if [[ "$UNATTENDED" -eq 0 ]]; then offer_existing_folders; fi
    fi
    if [[ "$UNATTENDED" -eq 0 ]]; then wizard_install || abort_unchanged; fi
    if installation_unfinished; then
        # Whatever is typed now, the database and its account stay the ones of that attempt.
        A[database.name]="${kept_database:-${A[database.name]}}"
        A[database.user]="${kept_user:-${A[database.user]}}"
        A[options.service_port]="$kept_port"
    fi
    make_plan
    if [[ "$UNATTENDED" -eq 1 ]]; then require_consent_for_system; fi
    while ! report_problems; do
        if [[ "$UNATTENDED" -eq 1 ]]; then stop_for_problems; fi
        # Back to the page it is about, with everything that was typed.
        wizard_install "$(problem_page)" || abort_unchanged
        EXTRA_PROBLEMS=()
        make_plan
    done
    assign_root_ids
    confirm_summary || abort_unchanged

    steps=(step_packages step_modules step_config step_database step_release step_units step_roots step_admin)
    if [[ "${P[certificate.kind]:-none}" != "none" ]]; then steps+=(step_certificate); fi
    steps+=(step_firewall step_apache)
    if [[ "${P[fail2ban]:-0}" == "1" ]]; then steps+=(step_fail2ban); fi
    steps+=(step_timers)
    if [[ "${A[access.mode]}" == "vps" ]]; then steps+=(step_bundle); fi
    steps+=(step_state step_verify)
    if [[ "${A[access.mode]}" == "vps" ]]; then steps+=(step_vps); fi
    run_steps "${steps[@]}"
    finish
}
