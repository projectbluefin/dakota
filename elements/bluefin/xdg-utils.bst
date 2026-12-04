kind: autotools
description: Desktop integration utilities including xdg-mime and xdg-open.

sources:
- kind: git_repo
  url: freedesktop:xdg/xdg-utils.git
  track: 'v[0-9]*.[0-9]*.[0-9]*'
  exclude:
  - '*rc*'
  - '*beta*'
  ref: v1.2.1-0-g356c380ad6fecc9ce6bea1f6a77986ba67402c80

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-autotools.bst
- freedesktop-sdk.bst:components/docbook-xml.bst
- freedesktop-sdk.bst:components/docbook-xsl.bst
- freedesktop-sdk.bst:components/libxslt.bst
- freedesktop-sdk.bst:components/python3.bst
- freedesktop-sdk.bst:components/xmlto.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

config:
  # configure is checked into the repository and there is no Makefile.am;
  # skip autoreconf and run configure directly.
  configure-commands:
  - |
    ./configure --prefix=%{prefix} --mandir=%{mandir}

  # freedesktop-sdk has xmlto without lynx/w3m/links for `xmlto txt`, so
  # build html and manpages first, extract .txt from the generated HTML,
  # and then build the scripts.
  build-commands:
  - |
    make -C scripts html man
    python3 -c '
    import glob, html.parser, os

    class TextExtractor(html.parser.HTMLParser):
        def __init__(self):
            super().__init__()
            self.out = []
            self.in_heading = False
        def handle_starttag(self, tag, attrs):
            if tag in ("h1", "h2", "h3", "h4"):
                self.in_heading = True
                self.out.append("\n")
            elif tag in ("p", "div", "br", "li", "tr", "dt", "dd", "pre"):
                self.out.append("\n")
        def handle_endtag(self, tag):
            if tag in ("h1", "h2", "h3", "h4"):
                self.in_heading = False
                self.out.append("\n\n")
            elif tag in ("p", "pre"):
                self.out.append("\n")
        def handle_data(self, data):
            self.out.append(data.strip() if self.in_heading else data)

    for path in sorted(glob.glob("scripts/html/xdg-*.html")):
        base = os.path.basename(path)[:-5]
        parser = TextExtractor()
        with open(path, encoding="utf-8") as f:
            parser.feed(f.read())
        lines = [line.rstrip() for line in "".join(parser.out).splitlines()]
        with open(f"scripts/{base}.txt", "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    '
    make -C scripts scripts

  install-commands:
    (>):
    # xdg-open and xdg-email already ship as the portal-based binaries from
    # flatpak-xdg-utils. Keep those and drop the script versions and their
    # man pages so the two packages do not overlap.
    - |
      for tool in xdg-open xdg-email; do
        rm "%{install-root}%{bindir}/${tool}"
        rm "%{install-root}%{mandir}/man1/${tool}.1"
      done
    - install -Dm644 LICENSE "%{install-root}%{datadir}/licenses/xdg-utils/LICENSE"
