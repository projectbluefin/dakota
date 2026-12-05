kind: filter

build-depends:
- gaming/steam-libs-i686-compose.bst

# The filtered slice carries the i686 glibc that the rest of the slice was
# built against. standard-libs-i686 ships the same libraries; stage after it
# so this copy wins the overlap deterministically.
runtime-depends:
- freedesktop-sdk.bst:cross-compilers/standard-libs-i686.bst

public:
  bst:
    overlap-whitelist:
    - /usr/lib/i386-linux-gnu/ld-linux.so.2
    - /usr/lib/i386-linux-gnu/libBrokenLocale.so*
    - /usr/lib/i386-linux-gnu/libanl.so*
    - /usr/lib/i386-linux-gnu/libc.so*
    - /usr/lib/i386-linux-gnu/libc_malloc_debug.so*
    - /usr/lib/i386-linux-gnu/libdl.so.2
    - /usr/lib/i386-linux-gnu/libm.so*
    - /usr/lib/i386-linux-gnu/libmemusage.so
    - /usr/lib/i386-linux-gnu/libnsl.so.1
    - /usr/lib/i386-linux-gnu/libnss_*.so*
    - /usr/lib/i386-linux-gnu/libpcprofile.so
    - /usr/lib/i386-linux-gnu/libpthread.so.0
    - /usr/lib/i386-linux-gnu/libresolv.so*
    - /usr/lib/i386-linux-gnu/librt.so.1
    - /usr/lib/i386-linux-gnu/libthread_db.so*
    - /usr/lib/i386-linux-gnu/libutil.so.1

config:
  include:
  - arch
  include-orphans: false
