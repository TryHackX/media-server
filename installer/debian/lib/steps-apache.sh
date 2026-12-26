# shellcheck shell=bash
# Steps on Apache: the certificates, the modules and the sites, with what takes them back.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

APACHE_NEEDS_RESTART=0
APACHE_WAS_ENABLED=()
APACHE_SNAPSHOT=0

make_certificate() {
    # make_certificate COMMON_NAME ALT_NAME CERTIFICATE KEY - a self-signed server certificate (EC P-256, ten years); see debian.certificate_config.
    local name="$1" alternative="$2" certificate="$3" key="$4"
    make_dir "$(dirname -- "$certificate")" 0700 root:root
    remember_file "$certificate" "$key"
    backup_file "$certificate"
    backup_file "$key"
    req_new
    req common_name "$name"
    req alt_name "$alternative"
    req output "$WORK_DIR/certificate.cnf"
    ask_helper debian-certificate-config
    if [[ "$DRY_RUN" -eq 1 ]]; then show_file "$WORK_DIR/certificate.cnf"; fi
    (
        umask 077
        run openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -sha256 -days 3650 \
            -config "$WORK_DIR/certificate.cnf" -keyout "$SYS$key" -out "$SYS$certificate"
    ) || die_t error.cert.create
    run chmod 0600 "$SYS$key" || true
    run chmod 0644 "$SYS$certificate" || true
    rm -f "$WORK_DIR/certificate.cnf"
    return 0
}

step_certificate() {
    local kind="${P[certificate.kind]:-none}" certificate="${P[certificate.file]:-}" key="${P[certificate.key]:-}"
    step step.certificate
    case "$kind" in
        origin)
            if [[ -s "$SYS$certificate" && -s "$SYS$key" && "${A[access.regenerate_certificate]:-0}" != "1" ]]; then
                ok log.cert.kept "$certificate"
            else
                # The name says nothing about the site: this is what a scanner of the home address sees.
                make_certificate origin "" "$certificate" "$key"
                achieved log.cert.origin "$certificate"
            fi ;;
        selfsigned)
            if [[ -s "$SYS$certificate" && -s "$SYS$key" && "${A[access.regenerate_certificate]:-0}" != "1" ]] \
                && certificate_names "$certificate" "${A[access.host_name]}"; then
                ok log.cert.kept "$certificate"
            else
                make_certificate "${A[access.host_name]}" "${A[access.host_name]}" "$certificate" "$key"
                warn log.cert.selfsigned "${A[access.host_name]}"
            fi ;;
        files)
            if [[ "$DRY_RUN" -eq 0 ]]; then
                [[ -s "$SYS$certificate" && -s "$SYS$key" ]] || die_t error.cert.files "$certificate" "$key"
                openssl x509 -in "$SYS$certificate" -noout -checkend 0 >/dev/null 2>&1 || die_t error.cert.expired "$certificate"
                # A key Apache cannot use stops it at the reload, with every other site on it: one with a passphrase, or one of another certificate.
                openssl pkey -in "$SYS$key" -passin pass: -noout >/dev/null 2>&1 || die_t error.cert.keyLocked "$key"
                [[ "$(openssl x509 -in "$SYS$certificate" -noout -pubkey 2>/dev/null)" == "$(openssl pkey -in "$SYS$key" -passin pass: -pubout 2>/dev/null)" ]] \
                    || die_t error.cert.keyMismatch "$key" "$certificate"
            fi
            ok log.cert.own "$certificate" ;;
        letsencrypt)
            note log.cert.leLater ;;
    esac
    return 0
}

certificate_names() {
    # certificate_names CERTIFICATE HOST - whether the certificate was made for this name.
    probe openssl x509 -in "$SYS$1" -noout -checkhost "$2" | grep -q 'does match'
}

certificate_end_date() {
    # "2036-11-10" from the certificate's notAfter.
    local printed
    printed="$(probe openssl x509 -in "$SYS$1" -noout -enddate)"
    printed="${printed#notAfter=}"
    printed="${printed%$'\r'}"
    if [[ -n "$printed" ]]; then probe date -u -d "$printed" +%Y-%m-%d; fi
    return 0
}

