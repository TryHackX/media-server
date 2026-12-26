# shellcheck shell=bash
# Steps for a VPS in front: the bundle and what is sent over SSH.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

VPS_HOST=""
VPS_TARGET=""
# The VPS was to be set up over SSH and is not ready: the run says so instead of "Done".
VPS_PENDING=0
SSH_OPTIONS=()
SCP_OPTIONS=()

write_bundle() {
    # write_bundle CERTIFICATE - the folder for the VPS, built around the given certificate.
    local certificate="$1" position count end
    if [[ ! -s "$SYS$certificate" ]]; then
        # A dry run of a fresh installation: there is no certificate to read yet.
        emit "    (dry-run) $(t log.bundle.files "$BUNDLE_DIR" "vps-setup.sh, VPS-GUIDE.pl.md, VPS-GUIDE.md, $HTTP_SITE.conf, $HTTPS_SITE.conf, origin.crt, maintenance.html")"
        return 0
    fi
    end="$(certificate_end_date "$certificate")"
    req_new
    req template_dir "$THX_INSTALLER/templates/vps"
    req output_dir "$SYS$BUNDLE_DIR"
    req bundle_dir "$BUNDLE_DIR"
    req host_name "${A[access.host_name]}"
    req home_address "${A[access.home_address]}"
    req lan_address "${E[lan_address]:-}"
    req certificate "$SYS$certificate"
    req certificate_not_after "$end"
    req generated "$(date +%Y-%m-%d)"
    req platform debian
    req acme_email "${A[access.acme_email]:-}"
    req acme_agree "${A[access.acme_agree_tos]:-0}"
    # Managed and narrow: ours, and no rule of somebody else's letting anybody reach 443.
    if [[ "${P[firewall.manage]:-0}" == "1" && "${E[ufw_open_443]:-0}" != "1" ]]; then
        req firewall_managed 1
    else
        req firewall_managed 0
    fi
    req dry_run "$DRY_RUN"
    count="${A[access.vps_addresses.count]:-0}"
    req vps_addresses.count "$count"
    for ((position = 0; position < count; position++)); do
        req "vps_addresses.$position" "${A[access.vps_addresses.$position]}"
    done
    if [[ "$DRY_RUN" -eq 0 ]]; then
        mkdir -p "$SYS$BUNDLE_DIR"
        chmod 0700 "$SYS$BUNDLE_DIR"
    fi
    ask_helper vps-bundle
    CERTIFICATE_FINGERPRINT="${R[fingerprint]:-}"
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) $(t log.bundle.files "$BUNDLE_DIR" "$(list_items R files | tr '\n' ' ')")"
    else
        emit "    $(t log.bundle.files "$BUNDLE_DIR" "$(list_items R files | tr '\n' ' ')")"
        chown -R root:root "$SYS$BUNDLE_DIR"
        BUNDLE_WRITTEN=1
    fi
    return 0
}

step_bundle() {
    step step.bundle
    write_bundle "$ORIGIN_CERT"
}

step_bundle_refresh() {
    # Behind a VPS: the bundle is built again from the new templates. When what the VPS runs changed, and not a comment in it, it says so.
    local before="$WORK_DIR/bundle-before" name changed=0
    if [[ "${A[access.mode]}" != "vps" ]]; then return 0; fi
    step step.bundleRefresh
    if [[ "$DRY_RUN" -eq 1 || ! -s "$SYS$ORIGIN_CERT" ]]; then
        write_bundle "$ORIGIN_CERT"
        return 0
    fi
    mkdir -p "$before"
    for name in "$HTTP_SITE.conf" "$HTTPS_SITE.conf" maintenance.html vps-setup.sh; do
        if [[ -f "$SYS$BUNDLE_DIR/$name" ]]; then cp -p "$SYS$BUNDLE_DIR/$name" "$before/$name"; fi
    done
    write_bundle "$ORIGIN_CERT"
    for name in "$HTTP_SITE.conf" "$HTTPS_SITE.conf" maintenance.html vps-setup.sh; do
        cmp -s <(grep -v '^[[:space:]]*#' "$before/$name" 2>/dev/null) <(grep -v '^[[:space:]]*#' "$SYS$BUNDLE_DIR/$name" 2>/dev/null) || changed=1
    done
    if [[ "$changed" -eq 1 ]]; then warn log.refresh.bundleChanged "$BUNDLE_DIR"; else ok log.refresh.bundleSame; fi
    return 0
}

