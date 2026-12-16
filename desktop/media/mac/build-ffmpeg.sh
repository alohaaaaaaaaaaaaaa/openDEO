#!/bin/sh
set -eu
export MACOSX_DEPLOYMENT_TARGET=12.0
export PKG_CONFIG_ALLOW_SYSTEM_CFLAGS=1 PKG_CONFIG_ALLOW_SYSTEM_LIBS=1
export PATH="$PWD/stage/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PKG_CONFIG_PATH="$PWD/stage/lib/pkgconfig"
export TMPDIR="$PWD/work" CLANG_MODULE_CACHE_PATH="$PWD/work/modules"
export HOME="$PWD/work"
mkdir -p "$TMPDIR" "$PWD/stage"
PREFIX="$PWD/stage"
(
  cd pkgconf-3.0.11
  ./configure --disable-shared --prefix="$PREFIX"
  make -j6
  make install
  ln -sf pkgconf "$PREFIX/bin/pkg-config"
)
(
  cd x264-b35605ace3ddf7c1a5d67a2eb553f034aef41d55
  ./configure --prefix="$PREFIX" --enable-static --disable-cli --disable-opencl --bit-depth=8
  make -j7
  make install
)
(
  cd lame-4.1
  ac_cv_prog_cc_c23=no CFLAGS="-O2 -Wno-implicit-function-declaration" ./configure --prefix="$PREFIX" --disable-shared --disable-frontend --disable-decoder --disable-debug
  make -j6
  make install
)
(
  cd ffmpeg-9.1
  ./configure --disable-autodetect --enable-gpl --enable-version3 --enable-libx264 --enable-libmp3lame --extra-cflags=-I../stage/include --extra-ldflags=-L../stage/lib --enable-zlib --enable-bzlib --enable-iconv --disable-debug --disable-doc --disable-ffplay --disable-network --disable-indevs --disable-outdevs --enable-indev=lavfi --enable-static --disable-shared --pkg-config-flags=--static
  make -j7 EXTRALIBS-ffmpeg=-liconv EXTRALIBS-ffprobe=-liconv ffmpeg ffprobe
)