obtain_letsencrypt() {
    # Let's Encrypt over port 80 (http-01), answered by our own port-80 host.
    local host="${A[access.host_name]}" arguments
    arguments=(certonly --webroot -w "$ACME_WEBROOT" -d "$host" --keep-until-expiring --non-interactive --agree-tos)
    if [[ -n "${A[access.acme_email]:-}" ]]; then
        arguments+=(-m "${A[access.acme_email]}" --no-eff-email)
    else
        arguments+=(--register-unsafely-without-email)
    fi
    run certbot "${arguments[@]}"
}

install_renew_hook() {
    req_new
    req output "$WORK_DIR/renew-hook.sh"
    ask_helper debian-renew-hook
    install_file "$WORK_DIR/renew-hook.sh" "$RENEW_HOOK" 0755
}

step_modules() {
    local module version
    step step.modules
    for module in $(list_items P modules); do
        if a2query -q -m "$module" >/dev/null 2>&1; then
            continue
        fi
        run a2enmod -q "$module" || die_t error.apache.module "$module"
        MODULES_ENABLED_NOW+=("$module")
        APACHE_NEEDS_RESTART=1
    done
    # A PHP module somebody switched off would let Apache serve the bridge's source. With PHP-FPM there is none, on purpose.
    if [[ "$DRY_RUN" -eq 0 && -z "${P[php_fpm]:-}" ]] && ! probe a2query -m | grep -q '^php'; then
        version="$(probe php -r 'echo PHP_MAJOR_VERSION, ".", PHP_MINOR_VERSION;')"
        version="${version%$'\r'}"
        if [[ -n "$version" ]]; then
            run a2enmod -q "php$version" || die_t error.apache.module "php$version"
            MODULES_ENABLED_NOW+=("php$version")
            APACHE_NEEDS_RESTART=1
        fi
    fi
    if [[ "${#MODULES_ENABLED_NOW[@]}" -eq 0 ]]; then ok log.modules.present; fi
    return 0
}

site_is_enabled() {
    [[ -e "$SYS$SITES_ENABLED/$1.conf" || -L "$SYS$SITES_ENABLED/$1.conf" ]]
}

render_sites() {
    # The sites of this shape, written by the helper into the work directory.
    local position count
    req_new
    req examples_dir "$THX_ROOT/deploy/apache"
    req output_dir "$WORK_DIR/sites"
    req conf.mode "${A[access.mode]}"
    req conf.host_name "${A[access.host_name]:-}"
    req conf.allow_lan "${A[access.allow_lan]:-0}"
    req conf.service_port "$(service_port)"
    req conf.certificate_file "${P[certificate.file]:-}"
    req conf.certificate_key_file "${P[certificate.key]:-}"
    req conf.generated "$(date '+%Y-%m-%d %H:%M')"
    count="${A[access.vps_addresses.count]:-0}"
    req conf.vps_addresses.count "$count"
    for ((position = 0; position < count; position++)); do
        req "conf.vps_addresses.$position" "${A[access.vps_addresses.$position]}"
    done
    ask_helper debian-sites
}

apache_snapshot() {
    local site
    APACHE_WAS_ENABLED=()
    SITES_DISABLED_NOW=()
    SITES_ENABLED_NOW=()
    APACHE_SNAPSHOT=1
    remember_file "$SITES_AVAILABLE/$HTTP_SITE.conf" "$SITES_AVAILABLE/$HTTPS_SITE.conf" "$QUIET_CONF"
    for site in "$HTTP_SITE" "$HTTPS_SITE"; do
        if site_is_enabled "$site"; then APACHE_WAS_ENABLED+=("$site"); fi
    done
    return 0
}

