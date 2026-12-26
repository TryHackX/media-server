# shellcheck shell=bash
# Steps on the database, as its administrator over the local socket.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

DATABASE_COPIED=0
MIGRATE_PASSWORD_FRESH=0

db_root() {
    # The database client as the system's root, over the local socket: no password is involved.
    "$DB_CLIENT" --protocol=socket --batch --skip-column-names "$@"
}

db_count() {
    # db_count SQL - a single number, or empty when the server did not answer.
    local value
    value="$(db_root -e "$1" 2>/dev/null | head -n 1)" || true
    value="${value%$'\r'}"
    if [[ "$value" =~ ^[0-9]+$ ]]; then printf '%s' "$value"; fi
    return 0
}

db_reads_names_literally() {
    # MySQL with partial_revokes; MariaDB does not know the variable.
    db_root -e "SHOW VARIABLES LIKE 'partial_revokes'" 2>/dev/null | grep -q '[[:space:]]ON'
}

step_database_backup() {
    # The whole database before anything migrates, 0600: MariaDB's schema changes cannot be undone.
    local name="${A[database.name]:-}" folder="$DATABASE_COPIES" file tool="mariadb-dump" status
    step step.dbBackup
    [[ "$name" =~ ^[A-Za-z0-9_]{1,64}$ ]] || die_t error.dbBackup "$name"
    if ! have mariadb-dump && have mysqldump; then tool="mysqldump"; fi
    file="$folder/$name-$(date +%Y%m%d-%H%M%S).sql.gz"
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) $tool --protocol=socket --single-transaction --quick --hex-blob --default-character-set=utf8mb4 $name | gzip > $file"
        return 0
    fi
    make_dir "$folder" 0700 root:root
    emit "    \$ $tool --protocol=socket --single-transaction --quick --hex-blob --default-character-set=utf8mb4 $name | gzip > $file"
    set +e
    (umask 077; "$tool" --protocol=socket --single-transaction --quick --hex-blob --default-character-set=utf8mb4 "$name" | gzip -c > "$SYS$file")
    status=$?
    set -e
    if [[ "$status" -ne 0 ]]; then
        # Half a dump looks like a backup and is not one.
        rm -f "$SYS$file"
        die_t error.dbBackup "$name"
    fi
    chmod 0600 "$SYS$file"
    DATABASE_COPIED=1
    ok log.dbBackup "$file"
}

database_copies() {
    # How many copies of the database earlier updates left here.
    find "$SYS$DATABASE_COPIES" -maxdepth 1 -name '*.sql.gz' -type f 2>/dev/null | wc -l
}

step_old_database_copies() {
    # The newest five stay. Only once everything after the copy worked: until then the oldest one may be the only good one.
    local name="${A[database.name]:-}" old
    if [[ "$DATABASE_COPIED" -ne 1 || "${#BROKEN[@]}" -gt 0 ]]; then return 0; fi
    find "$SYS$DATABASE_COPIES" -maxdepth 1 -name "$name-*.sql.gz" -type f -printf '%T@ %p\n' 2>/dev/null \
        | sort -rn | tail -n +6 | cut -d' ' -f2- | while IFS= read -r old; do run rm -f -- "$old"; done
    return 0
}

step_database() {
    step step.database
    refresh_database_accounts "${A[database.name]}"
    MIGRATE_PASSWORD_FRESH=0
}

ensure_migration_account() {
    # An installation set up by hand has no schema account yet: it is made with the migration configuration.
    if [[ "${MIGRATE_PASSWORD_FRESH:-0}" == "1" && -f "$SYS$MIGRATE_CONFIG" ]]; then
        refresh_database_accounts "${A[database.name]}"
        MIGRATE_PASSWORD_FRESH=0
    fi
    return 0
}

refresh_database_accounts() {
    local name="$1" user="${A[database.user]}" existed tables status pattern='^[A-Za-z0-9_]{1,64}$'
    # The name goes into two statements as it stands.
    [[ "$name" =~ $pattern ]] || die_t problem.answers.db_name "$name"
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) ${DB_CLIENT:-mariadb} --protocol=socket   <<< $(t log.db.statements "$name" "${A[database.user]}" "${P[migrate_user]:-}")"
        return 0
    fi
    existed="$(db_count "SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name = '$name'")"
    [[ -n "$existed" ]] || die_t error.db.socket
    tables="$(db_count "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = '$name'")"
    if [[ "$existed" == "0" ]]; then
        DATABASE_CREATED_NOW=1
        state_put database.name "$name" database.user "$user" database.created_by_installer 1
    elif [[ "${tables:-0}" != "0" ]]; then
        note log.db.existing "$name" "$tables"
    fi
    if [[ "$user" =~ $pattern && "$(db_count "SELECT COUNT(*) FROM mysql.user WHERE User = '$user'")" == "0" ]]; then
        ACCOUNT_CREATED_NOW=1
        state_put database.account_by_installer 1
    fi
    req_new
    if db_reads_names_literally; then req literal 1; fi
    req config "$SYS$CONFIG"
    req migrate_config "$SYS$MIGRATE_CONFIG"
    req output "$WORK_DIR/accounts.sql"
    req action create
    ask_helper debian-sql
    emit "    \$ $DB_CLIENT --protocol=socket   <<< $(t log.db.statements "${R[database]}" "${R[user]}" "${R[ddl_user]}")"
    set +e
    db_root < "$WORK_DIR/accounts.sql" 2>&1 | log_stream
    status=${PIPESTATUS[0]}
    set -e
    rm -f "$WORK_DIR/accounts.sql"
    [[ "$status" -eq 0 ]] || die_t error.db.create
    ok log.db.ready "$name"
    return 0
}

