-- 014: how fast a university may use the shared model API keys (fair use), per plan.
--
-- * requests_per_minute: chat requests (questions, voice, files, CVs) of the whole university
--   in any 60 seconds; more get HTTP 429 with Retry-After, without a model call.
-- * parallel_requests: chat requests of the university being answered at the same time; more
--   wait up to ~10 s for a free slot, then get 429.
-- Both are changed in the console (Plans & prices). The per-visitor limit is a setting
-- (VISITOR_REQUESTS_PER_MINUTE in backend/.env), the same for every plan.
--
-- Nothing is deleted. Safe to run again: only plans still at the column defaults get the
-- values below, so limits changed in the console stay.

ALTER TABLE plans ADD COLUMN IF NOT EXISTS requests_per_minute INTEGER NOT NULL DEFAULT 60
    CHECK (requests_per_minute > 0);
ALTER TABLE plans ADD COLUMN IF NOT EXISTS parallel_requests INTEGER NOT NULL DEFAULT 4
    CHECK (parallel_requests > 0);

UPDATE plans SET requests_per_minute = 20,  parallel_requests = 2
 WHERE key = 'free'      AND requests_per_minute = 60 AND parallel_requests = 4;
UPDATE plans SET requests_per_minute = 200, parallel_requests = 8
 WHERE key = 'campus'    AND requests_per_minute = 60 AND parallel_requests = 4;
UPDATE plans SET requests_per_minute = 600, parallel_requests = 16
 WHERE key = 'unlimited' AND requests_per_minute = 60 AND parallel_requests = 4;
-- 'standard' keeps the defaults: 60 a minute, 4 at a time.