apache_rollback() {
    # Apache is still running what it started with. Put our files back before anything reloads it.
    local site was
    if [[ "$DRY_RUN" -eq 1 || "$APACHE_SNAPSHOT" -eq 0 ]]; then return 0; fi
    APACHE_SNAPSHOT=0
    emit "  [!]  $(t log.apache.rollback)"
    restore_files "$SITES_AVAILABLE/$HTTP_SITE.conf" "$SITES_AVAILABLE/$HTTPS_SITE.conf" "$QUIET_CONF"
    if [[ -f "$SYS$QUIET_CONF" ]]; then
        a2enconf -q "$QUIET_CONF_NAME" >/dev/null 2>&1 || true
    else
        a2disconf -q "$QUIET_CONF_NAME" >/dev/null 2>&1 || true
    fi
    for site in "$HTTP_SITE" "$HTTPS_SITE"; do
        was=0
        if [[ " ${APACHE_WAS_ENABLED[*]:-} " == *" $site "* ]]; then was=1; fi
        if [[ "$was" -eq 1 ]]; then
            a2ensite -q "$site" >/dev/null 2>&1 || true
        else
            a2dissite -q "$site" >/dev/null 2>&1 || true
        fi
    done
    for site in "${SITES_DISABLED_NOW[@]:-}"; do
        if [[ -n "$site" ]]; then a2ensite -q "$site" >/dev/null 2>&1 || true; fi
    done
    for site in "${SITES_ENABLED_NOW[@]}"; do a2dissite -q "$site" >/dev/null 2>&1 || true; done
    SITES_DISABLED_NOW=()
    SITES_ENABLED_NOW=()
    apache_back_up || warn log.apache.down
    return 0
}

apache_back_up() {
    # After the files went back: Apache running them. A reload of a stopped Apache does nothing.
    apache2ctl configtest >/dev/null 2>&1 || return 1
    systemctl reload apache2 >/dev/null 2>&1 || systemctl restart apache2 >/dev/null 2>&1 || true
    sleep 2
    if [[ "$(probe systemctl is-active apache2)" != "active" ]]; then
        systemctl restart apache2 >/dev/null 2>&1 || true
        sleep 2
    fi
    [[ "$(probe systemctl is-active apache2)" == "active" ]]
}

apache_test() {
    local output
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) apache2ctl configtest"
        return 0
    fi
    emit "    \$ apache2ctl configtest"
    if output="$(apache2ctl configtest 2>&1)"; then
        return 0
    fi
    log_stream <<< "$output"
    return 1
}

apache_reload() {
    # A module switched on in this run needs a restart; otherwise a reload keeps somebody's film alive.
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) systemctl reload apache2"
        return 0
    fi
    if [[ "$(probe systemctl is-active apache2)" != "active" ]]; then
        run systemctl start apache2 || return 1
    elif [[ "$APACHE_NEEDS_RESTART" -eq 1 ]]; then
        run systemctl restart apache2 || return 1
    else
        run systemctl reload apache2 || return 1
    fi
    APACHE_NEEDS_RESTART=0
    # A graceful reload answers 0 and only then reads the certificate: with a key that does not fit, the parent process dies a moment later.
    sleep 2
    [[ "$(probe systemctl is-active apache2)" == "active" ]] || return 1
    return 0
}

apache_refuse() {
    apache_rollback
    die_t "$@"
}

letsencrypt_first() {
    # The 443 host needs its certificate, and the certificate needs port 80 to answer the challenge: port 80 alone first.
    local host="${A[access.host_name]}" live
    live="/etc/letsencrypt/live/$host/fullchain.pem"
    install_renew_hook
    if [[ -s "$SYS$live" ]]; then
        ok log.cert.leKept "$host"
        return 0
    fi
    install_file "$WORK_DIR/sites/$HTTP_SITE.conf" "$SITES_AVAILABLE/$HTTP_SITE.conf" 0644
    run a2ensite -q "$HTTP_SITE" || apache_refuse error.apache.enable "$HTTP_SITE"
    apache_test || apache_refuse error.apache.syntax
    apache_reload || apache_refuse error.apache.reload
    if obtain_letsencrypt; then
        achieved log.cert.le "$host"
        return 0
    fi
    warn log.cert.leFailed "$host"
    if [[ "$UNATTENDED" -eq 1 ]] || ! ui_yesno "$(t cert.fallback.title)" "$(t cert.fallback.text "$host")" yes; then
        apache_refuse error.cert.le "$host"
    fi
    # A temporary certificate: the site works, with a browser warning, until `--reconfigure access` gets a real one.
    A[access.certificate]="selfsigned"
    P[certificate.kind]="selfsigned"
    P[certificate.file]="$SELF_CERT"
    P[certificate.key]="$SELF_KEY"
    make_certificate "$host" "$host" "$SELF_CERT" "$SELF_KEY"
    render_sites
    return 0
}

