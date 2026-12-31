# Intel oneAPI sysext (Level Zero + Intel NPU driver + NPU JIT compiler +
# oneTBB + OpenVINO CPU/NPU runtime).
# Runtime libraries, plugins, and diagnostic CLI tools are built from source;
# libopenvino_intel_npu_compiler.so is repacked via sysext/intel-npu-compiler.bst.
# Host udev rules and memlock limits live in sysext/intel-oneapi-host.bst.
kind: manual
(@): include/sysext-release.yml
(?):
- arch != 'x86_64':
    (!): Intel oneAPI requires x86_64
sources:
- kind: local
  path: files/intel-oneapi
  directory: host-files
build-depends:
  (>):
  - freedesktop-sdk.bst:components/findutils.bst
  - freedesktop-sdk.bst:components/grep.bst
  - sysext/intel-level-zero.bst
  - sysext/intel-npu-driver.bst
  - sysext/intel-npu-compiler.bst
  - sysext/onetbb.bst
  - sysext/openvino.bst
variables:
  extension: intel-oneapi
  extension-version: '1.0'
config:
  install-commands:
    (>):
    - |
      set -euo pipefail
      usr='%{install-root}/usr'
      libdir='%{install-root}%{libdir}'
      licenses="$usr/share/licenses/intel-oneapi"
      mkdir -p "$usr/bin" "$libdir" "$licenses" "$usr/share/intel-oneapi/quadlets"
      install -Dm755 host-files/intel-oneapi-status "$usr/bin/intel-oneapi-status"
      install -Dm644 host-files/openvino-model-server.container \
        "$usr/share/intel-oneapi/quadlets/openvino-model-server.container"
      cd /usr

      for tool in benchmark_app hello_query_device; do
        if [ -x "bin/$tool" ]; then
          install -Dm755 "bin/$tool" "$usr/bin/$tool"
        else
          echo "ERROR: missing /usr/bin/$tool" >&2
          ls -la bin/ >&2 || true
          exit 1
        fi
      done

      for pat in libze_loader.so libze_validation_layer.so libze_tracing_layer.so \
          libze_intel_npu.so libtbb libopenvino; do
        for f in "runtime/lib/intel64/${pat}"* "lib/x86_64-linux-gnu/${pat}"* "lib/${pat}"*; do
          if [ -e "$f" ] || [ -L "$f" ]; then
            cp -a "$f" "$libdir/"
          fi
        done
      done

      for lic in intel-level-zero intel-npu-driver intel-npu-compiler onetbb openvino; do
        if [ -d "share/licenses/$lic" ]; then
          cp -a "share/licenses/$lic" "$licenses/"
        fi
      done

      # Normalize permissions to match sysext catalog invariants
      find '%{install-root}' -type d -exec chmod 0755 {} +
      chmod 0755 "$usr/bin/"*
      find "$licenses" -type f -exec chmod 0644 {} +

      for req in libopenvino.so.2651 libopenvino_intel_npu_compiler.so libze_loader.so.1 libze_intel_npu.so.1 libtbb.so.12; do
        test -e "$libdir/$req" || {
          echo "ERROR: $req missing from $libdir" >&2
          ls -la "$libdir" >&2
          exit 1
        }
      done

      echo "=== Staged intel-oneapi tree ==="
      find '%{install-root}' -mindepth 1 | sort

      echo "=== Shared library check (ldd) ==="
      for tool in benchmark_app hello_query_device; do
        echo "--- ldd $tool ---"
        out="$(LD_LIBRARY_PATH="$libdir" ldd "$usr/bin/$tool")"
        echo "$out"
        if echo "$out" | grep -q 'not found'; then
          echo "ERROR: missing shared library for $tool" >&2
          exit 1
        fi
      done

      echo "=== Smoke test (hello_query_device) ==="
      LD_LIBRARY_PATH="$libdir" "$usr/bin/hello_query_device"
