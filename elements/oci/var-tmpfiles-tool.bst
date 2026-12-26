# Build-time generator/guard for /var tmpfiles.d rules; excluded from composed
# runtime layers via the `devel` split domain.
kind: import

sources:
  - kind: local
    path: scripts/var_tmpfiles.py

config:
  target: /usr/lib/dakota-build

public:
  bst:
    split-rules:
      devel:
        - /usr/lib/dakota-build
        - /usr/lib/dakota-build/**
