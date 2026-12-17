#!/usr/bin/env bash
# Shared package lists and cleanup classifiers for hosted runners.

# shellcheck disable=SC2034 # Consumed by setup_runner.sh and the hosted-image probe.
ANDROID_REQUIRED_PACKAGES=(
  bc bison build-essential ccache cpio curl flex g++-multilib gcc-multilib
  git git-lfs gnupg gperf imagemagick jq lib32z1-dev libc6-dev-i386
  libelf-dev libgl1-mesa-dev libncurses-dev libssl-dev libx11-dev libxml2-utils
  lz4 lzop ninja-build pngcrush python-is-python3 python3 rsync schedtool
  squashfs-tools tzdata unzip wget xsltproc zip zlib1g-dev zstd
)

# shellcheck disable=SC2034 # Consumed by setup_runner.sh.
ANDROID_OPTIONAL_PACKAGES=(
  lib32ncurses-dev lib32readline-dev lib32stdc++6 libncurses5-dev libsdl1.2-dev
)

is_optional_package() {
  local package_name="${1%%:*}"

  # Keep both packages: coreutils-from-uutils depends on rust-coreutils.
  case "$package_name" in
    rust-coreutils|coreutils-from-uutils)
      return 1
      ;;
  esac

  case "$package_name" in
    firefox*|google-chrome*|microsoft-edge*|chromium*|powershell*|azure-cli|awscli|google-cloud-cli|google-cloud-sdk*| \
      mono-*|libmono-*|libmonosgen-*|monodoc-*|xsp*|r-*|libruby*|ruby*| \
      julia*|php*|libapache2-mod-php*|ant|ant-*|libant*|gradle*|libgradle*|maven*|libmaven*|default-maven| \
      dotnet-sdk-*|dotnet-runtime-*|dotnet-host*|dotnet-targeting-pack-*|dotnet-apphost-pack-*|aspnetcore-*|netstandard-targeting-pack*| \
      libreoffice*|texlive*|gimp*|inkscape*|blender*|apache2*|nginx*|tomcat*|lighttpd*|caddy*| \
      postgresql|postgresql-[0-9]*|postgresql-client-[0-9]*|postgresql-common|postgresql-client-common| \
      mysql-server*|default-mysql-server*|mariadb-server*|redis-server|rabbitmq-server|mongodb*|memcached| \
      docker.io|docker-ce*|docker-buildx-plugin|docker-compose*|containerd*|moby-*|podman*|buildah*|skopeo| \
      terraform|kubectl|helm|ansible|packer|vagrant|virtualbox*|qemu-*|libvirt*|snapd| \
      rustc|cargo|rustfmt|clippy*|rust-*|libstd-rust-*|ghc*|libghc-*|cabal*|stack|alex|happy| \
      golang-go|golang-*|mingw-w64*|gcc-mingw-w64*|g++-mingw-w64*|android-sdk*|android-platform-tools*|google-android-*)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

is_core_toolcache_entry() {
  local tool_name="${1,,}"

  case "$tool_name" in
    java*|node*|git*|gh*|actions*|runner*)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

collect_optional_packages() {
  local destination_name="${1:-}"
  local package_status package query_output

  [[ "$destination_name" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] \
    || { printf 'Invalid package-array name.\n' >&2; return 2; }
  local -n destination_ref="$destination_name"
  destination_ref=()
  query_output="$(dpkg-query -W -f='${db:Status-Status}\t${binary:Package}\n' 2>/dev/null)" \
    || return 1

  while IFS=$'\t' read -r package_status package; do
    [[ "$package_status" == 'installed' && -n "$package" ]] || continue
    if is_optional_package "$package"; then
      destination_ref+=("$package")
    fi
  done <<< "$query_output"
}
