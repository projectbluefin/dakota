if [ -d /usr/lib/cuda ]; then
  export CUDA_HOME=/usr/lib/cuda
  export CUDA_PATH=/usr/lib/cuda
  export CUDAToolkit_ROOT=/usr/lib/cuda
  case ":${PATH}:" in
    *:/usr/lib/cuda/bin:*) ;;
    *) export PATH="${PATH}:/usr/lib/cuda/bin" ;;
  esac
  case ":${PKG_CONFIG_PATH:-}:" in
    *:/usr/lib/cuda/pkg-config:*) ;;
    *) export PKG_CONFIG_PATH="/usr/lib/cuda/pkg-config${PKG_CONFIG_PATH:+:${PKG_CONFIG_PATH}}" ;;
  esac
fi
