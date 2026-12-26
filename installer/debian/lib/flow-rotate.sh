# shellcheck shell=bash
# A new certificate of the home server without downtime: for a while the VPS trusts the old one and the new one.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

NEXT_CERT="$ORIGIN_DIR/origin-cert.next.pem"
NEXT_KEY="$ORIGIN_DIR/origin-key.next.pem"
PREVIOUS_CERT="$ORIGIN_DIR/origin-cert.previous.pem"
PREVIOUS_KEY="$ORIGIN_DIR/origin-key.previous.pem"

rotate_on_vps() {
    # rotate_on_vps OPTION QUESTION-KEY - one stage on the VPS, over SSH or by the person's hand.
    local option="$1" question="$2"
    if [[ "${A[vps.run]}" == "ssh" ]]; then
        vps_send || return 1
        vps_execute "$option" || return 1
        return 0
    fi
    vps_manual "$option"
    if [[ "$DRY_RUN" -eq 1 ]]; then return 0; fi
    ui_yesno "$(t rotate.title)" "$(t "$question")" no
}

rotate_restore_home() {
    # Back to the certificate the VPS has trusted all along.
    if [[ "$DRY_RUN" -eq 1 ]]; then return 0; fi
    if [[ -s "$SYS$PREVIOUS_CERT" && -s "$SYS$PREVIOUS_KEY" ]]; then
        cp -p "$SYS$PREVIOUS_CERT" "$SYS$ORIGIN_CERT"
        cp -p "$SYS$PREVIOUS_KEY" "$SYS$ORIGIN_KEY"
        apache_back_up || warn log.apache.down
        warn rotate.restored
    fi
    return 0
}

public_status() {
    # The site as the world sees it - through the VPS, whatever the home network's own DNS says.
    local host="${A[access.host_name]}" address="${A[access.vps_addresses.0]}" attempt code="000"
    for attempt in 1 2 3 4 5 6; do
        code="$(http_status --resolve "$host:443:$address" "https://$host/")"
        if [[ "$code" == "200" ]]; then break; fi
        if [[ "$attempt" -lt 6 ]]; then sleep 5; fi
    done
    printf '%s' "$code"
}

step_rotate_new() {
    step step.rotate.new
    make_certificate origin "" "$NEXT_CERT" "$NEXT_KEY"
    write_bundle "$NEXT_CERT"
}

step_rotate_trust_both() {
    step step.rotate.both
    if [[ "${A[vps.run]}" == "ssh" ]]; then
        vps_prepare
        vps_confirm_host_key
    fi
    rotate_on_vps --rotate-start rotate.confirm.start || die_t error.rotate.start
}

step_rotate_switch() {
    local code
    step step.rotate.switch
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) mv $NEXT_CERT $ORIGIN_CERT ; mv $NEXT_KEY $ORIGIN_KEY"
        emit "    (dry-run) apache2ctl configtest"
        emit "    (dry-run) systemctl reload apache2"
        emit "    (dry-run) curl --resolve ${A[access.host_name]}:443:${A[access.vps_addresses.0]:-VPS} https://${A[access.host_name]}/"
        return 0
    fi
    cp -p "$SYS$ORIGIN_CERT" "$SYS$PREVIOUS_CERT"
    cp -p "$SYS$ORIGIN_KEY" "$SYS$PREVIOUS_KEY"
    chmod 0600 "$SYS$PREVIOUS_KEY"
    emit "    \$ mv $NEXT_CERT $ORIGIN_CERT ; mv $NEXT_KEY $ORIGIN_KEY"
    cp -p "$SYS$NEXT_CERT" "$SYS$ORIGIN_CERT"
    cp -p "$SYS$NEXT_KEY" "$SYS$ORIGIN_KEY"
    chmod 0600 "$SYS$ORIGIN_KEY"
    if ! apache_test; then
        rotate_restore_home
        die_t error.apache.syntax
    fi
    if ! run systemctl reload apache2; then
        rotate_restore_home
        die_t error.apache.reload
    fi
    code="$(public_status)"
    if [[ "$code" != "200" ]]; then
        rotate_restore_home
        die_t error.rotate.public "${A[access.host_name]}" "$code"
    fi
    ok rotate.switched "${A[access.host_name]}"
    return 0
}

step_rotate_trust_new() {
    step step.rotate.finish
    if rotate_on_vps --rotate-finish rotate.confirm.finish; then
        if [[ "$DRY_RUN" -eq 0 ]]; then
            rm -f "$SYS$PREVIOUS_CERT" "$SYS$PREVIOUS_KEY" "$SYS$NEXT_CERT" "$SYS$NEXT_KEY"
        fi
        ok rotate.done
    else
        # The site works: the VPS still trusts both. Only the tidying-up is left.
        warn rotate.unfinished
    fi
    return 0
}

flow_rotate() {
    FLOW="rotate"
    begin_maintenance
    load_installation
    if [[ "${A[access.mode]}" != "vps" ]]; then die_t error.notVps; fi
    if [[ "$DRY_RUN" -eq 0 && ! -s "$SYS$ORIGIN_CERT" ]]; then die_t error.rotate.noCertificate "$ORIGIN_CERT"; fi
    if [[ "$UNATTENDED" -eq 1 ]]; then
        merge_file_answers vps
        if [[ "${A[vps.run]:-manual}" != "ssh" ]]; then die_t error.rotate.unattended; fi
    else
        ui_yesno "$(t rotate.title)" "$(t rotate.text)" yes || abort_unchanged
        ask_vps_run || abort_unchanged
    fi
    make_plan
    report_problems || stop_for_problems
    report_warnings
    FAILURE_HOOK="rotate_rollback_bundle"
    run_steps step_rotate_new step_rotate_trust_both step_rotate_switch step_rotate_trust_new
    FAILURE_HOOK=""
    finish
}

rotate_rollback_bundle() {
    # A rotation that did not finish: the VPS bundle goes back to the certificate the home server serves now, or a later vps-setup.sh would pin one nobody uses.
    if [[ "$DRY_RUN" -eq 1 || ! -s "$SYS$ORIGIN_CERT" ]]; then return 0; fi
    write_bundle "$ORIGIN_CERT" || true
    note log.rotate.bundleBack "$BUNDLE_DIR"
}
