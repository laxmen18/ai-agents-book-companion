UPDATE runs SET resume_at = now(),
                priority  = GREATEST(priority, $PARENT_WAKE_PRIORITY)
WHERE run_id = $parent AND status = 'suspended'
  AND resume_key = 'children:' || $parent;
