# Point ROCm/HIP runtime at the FHS device bitcode library location when the
# amd-rocm sysext is merged.
if [ -d /usr/lib/amdgcn/bitcode ]; then
  export DEVICE_LIB_PATH=/usr/lib/amdgcn/bitcode
fi