vps_prepare() {
    # Who to talk to, and the options every ssh/scp call of this run shares.
    local user="${A[vps.ssh_user]:-root}" port="${A[vps.ssh_port]:-22}" identity="${A[vps.ssh_identity_file]:-}"
    VPS_HOST="${A[vps.ssh_host]:-}"
    if [[ -z "$VPS_HOST" ]]; then VPS_HOST="${A[access.vps_addresses.0]:-}"; fi
    [[ -n "$VPS_HOST" ]] || die_t error.vps.noHost
    VPS_TARGET="$user@$VPS_HOST"
    # Only the ED25519 key confirmed below is trusted, not whatever a first connection happens to meet.
    local options=(-o "UserKnownHostsFile=$SYS$KNOWN_HOSTS" -o GlobalKnownHostsFile=/dev/null -o StrictHostKeyChecking=yes
        -o HostKeyAlgorithms=ssh-ed25519 -o ConnectTimeout=15)
    if [[ -n "$identity" ]]; then
        options+=(-i "$SYS$identity")
        # A person can be asked for the passphrase of the key; a run without one must not wait for it.
        if [[ "$UNATTENDED" -eq 1 ]]; then options+=(-o BatchMode=yes); fi
    fi
    SSH_OPTIONS=("${options[@]}" -p "$port")
    SCP_OPTIONS=("${options[@]}" -P "$port")
    return 0
}

vps_confirm_host_key() {
    # The key of the VPS is confirmed by the person, or matches the fingerprint in the answers file, before anything is sent there.
    local port="${A[vps.ssh_port]:-22}" scanned="$WORK_DIR/vps-hostkey" fingerprints wanted="${A[vps.ssh_host_fingerprint]:-}"
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) ssh-keyscan -p $port $VPS_HOST   # $(t log.vps.hostKey)"
        return 0
    fi
    # The entry for this host on this port only: one kept from port 22 says nothing about another port.
    local entry="$VPS_HOST"
    if [[ "$port" != "22" ]]; then entry="[$VPS_HOST]:$port"; fi
    if [[ -s "$SYS$KNOWN_HOSTS" ]] && ssh-keygen -F "$entry" -f "$SYS$KNOWN_HOSTS" >/dev/null 2>&1; then
        ok log.vps.known "$VPS_HOST"
        return 0
    fi
    # One key type: with every type scanned, a confirmed ED25519 key would let in an RSA key from someone in between.
    ssh-keyscan -T 15 -p "$port" -t ed25519 "$VPS_HOST" > "$scanned" 2>/dev/null || true
    if [[ ! -s "$scanned" ]]; then
        if ssh-keyscan -T 15 -p "$port" "$VPS_HOST" 2>/dev/null | grep -q .; then
            die_t error.vps.noEd25519 "$VPS_HOST"
        fi
        die_t error.vps.unreachable "$VPS_HOST" "$port"
    fi
    # "256 SHA256:... host (ED25519)" -> "SHA256:... (ED25519)"
    fingerprints="$(ssh-keygen -lf "$scanned" 2>/dev/null | awk '{ print $2 " " $NF }' | tr '\n' ' ')"
    [[ -n "$fingerprints" ]] || die_t error.vps.unreachable "$VPS_HOST" "$port"
    if [[ -n "$wanted" ]]; then
        [[ " $fingerprints" == *" $wanted "* ]] || die_t error.vps.fingerprint "$VPS_HOST" "$fingerprints"
    elif [[ "$UNATTENDED" -eq 1 ]]; then
        die_t error.vps.fingerprintNeeded "$VPS_HOST" "$fingerprints"
    elif ! ui_yesno "$(t vps.hostKey.title)" "$(t vps.hostKey.text "$VPS_HOST" "$fingerprints")" no; then
        die_t error.vps.refused
    fi
    make_dir "$CONFIG_DIR" 0750 "root:$SERVICE_GROUP"
    cat "$scanned" >> "$SYS$KNOWN_HOSTS"
    chmod 0600 "$SYS$KNOWN_HOSTS"
    return 0
}

