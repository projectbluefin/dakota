# Tool to report actual on-disk usage of btrfs filesystems (including
# compression and deduplication). Upstream's Makefile has a long-standing
# build issue with overridden CFLAGS; justinbrewer/compsize carries the fix
# from https://github.com/kilobyte/compsize/pull/53.
kind: make

sources:
- kind: git_repo
  url: github:justinbrewer/compsize.git
  ref: a57aa3460c81c32de303ef6617d8afbe1f7c7659

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- freedesktop-sdk.bst:components/gcc.bst
- freedesktop-sdk.bst:components/stripper.bst
- freedesktop-sdk.bst:components/btrfs-progs.bst
- freedesktop-sdk.bst:components/gzip.bst
- freedesktop-sdk.bst:bootstrap/linux-headers.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - make install DESTDIR="%{install-root}" PREFIX="/usr"
  - "%{install-extra}"