step_database_rights() {
    # The same rights under the exact name first, then the old ones go. What cannot be changed stays: not worth stopping an update.
    local name="${A[database.name]}" user="${A[database.user]}" old
    step step.database.rights
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) ${DB_CLIENT:-mariadb} --protocol=socket   <<< GRANT, REVOKE: $user, ${user}_ddl"
        return 0
    fi
    old="$(db_count "SELECT COUNT(*) FROM mysql.db WHERE Db = '$name' AND User IN ('$user', '${user}_ddl') AND Host IN ('localhost', '127.0.0.1')")"
    if [[ "$old" != "4" ]] || db_reads_names_literally; then ok log.db.rightsOk "$user"; return 0; fi
    if move_rights 0 && (cd / && runuser -u "$SERVICE_USER" -- "$VENV_PYTHON" -m media_server --config "$CONFIG" roots list) > /dev/null 2>&1; then
        ok log.db.rightsOk "$user"
        return 0
    fi
    move_rights 1 || true
    warn log.db.rightsBack "$user"
    return 0
}

move_rights() {
    # move_rights BACK
    local status
    req_new
    req config "$SYS$CONFIG"
    req output "$WORK_DIR/rights.sql"
    req action rights
    req back "$1"
    ask_helper debian-sql
    emit "    \$ $DB_CLIENT --protocol=socket   <<< GRANT, REVOKE: ${R[user]}, ${R[ddl_user]}"
    set +e
    db_root < "$WORK_DIR/rights.sql" 2>&1 | log_stream
    status=${PIPESTATUS[0]}
    set -e
    rm -f "$WORK_DIR/rights.sql"
    return "$status"
}

refresh_migrate_config() {
    # The same configuration with the account that may change the schema, for root alone.
    if [[ ! -f "$SYS$CONFIG" ]]; then
        emit "    (dry-run) $(t log.file.write "$MIGRATE_CONFIG" 0600 root:root)"
        return 0
    fi
    req_new
    req config "$SYS$CONFIG"
    req output "$SYS$MIGRATE_CONFIG"
    req dry_run "$DRY_RUN"
    ask_helper debian-migrate-config
    MIGRATE_PASSWORD_FRESH="${R[fresh_password]:-0}"
    if [[ "${R[changed]:-0}" == "1" ]]; then
        if [[ "$DRY_RUN" -eq 1 ]]; then
            emit "    (dry-run) $(t log.file.write "$MIGRATE_CONFIG" 0600 root:root)"
        else
            emit "    \$ $(t log.file.write "$MIGRATE_CONFIG" 0600 root:root)"
            chown root:root "$SYS$MIGRATE_CONFIG"
            NEW_FILES+=("$MIGRATE_CONFIG")
        fi
    fi
    return 0
}

step_migrate_config() {
    step step.migrateConfig
    refresh_migrate_config
    ensure_migration_account
}

run_migrations() {
    # Migrations on the active release, as the schema account.
    step step.migrate
    run "$SYS$VENV_PYTHON" -m media_server --config "$SYS$MIGRATE_CONFIG" migrate || die_t error.migrate
}

step_remove_database() {
    local status
    step step.remove.database
    if [[ "${A[uninstall.confirm_database]:-}" != "${A[database.name]}" ]]; then
        die_t error.uninstall.confirm "${A[database.name]}"
    fi
    if [[ "$DRY_RUN" -eq 1 ]]; then
        emit "    (dry-run) ${DB_CLIENT:-mariadb} --protocol=socket   <<< DROP DATABASE ${A[database.name]}; DROP USER ${A[database.user]}, ${A[database.user]}_ddl"
        return 0
    fi
    [[ -n "$DB_CLIENT" ]] || die_t error.db.noClient
    req_new
    if [[ -f "$SYS$CONFIG" ]]; then
        req config "$SYS$CONFIG"
    else
        req name "${A[database.name]}"
        req user "${A[database.user]}"
        req ddl_user "${ST[database.ddl_user]:-}"
    fi
    req output "$WORK_DIR/drop.sql"
    req action drop
    # An older record does not say it; then the account came with the database.
    if [[ "${ST[database.account_by_installer]:-1}" != "1" ]]; then req keep_user 1; fi
    ask_helper debian-sql
    emit "    \$ $DB_CLIENT --protocol=socket   <<< $(tr '\n' ' ' < "$WORK_DIR/drop.sql")"
    set +e
    db_root < "$WORK_DIR/drop.sql" 2>&1 | log_stream
    status=${PIPESTATUS[0]}
    set -e
    rm -f "$WORK_DIR/drop.sql"
    [[ "$status" -eq 0 ]] || die_t error.db.drop
    return 0
}
