# shellcheck shell=bash
# Steps on the firewall and fail2ban, and the way back from a change of access that did not stand.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

FIREWALL_CHANGED=0
FIREWALL_REFUSED=""

step_firewall() {
    step step.firewall
    if [[ "${P[firewall.manage]:-0}" != "1" ]]; then
        # Not ours to set: nothing is added and nothing an earlier run added is taken away.
        if [[ "${A[access.mode]}" == "local" ]]; then
            ok log.firewall.local
        elif [[ "${E[ufw_active]:-0}" != "1" && -n "${E[foreign_firewall]:-}" ]]; then
            warn log.firewall.foreign "${E[foreign_firewall]}"
        else
            warn log.firewall.unmanaged
        fi
        return 0
    fi
    FIREWALL_CHANGED=1
    # Recorded before they are added, so that a resume or an uninstall knows them after a run that stops here.
    record_firewall_rules P ST
    add_firewall_rules P || die_t error.firewall "$FIREWALL_REFUSED"
    drop_firewall_rules ST P
    record_firewall_rules P
    if [[ "${P[firewall.enable]:-0}" == "1" ]]; then
        run ufw --force enable || die_t error.firewall "enable"
        FIREWALL_ENABLED_NOW=1
        state_put firewall.enabled_by_installer 1
    fi
    achieved log.firewall.ready
    return 0
}

add_firewall_rules() {
    # add_firewall_rules ARRAY - New rules go in before old ones go out (drop_firewall_rules), so SSH is never without its rule in between.
    local rule parts failed=0
    while IFS= read -r rule; do
        [[ -n "$rule" ]] || continue
        read -r -a parts <<< "$rule"
        run ufw "${parts[@]}" || { failed=1; FIREWALL_REFUSED="$rule"; }
    done < <(list_items "$1" firewall.rules)
    return "$failed"
}

rules_without() {
    # rules_without FROM KEEP - the rules of FROM that KEEP does not have, one per line.
    local rule keep
    keep=$'\n'"$(list_items "$2" firewall.rules)"$'\n'
    while IFS= read -r rule; do
        if [[ -n "$rule" && "$keep" != *$'\n'"$rule"$'\n'* ]]; then printf '%s\n' "$rule"; fi
    done < <(list_items "$1" firewall.rules)
    return 0
}

drop_firewall_rules() {
    # drop_firewall_rules FROM KEEP - see rules_without.
    local rule parts
    while IFS= read -r rule; do
        read -r -a parts <<< "$rule"
        run ufw delete "${parts[@]}" || true
    done < <(rules_without "$1" "$2")
    return 0
}

record_firewall_rules() {
    # record_firewall_rules ARRAY... - the rules held in the arrays into the state file now, each once.
    local source rule count=0 seen=$'\n' pairs=()
    for source in "$@"; do
        while IFS= read -r rule; do
            if [[ -z "$rule" || "$seen" == *$'\n'"$rule"$'\n'* ]]; then continue; fi
            seen+="$rule"$'\n'
            pairs+=("firewall.rules.$count" "$rule")
            count=$((count + 1))
        done < <(list_items "$source" firewall.rules)
    done
    state_put firewall.managed 1 firewall.rules.count "$count" "${pairs[@]}"
}

remove_firewall_rules() {
    # The rules an earlier run added, from its own record. With "keep-reach" the ones for SSH and the home network stay, or nobody gets back in.
    local keep="${1:-}" rule parts
    while IFS= read -r rule; do
        [[ -n "$rule" ]] || continue
        if [[ "$keep" == "keep-reach" && " $rule " == *" comment tryhackx-media-reach "* ]]; then
            note log.firewall.kept "$rule"
            continue
        fi
        read -r -a parts <<< "$rule"
        run ufw delete "${parts[@]}" || true
    done < <(list_items ST firewall.rules)
    return 0
}

