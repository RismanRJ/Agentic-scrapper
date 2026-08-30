`seccomp.json` is vendored, not hand-written: it's Docker's own default seccomp
profile, pulled unmodified from
https://raw.githubusercontent.com/moby/moby/v27.3.1/profiles/seccomp/default.json

This is the same profile Docker applies to every container by default —
referencing it explicitly here means the exact profile in force is checked
into the repo and reviewable, rather than "whatever the Docker version on
the host happens to ship." Tighten it (remove syscalls from the allow-list)
if a real restriction need shows up; don't hand-roll a stricter profile
speculatively.
