-- A television that asks to be let in by a phone (DeviceLogins). The code lives for minutes and is kept as a keyed
-- digest; whoever confirms it stands in user_id, and the television's own session picks that up once.
CREATE TABLE IF NOT EXISTS device_logins (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  code_hash CHAR(64) NOT NULL,
  device_label VARCHAR(64) NOT NULL,
  client_digest CHAR(64) NOT NULL,
  user_id BIGINT UNSIGNED NULL,
  expires_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  collected_at TIMESTAMP(6) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_device_logins_code (code_hash),
  KEY ix_device_logins_expires (expires_at),
  CONSTRAINT fk_device_logins_user FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