step_remove_firewall() {
    step step.remove.firewall
    if ! have ufw && [[ "$DRY_RUN" -eq 0 ]]; then
        ok log.firewall.absent
        return 0
    fi
    if [[ "${ST[firewall.enabled_by_installer]:-0}" == "1" && "${A[uninstall.disable_firewall]:-0}" == "1" ]]; then
        # Back to the state before the installation: the firewall goes off, and every rule of ours with it.
        remove_firewall_rules
        run ufw disable || true
    elif [[ "${ST[firewall.enabled_by_installer]:-0}" == "1" ]]; then
        # ufw stays on: SSH and the home network keep the rules that let them in.
        remove_firewall_rules keep-reach
        warn log.firewall.stays
    else
        remove_firewall_rules
    fi
    return 0
}

access_rollback() {
    # A change of access that did not stand: the configuration, the certificate, Apache's files and the firewall as they were before it.
    if [[ "$DRY_RUN" -eq 1 ]]; then return 0; fi
    emit "  [!]  $(t log.access.rollback)"
    # First what apache_rollback does not restore itself: Apache is asked about all of it at once.
    restore_files "$CONFIG" "$ORIGIN_CERT" "$ORIGIN_KEY" "$SELF_CERT" "$SELF_KEY" "$RENEW_HOOK"
    refresh_migrate_config || true
    apache_rollback
    if [[ "$FIREWALL_CHANGED" -eq 1 ]]; then
        if [[ "$FIREWALL_ENABLED_NOW" -eq 1 ]]; then
            # It was off before this run. Left on, it would lose the rule for SSH next and shut its owner out.
            run ufw disable || true
        fi
        add_firewall_rules ST || true
        drop_firewall_rules P ST
        # The record follows the firewall back: it was written with the new rules a moment ago.
        record_firewall_rules ST
        state_put firewall.managed "${ST[firewall.managed]:-0}" \
            firewall.enabled_by_installer "${ST[firewall.enabled_by_installer]:-0}"
    fi
    return 0
}

step_fail2ban() {
    step step.fail2ban
    req_new
    req source "$THX_ROOT/deploy/fail2ban/filter.d/tryhackx-media-auth.conf.example"
    req output "$WORK_DIR/fail2ban-filter.conf"
    ask_helper debian-mark
    install_file "$WORK_DIR/fail2ban-filter.conf" "$FAIL2BAN_FILTER" 0644
    req_new
    req source "$THX_ROOT/deploy/fail2ban/jail.d/tryhackx-media.conf.example"
    req output "$WORK_DIR/fail2ban-jail.conf"
    ask_helper debian-mark
    install_file "$WORK_DIR/fail2ban-jail.conf" "$FAIL2BAN_JAIL" 0644
    # The jail reads Apache's error log of our host, which exists once Apache has started with it. A running fail2ban is reloaded, so it keeps its bans.
    run systemctl enable fail2ban || true
    if run systemctl "$(fail2ban_verb)" fail2ban; then
        if [[ "$DRY_RUN" -eq 0 ]] && ! fail2ban-client status tryhackx-media-auth >/dev/null 2>&1; then
            warn log.fail2ban.inactive
        else
            achieved log.fail2ban.ready
        fi
    else
        warn log.fail2ban.inactive
    fi
    return 0
}

step_fail2ban_off() {
    if [[ -e "$SYS$FAIL2BAN_JAIL" || -e "$SYS$FAIL2BAN_FILTER" ]]; then
        step step.fail2banOff
        remove_fail2ban
    else
        STEP_COUNT=$((STEP_COUNT - 1))
    fi
    return 0
}

remove_fail2ban() {
    local changed=0
    if [[ -e "$SYS$FAIL2BAN_JAIL" ]]; then remove_file "$FAIL2BAN_JAIL"; changed=1; fi
    if [[ -e "$SYS$FAIL2BAN_FILTER" ]]; then remove_file "$FAIL2BAN_FILTER"; changed=1; fi
    if [[ "$changed" -eq 1 ]] && have fail2ban-client; then run systemctl "$(fail2ban_verb)" fail2ban || true; fi
    return 0
}

fail2ban_verb() {
    # reload for a fail2ban that runs (its bans and other jails stay), restart to start one.
    if [[ "${E[fail2ban_active]:-0}" == "1" ]]; then printf 'reload'; else printf 'restart'; fi
}