vps_destination() {
    # user@host:path for scp; an IPv6 address needs brackets there.
    if [[ "$VPS_HOST" == *:* ]]; then
        printf '%s@[%s]:%s' "${VPS_TARGET%@*}" "$VPS_HOST" "$1"
    else
        printf '%s:%s' "$VPS_TARGET" "$1"
    fi
}

vps_send() {
    run_tty scp "${SCP_OPTIONS[@]}" "$SYS$BUNDLE_DIR/vps-setup.sh" "$(vps_destination vps-setup.sh)"
}

vps_execute() {
    # vps_execute [OPTION...] - run the script on the VPS; its exit code is ours.
    local prefix="" remote
    if [[ "${VPS_TARGET%@*}" != "root" ]]; then prefix="sudo "; fi
    remote="${prefix}bash vps-setup.sh --lang $LANG_CODE"
    if [[ $# -gt 0 ]]; then remote="$remote $*"; fi
    # A terminal on the far side only when there is one here: the script asks its one question only of a person.
    local terminal=()
    if [[ -t 0 ]]; then terminal=(-t); fi
    run_tty ssh "${terminal[@]}" "${SSH_OPTIONS[@]}" "$VPS_TARGET" "$remote"
}

vps_manual() {
    # The two commands to run by hand, with the real values in them.
    local prefix="" user="${A[vps.ssh_user]:-root}" host="${A[vps.ssh_host]:-${A[access.vps_addresses.0]:-VPS}}"
    local port="${A[vps.ssh_port]:-22}" identity="${A[vps.ssh_identity_file]:-}" place="" copy_port="" login_port="" as=""
    if [[ "$user" != "root" ]]; then prefix="sudo "; fi
    if [[ "$port" != "22" ]]; then copy_port="-P $port "; login_port="-p $port "; fi
    # The key may be readable for root alone.
    if [[ -n "$identity" ]]; then place="-i $(quote_command "$identity") "; as="sudo "; fi
    emit ""
    say vps.manual.intro
    # sudo: the bundle folder is root's own (0700), as the guide inside it says too.
    if [[ "$host" == *:* ]]; then
        emit "    sudo scp $copy_port$place$BUNDLE_DIR/vps-setup.sh $user@[$host]:"
    else
        emit "    sudo scp $copy_port$place$BUNDLE_DIR/vps-setup.sh $user@$host:"
    fi
    emit "    ${as}ssh -t $login_port$place$user@$host '${prefix}bash vps-setup.sh --lang $LANG_CODE${1:+ $1}'"
    say vps.manual.guide "$BUNDLE_DIR/$(t vps.guide.file)"
    return 0
}

step_vps() {
    local status=0
    step step.vps
    if [[ "${A[vps.run]:-manual}" != "ssh" ]]; then
        vps_manual ""
        return 0
    fi
    if [[ "$DRY_RUN" -eq 0 && ! -s "$SYS$BUNDLE_DIR/vps-setup.sh" ]]; then
        die_t error.vps.noBundle "$BUNDLE_DIR"
    fi
    vps_prepare
    vps_confirm_host_key
    note vps.ssh.password
    VPS_PENDING=1
    vps_send || { warn log.vps.sendFailed "$VPS_HOST"; vps_manual ""; return 0; }
    vps_execute || status=$?
    case "$status" in
        0)
            VPS_PENDING=0
            ok log.vps.done "$VPS_HOST" ;;
        3) warn log.vps.homeSilent ;;
        255)
            # ssh's own failure: the script never ran there, so nothing on the VPS was changed.
            warn log.vps.sshFailed "$VPS_HOST" "$SYS$KNOWN_HOSTS"
            vps_manual "" ;;
        *)
            warn log.vps.failed "$status"
            vps_manual "" ;;
    esac
    return 0
}
