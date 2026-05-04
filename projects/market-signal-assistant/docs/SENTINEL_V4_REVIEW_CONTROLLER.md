# MSA Sentinel V4 Review Controller

Adds a separate review-controller layer for human-approved proposal outcomes.

Safety model:
- Sentinel remains observe-only.
- Proposal engine remains dry-run only.
- Review controller records decisions and outcomes append-only.
- Approved patch candidates can be staged for manual inspection only.
- No automatic apply path is introduced.
