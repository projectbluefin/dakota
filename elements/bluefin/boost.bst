# Only the regex component needed by librime; Boost.Regex is header-only.
kind: manual

sources:
- kind: anitya
  project-id: 6845
  url: boost:release/{version}/source/boost_{major}_{minor}_{patch}.tar.bz2
  ref:
    version: 1.93.0
    sha256sum: f398a9271c363c7a6bb51f57734db9226dd8a89be2bad6792ba906c9e5b0febb
build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

environment:
  MAXJOBS: "%{max-jobs}"

environment-nocache:
- MAXJOBS

config:
  configure-commands:
  - ./bootstrap.sh --with-libraries=regex
  build-commands:
  - ./b2 --with-regex -j"${MAXJOBS}" variant=release threading=multi link=shared
  install-commands:
  - ./b2 --with-regex variant=release threading=multi link=shared --prefix=%{install-root}%{prefix} --libdir=%{install-root}%{libdir} install
  - install -Dm644 LICENSE_1_0.txt %{install-root}%{datadir}/licenses/boost/LICENSE_1_0.txt
