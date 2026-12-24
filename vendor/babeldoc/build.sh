#!/bin/sh
# Builds the patched BabelDOC wheel next to this script, from the PyPI source release plus booktrans.patch.
# Needs cargo (https://rustup.rs), uv, git and curl. Only whoever changes the patch runs this;
# `uv sync` installs the committed wheel.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
url=https://files.pythonhosted.org/packages/c8/f7/2f5985d792e5ff6539e35e6070874353f0359dc1e240a7869ea84c6e5c3b/babeldoc-0.8.2.tar.gz
sha256=c60e167d9a67bc6a6c44dc9d2487f40e4e0a76126f1579edd63634ce51abb1d5

work=$(mktemp -d "${TMPDIR:-/tmp}/babeldoc-build.XXXXXX")
trap 'rm -rf "$work"' EXIT
curl -fsSLo "$work/sdist.tar.gz" "$url"
echo "$sha256  $work/sdist.tar.gz" | shasum -a 256 -c -
tar -xzf "$work/sdist.tar.gz" -C "$work"
src="$work/babeldoc-0.8.2"
# The ceiling stops git from treating a repository above $work as the patch's root, which skips every hunk.
(cd "$src" && GIT_CEILING_DIRECTORIES="$work" git apply "$here/booktrans.patch")

# rustc writes source paths into panic messages; without the remaps the wheel carries the builder's home folder.
US=$(printf '\037')
export CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=$src=/babeldoc${US}--remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=/cargo${US}--remap-path-prefix=${RUSTUP_HOME:-$HOME/.rustup}=/rustup${US}-C${US}link-arg=-Wl,-S"
export MACOSX_DEPLOYMENT_TARGET=11.0
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$work/target}"
# The linker removes debug symbols, including archive paths, without the invalid string-table alignment
# produced by post-link stripping. Cargo and maturin must not strip the finished library again.
export CARGO_PROFILE_RELEASE_STRIP=none
(cd "$src" && uvx --from maturin==1.15.0 maturin build --release --locked -o "$work/dist")

cp "$work"/dist/*.whl "$here/"
shasum -a 256 "$here"/*.whl
echo "Now point [tool.uv.sources] in pyproject.toml at the new wheel and run uv lock, which records its hash."
