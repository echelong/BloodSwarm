# Third-party notices

BloodSwarm original source code and original assets are licensed under GPL-3.0-or-later. The following third-party components are used at build time, run time or as design references. All listed licenses are compatible with GPL-3.0-or-later.

## Build toolchain and libraries

| Component | Version | License | Use |
|---|---|---|---|
| Blood compiler and standard libraries | 0.0.25 (pinned in `package.blood`) | MIT | Compiler, standard library, native UI package (`pkg/ui`, `ui.app`) |
| Clang / LLD | 23 (Fedora) | Apache-2.0 with LLVM exception | Native code generation and linking |
| wgpu-native | v29 | MIT OR Apache-2.0 (upstream wgpu) | GPU renderer shared library bundled as `libwgpu_native.so`; pulled in by Blood's UI stack |
| OpenSSL (`libssl`, `libcrypto`) | system package | Apache-2.0 | SHA-1/SHA-256 digests, secure randomness, TLS API declarations (no internet TLS path is enabled in this prerelease) |

The Blood UI dependencies `ui`, `ui.app` and their transitive packages are locked in `package.lock` and fetched from the Blood repository at the pinned commit.

## System runtime libraries (not bundled)

BloodSwarm links against the Fedora system libraries: glibc, Wayland client, XCB, xkbcommon, FreeType, HarfBuzz, Fontconfig, OpenSSL, and loads the Vulkan loader and a Vulkan driver at run time. Their licenses are those of the installed Fedora packages (for example MIT, BSD, Apache-2.0, LGPL-2.1-or-later, ISC). No proprietary code is bundled. The NVIDIA driver, if installed, is provided by the user's system and is not part of this project.

## Assets

- The BloodSwarm app mark (`assets/bloodswarm.svg` and `assets/icons/*.png`) is original artwork created for this project and is licensed GPL-3.0-or-later. It is a faceted ruby drop built from connected facets around a negative-space diamond.
- No external fonts, images or icon themes are fetched, embedded or redistributed. The interface uses local system fonts through Fontconfig.
- UI copy and visual design are original. BiglyBT is mentioned only as a feature reference; no BiglyBT code, artwork, name or affiliation is used or implied. The BloodSwarm name and icon are independent.

## Test-only tools

Development verification used locally installed Fedora tools (ImageMagick, Spectacle, kdotool, ydotool, Python/Pillow for image conversion, Git, GitHub CLI). None of these are runtime dependencies of BloodSwarm and none are redistributed.
