-- The next file to be read, found by its place in the queue instead of by a walk through everything read before.
ALTER TABLE background_jobs
  ADD KEY ix_background_jobs_next (job_type, status, id)