step_apache() {
    local site mode="${A[access.mode]}" previous keep
    step step.apache
    render_sites
    apache_snapshot
    if [[ "$mode" == "direct" ]]; then
        make_dir "$ACME_WEBROOT" 0755 root:root
        make_dir "$ACME_WEBROOT/.well-known" 0755 root:root
        make_dir "$ACME_WEBROOT/.well-known/acme-challenge" 0755 root:root
        if [[ "${P[certificate.kind]:-}" == "letsencrypt" ]]; then letsencrypt_first; fi
    fi
    # The hook reloads Apache after certbot renews; no other shape has anything to renew here.
    if [[ "$mode" != "direct" ]] && is_ours "$RENEW_HOOK"; then remove_file "$RENEW_HOOK"; fi
    for site in $(list_items P sites); do
        install_file "$WORK_DIR/sites/$site.conf" "$SITES_AVAILABLE/$site.conf" 0644
        run a2ensite -q "$site" || apache_refuse error.apache.enable "$site"
    done
    # The site of a shape that was here before.
    for site in $(list_items P retired_sites); do
        if site_is_enabled "$site"; then run a2dissite -q "$site" || true; fi
        remove_file "$SITES_AVAILABLE/$site.conf"
    done
    # Sites of the system that would answer in our place.
    for site in $(list_items P disable_sites); do
        if site_is_enabled "$site"; then
            run a2dissite -q "$site" || apache_refuse error.apache.disable "$site"
            SITES_DISABLED_NOW+=("$site")
        fi
    done
    # ...and the ones an earlier shape of ours switched off and this one has no quarrel with.
    for previous in $(list_items ST apache.disabled_sites); do
        keep=0
        for site in $(list_items P disable_sites); do
            if [[ "$site" == "$previous" ]]; then keep=1; fi
        done
        if [[ "$keep" -eq 0 && -f "$SYS$SITES_AVAILABLE/$previous.conf" ]]; then
            run a2ensite -q "$previous" || true
            SITES_ENABLED_NOW+=("$previous")
        fi
    done
    apache_quiet "$mode"
    apache_test || apache_refuse error.apache.syntax
    apache_reload || apache_refuse error.apache.reload
    achieved log.apache.ready
    return 0
}

apache_quiet() {
    # An own domain and a VPS: Apache and PHP stop naming themselves, in a conf of our own read after security.conf.
    if [[ "$1" == "direct" || "$1" == "vps" ]]; then
        printf '%s\n' "# Apache i PHP nie podaja swoich wersji - kazda odpowiedz i strona bledu." \
            "ServerTokens Prod" "ServerSignature Off" "<IfModule mod_headers.c>" \
            "    Header always unset X-Powered-By" "    Header unset X-Powered-By" "</IfModule>" > "$WORK_DIR/quiet.source"
        req_new
        req source "$WORK_DIR/quiet.source"
        req output "$WORK_DIR/quiet.conf"
        ask_helper debian-mark
        install_file "$WORK_DIR/quiet.conf" "$QUIET_CONF" 0644
        run a2enconf -q "$QUIET_CONF_NAME" || apache_refuse error.apache.enable "$QUIET_CONF_NAME"
    elif is_ours "$QUIET_CONF"; then
        run a2disconf -q "$QUIET_CONF_NAME" || true
        remove_file "$QUIET_CONF"
    fi
    return 0
}

step_remove_apache() {
    local site
    step step.remove.apache
    if ! have apache2ctl && [[ "$DRY_RUN" -eq 0 ]]; then
        ok log.apache.absent
        return 0
    fi
    for site in "$HTTPS_SITE" "$HTTP_SITE"; do
        if site_is_enabled "$site"; then run a2dissite -q "$site" || true; fi
        remove_file "$SITES_AVAILABLE/$site.conf"
    done
    # Sites of the system this installer switched off come back.
    for site in $(list_items ST apache.disabled_sites); do
        if [[ -f "$SYS$SITES_AVAILABLE/$site.conf" ]]; then run a2ensite -q "$site" || true; fi
    done
    remove_file "$RENEW_HOOK"
    if is_ours "$QUIET_CONF"; then
        run a2disconf -q "$QUIET_CONF_NAME" || true
        remove_file "$QUIET_CONF"
    fi
    if apache_test; then
        apache_reload || warn error.apache.reload
    else
        warn error.apache.syntax
    fi
    return 0
}
