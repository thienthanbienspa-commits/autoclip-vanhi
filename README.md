# AutoClip — Văn Hỉ
Private project thienthanbienspa-commits/autoclip-vanhi. Engine V2.7 pinned to 7cc645dba1411e65bc105351e5f7487c00f5bf2c. Runtime uses only this repository's GITHUB_TOKEN (contents: read). No central repo credential. No source or clip copied from other projects.

## Hermes Agent handoff
Start with [HERMES_AUTOCLIP_INTEGRATION.md](HERMES_AUTOCLIP_INTEGRATION.md) (Vietnamese): verified queue protocol, full-scan editorial review, retries, private catalog, publishing drafts and feedback. Hermes must independently verify its authorized connection and run the read-only acceptance checks before submitting a source. No automatic publishing or external agent activation.

## First run
Verify snapshot: python scripts/verify_core.py. Install FFmpeg and Pillow. Inspect config/brand.json, publishing policy, glossary, learning config. Project enabled: **True**.
For an unconfirmed brand, fill confirmed name, website, speaker, series, CTA, hashtags, palette; update publishing policy consistently and set enabled true only after approval. Run python scripts/brand_profile.py status before production.

1. Upload authorized source as a PRIVATE same-repository release src-* with source.mp4. Never commit media, transcript, token or cookies.
2. Prepare job with operation prepare, job_id, source_tag. Run python scripts/brand_profile.py bind private/job.json private/job-bound.json. Submit bound JSON to queue/job.json after checking active runs.
3. Download actual prepare artifacts; review 5-minute packets end to end including visual privacy, compile a source-bound full-scan plan. Brand fields are derived from the local profile.
4. Register plan in local private catalog; submit only if validated. Inspect actual QA, approve editorial content, archive securely. Draft cover/caption/calendar only after approval. Nothing is auto-posted.
5. python scripts/operations.py brief shows evidence-based progress; never invent QA or archive receipts.

Core updates: owner generates a vetted snapshot from the exact core commit and updates only locked engine paths + core.lock.json; retain config, catalog, queue and uploaded sources. Do not fork a repo with other clients' history. Any edit of locked engine paths fails verification until a reviewed snapshot is installed.
