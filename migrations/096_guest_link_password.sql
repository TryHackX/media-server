-- A link for a guest may ask for a password. `wrong_passwords` counts the wrong ones in a row: enough of them close the link.
ALTER TABLE guest_links
  ADD COLUMN password_hash VARCHAR(255) NULL,
  ADD COLUMN wrong_passwords TINYINT UNSIGNED NOT NULL DEFAULT 0
