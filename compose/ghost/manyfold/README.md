# Manyfold

A self-hosted repository for 3D printing files.

## Public sharing and authentication

`MULTIUSER: "enabled"` is required on this public instance. Without it, old single-user mode can auto-authenticate anonymous visitors as the admin account, making the public site effectively writable. The existing `nic` account is the administrator.

Public visibility should be granted narrowly per model/collection/creator. In Manyfold 0.99.1 the sharing UI is hidden unless multiuser mode is enabled; internally anonymous public access is a Caber `view` relation with a null subject.

## Legacy model visibility

Enabling multiuser mode did not lose or unmount the legacy library. The ZFS library/database mounts and rows are intact. Legacy uploads have owner plus member visibility, but not anonymous public visibility, so anonymous listings show only objects explicitly granted public `view`. Logged-in `nic` still sees the full library. Do not treat this as a storage incident or repair it with mount changes.

Making all legacy uploads public would expose a year and a half of library content; decide that deliberately and scope any grant. If public access is intended, use the application permission API (`model.grant_permission_to("view", nil)`), not direct SQL.

## Server-side imports

Prefer the normal upload UI when a signed-in browser is available. If it is not, use Manyfold's own application job rather than blind-copying files or writing database rows:

1. Copy the one-model zip into the container, for example `/tmp/model.zip`.
2. In `bin/rails runner`, build a `Rack::Test::UploadedFile` and invoke `ProcessUploadedFileJob.new.perform(...)` with the library id, file object, owner, creator/collection/license/tags.
3. Let the normal scan/analysis jobs finish, then set metadata/preview and grant narrow public view if appropriate.

Use `ProcessUploadedFileJob.new.perform`, not `ProcessUploadedFileJob.perform_now`, for this direct invocation: `perform_now` passes through ActiveJob serialization and raw uploaded-file objects are not serializable. The instance path is the one covered by Manyfold's own job specs.

## Deploy

This is a git-linked Komodo stack from `nic/homelab-mono`.

Targeted app redeploy after changing this compose file:

```bash
km execute -y deploy-stack manyfold manyfold 30
```

The trailing `30` is required when passing a single service name; otherwise Komodo can parse the service as the optional stop-time argument.

## Version 0.99.1 limitations

- Unknown source extensions such as `.sc`, `.sculta`, `.py`, and `.json` may be indexed but their direct download URLs return 406. Publish duplicate `.txt` copies when those files matter.
- The "Download All" zip endpoint emits a Unix-compressed stream rather than a valid zip. Individual file downloads work. Do not patch the running container by hand; plan a tested upgrade with a database backup instead.
