-- An expiry date is changed by the program and by nobody else.
--
-- MariaDB before 10.10 gives the first TIMESTAMP NOT NULL column of a table that
-- names no default `DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP` of its
-- own accord. There the first visit to a guest link, which counts a use, moved the
-- link's expiry to that very moment, and the second visit found it expired. A
-- default written out is left alone on every version; one in the past means that a
-- row inserted without a date is expired rather than valid.

ALTER TABLE guest_links
  MODIFY COLUMN expires_at TIMESTAMP(6) NOT NULL DEFAULT '2000-01-01 00:00:00'
-- migrate:split
ALTER TABLE user_activation_tokens
  MODIFY COLUMN expires_at TIMESTAMP(6) NOT NULL DEFAULT '2000-01-01 00:00:00'
-- migrate:split
ALTER TABLE archive_manifests
  MODIFY COLUMN expires_at TIMESTAMP(6) NOT NULL DEFAULT '2000-01-01 00:00:00'
