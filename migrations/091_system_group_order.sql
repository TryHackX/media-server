-- Saving a system group in the panel used to move it to place 100, behind the other one, and new accounts landed in whichever came first.
UPDATE permission_groups SET sort_order = CASE slug WHEN 'user' THEN 10 ELSE 20 END WHERE is_system = 1 AND slug IN ('user', 'guest')
