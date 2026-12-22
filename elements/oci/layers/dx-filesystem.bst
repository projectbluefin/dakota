kind: compose

build-depends:
  - oci/layers/dx-stack.bst
  - oci/layers/brew-toolchain.bst

config:
  exclude:
    - devel
    - debug
    - static-blocklist
