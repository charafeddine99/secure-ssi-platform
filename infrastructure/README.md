# Infrastructure

The root Compose file defines local development. MongoDB initialization creates
a database-scoped application user from development-only environment
placeholders in
[`mongodb/init-application-user.js`](mongodb/init-application-user.js).

The script runs only for an empty Mongo data volume.

Production preparation (a settings template, a hardening overlay and how to run
the production preflight) is in [`production/`](production/README.md). It does
not deploy anything; TLS, managed secrets, KMS/HSM, off-site backup and
database operations remain owner steps.
