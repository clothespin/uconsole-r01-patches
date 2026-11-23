# VERIFY — the acceptance run

Transcript of the last full acceptance run, 2026-11-22 on the build host. Every block below is
output that was actually printed, not a summary of it: the blocks marked `log` are verbatim from
`regen.sh --verify`, `regen.sh --audit` or `tools/test_selectors.py`.

The claim this file supports is exactly R1's exit condition and no more: **the series applies to a
pristine 7.3.5 release in order and the patched tree builds `Image dtbs`**. It is not evidence that
the kernel boots, that the panel lights up or that the codec is audible — nothing here has been run
on the device, and per `docs/design-repos.md` §6 no artefact in this repo may claim it.

## Inputs

| input | value |
|---|---|
| release tarball | `$HOME/projects/uconsole-r01-arch/build/linux-7.3.5.tar.xz` |
| tarball sha256 | `8f293f83d54f0b7b9be56863ebc5e4ea79d73e530b4ae55c572be97ef39f0990` |
| digest recorded in `compat/upstream-versions.txt` | the same line, so the `--pristine` assertion passes on the digest and not on faith |
| release | `VERSION=7 PATCHLEVEL=3 SUBLEVEL=5`, asserted in both trees' `Makefile` before anything else runs |
| toolchain | `build/tc-prebuilt/bin/riscv64-unknown-linux-gnu-` (gcc 14/15, `-j24`) |
| series | 19 patches in `series/series` order + `clean/tree-fixes.patch` + `ci/boot-config.fragment` |

The exact command line, as run (one line; wrapped here only to fit):

```
TMPDIR=<scratch> R01_JOBS=24 ./regen.sh --verify \
  --pristine $HOME/projects/uconsole-r01-arch/build/linux-7.3.5.tar.xz \
  --tree     $HOME/projects/uconsole-r01-arch/build/linux-7.3.5 \
  --cross-compile $HOME/projects/uconsole-r01-arch/build/tc-prebuilt/bin/riscv64-unknown-linux-gnu-
```

The other two commands behind the audit section:

```
./regen.sh --audit --pristine <extracted 7.3.5> --tree $HOME/projects/uconsole-r01-arch/build/linux-7.3.5
./regen.sh --check --pristine <extracted 7.3.5> --tree $HOME/projects/uconsole-r01-arch/build/linux-7.3.5
```

`<scratch>` is a directory under the build host's home filesystem, not `/tmp`: the run extracts the
1.8 GB release, keeps a snapshot and builds a second tree, and `/tmp` here is a tmpfs with a per-uid
quota that has already killed runs of this task twice. `regen.sh` honours `TMPDIR` and removes what
it created; `--verify` deliberately keeps its scratch tree and prints the path.

## (a) The audit: 27 of 27, and the classes that are not in the series

```
log: regen.sh --audit
audit: 27 changed paths inside the exclude filter, 0 deleted, manifest owns 27
audit: hunk arch/riscv/kernel/traps.c @@ -167,6 +167,34 @@ ec72476d
...
audit: hunk arch/riscv/boot/dts/allwinner/Makefile @@ -9,3 +9,5 @@ d527beec
audit: hunk arch/riscv/boot/dts/allwinner/sun20i-d1-clockworkpi-uconsole-bt.dts @@ -0,0 +1,27 @@ 952025b8
audit: all 85 hunks have exactly one owner
```

87 lines in full: one summary line, one line per hunk of the 27 paths (85 hunks, each with its
hunk id), and the closing assertion. `0 deleted` is the "nothing removed" check; a path outside the
allowlist would have been printed as `audit: unassigned path …` and exited nonzero, and the process
exits nonzero if the filtered count is not exactly the manifest size.

The unfiltered pair of trees differs in far more than 27 paths, because one of them is a live build
tree. Grouping every changed path by the `ci/exclude.txt` class that covers it (first match, so the
groups plus the 27 account for everything exactly once):

```
log: grouping script over the same two trees
unfiltered changed paths: 8573
unfiltered deleted paths: 0
manifest paths: 27
manifest paths found in the changed set: 27
...
8546  assigned to an exclude class
   0  UNCOVERED (no pattern matches)
8573  = manifest paths in the changed set + exclude groups + uncovered
```

| class | patterns | paths | examples |
|---|---|---|---|
| compiler / kbuild outputs | 13 | 8160 | `*.o`, `*.cmd`, `*.a`, `*.tmp`, `*.lds`, `*.su` |
| top-level build products | 8 | 11 | `Image`, `System.map`, `vmlinux*`, `.config.old`, `.version` |
| generated trees | 8 | 284 | `include/config` (132), `arch/riscv/include/generated` (65), `*.dtb` (68), `dtbs-list`, `vdso*` |
| generated sources inside source trees | 10 | 24 | `*.asn1.[ch]`, `dtc-lexer.lex.c`, `dtc-parser.tab.*`, `*_names.h`, `ucs_*_table.h` |
| debris | 3 | 1 | `*.orig`, `*.rej`, `*~` |
| classes the first audit run exposed | 40 | 66 | `scripts/` host tools (18), `usr/initramfs*` (3), `purgatory.*` (2), `signing_key.x509`, `x509_certificate_list`, `devicetable-offsets.*` (2), `config_data*` (2), `*.dtb.S`, `.checked-atomic-*` (3) |
| **total** | **82** | **8546** | `0` uncovered |

The last row is why the audit is worth having. The design's original pattern list left 84 paths in
the filtered set because a live tree also carries `.checked-atomic-*`, `purgatory.*`,
`signing_key.x509`, the `scripts/` host binaries and the initramfs outputs; each added pattern names
an *artifact class*, never a source file, so the filtered count is still exactly the manifest.

**Count caveat.** The identity of the 27 and the filtered count (27) are stable across runs; the
total (8573) and the per-class numbers are not, because they count build outputs of a tree that is
rebuilt by other work. `lab/status/kernel-delta.md` records two diffs 20 minutes apart with
byte-identical blocks for all 27 hand-modified files and a different overall byte count. So: compare
the 27 and `uncovered: 0` between runs, not the 8573. `--check` compares `series/` byte-for-byte and
is the assertion that does not depend on the tree's build state at all.

## (b) `git am` of the whole series onto pristine 7.3.5

`regen.sh --verify` extracts the tarball into an empty scratch directory, makes it a git repository
with the release as the only commit, then applies the series **one patch at a time in
`series/series` order**, each first with `git apply --check` and then for real, and resets to the
release state before `git am --no-3way`:

```
log: regen.sh --verify
verify: work dir <scratch>/r01-verify.nyrw33g7
regen: extracting linux-7.3.5.tar.xz (sha256 8f293f83d54f0b7b9be56863ebc5e4ea79d73e530b4ae55c572be97ef39f0990)
verify: scratch clone at <scratch>/r01-verify.nyrw33g7/linux-7.3.5, release commit 987687f5263cd42605530d8cdbc3a41ed90c1d0d
verify: PASS git apply --check + apply, 19 patches in series order
verify: PASS reproduction after git apply, 27 paths byte-identical to the cleaned tree
verify: reset the scratch tree to the release state for git am
verify: PASS git am, 19 commits on the release commit 987687f linux-7.3.5 release, head c919da1 riscv: dts: allwinner: uconsole: add a Bluetooth-enabled variant
verify: PASS reproduction after git am, 27 paths byte-identical to the cleaned tree
```

19 commits for 19 patches, on top of the release commit, no rejects, no fuzz, and `git am` was
never given `--3way` — a rescue would have counted as a failure. `patch -p1` is not needed as a
fallback; `git apply --check` per patch is the same test without the commit machinery.

## (c) The patched tree builds `Image dtbs`

The release `defconfig` does not enable the drivers the series adds, so the gate merges
`ci/boot-config.fragment` (13 symbols), runs `olddefconfig`, asserts all 13 survived, and builds.
It then builds the directory of every owned path — derived from the manifest, so a patch that adds a
path adds its directory to the gate by itself:

```
log: regen.sh --verify (continued)
verify: PASS <scratch>/…/linux-7.3.5/scripts/kconfig/merge_config.sh -m arch/riscv/configs/defconfig …/ci/boot-config.fragment
verify: PASS make ARCH=riscv CROSS_COMPILE=…/riscv64-unknown-linux-gnu- olddefconfig
verify: PASS make ARCH=riscv CROSS_COMPILE=…/riscv64-unknown-linux-gnu- Image dtbs -j24
verify: 13 fragment symbol(s) hold the requested value in the built .config
verify: PASS make 12 owned-object directories
verify: artefact arch/riscv/boot/Image 25426432 bytes
verify: artefact arch/riscv/boot/dts/allwinner/sun20i-d1-clockworkpi-uconsole.dtb 24915 bytes
verify: artefact arch/riscv/boot/dts/allwinner/sun20i-d1-clockworkpi-uconsole-bt.dtb 24915 bytes
verify: PASS build (Image dtbs)
verify: scratch tree kept at <scratch>/r01-verify.nyrw33g7/linux-7.3.5
verify_exit=0
```

`Image dtbs` alone would not have compiled a line of the new drivers: `arch/riscv/configs/defconfig`
sets `CONFIG_DRM=m`, a tristate cannot be `=y` under a `=m` dependency, and `Image` does not build
modules. The two DRM symbols are therefore asked for as `=m` in the fragment, and the owned-directory
step compiles the objects directly. Objects confirmed in the verified tree (byte sizes as built):

```
drivers/gpu/drm/panel/panel-jadard-jd9365da-h3.o   432936
drivers/video/backlight/ocp8178_bl.o               10048
sound/soc/sunxi/sun20i-d1-codec-analog.o           20784
drivers/gpu/drm/sun4i/sun6i_mipi_dsi.o             33760
drivers/gpu/drm/sun4i/sun4i_tcon.o                 44392
drivers/power/supply/axp20x_ac_power.o             17376
drivers/phy/allwinner/phy-sun4i-usb.o              40808
drivers/clk/sunxi-ng/ccu-sun20i-d1.o               81800
arch/riscv/kernel/traps.o                          42808
```

`make modules` cannot stand in for that step, and this was measured rather than assumed: on this
release, `CONFIG_KVM=m` fails to compile `arch/riscv/kvm/vcpu.c` —

```
arch/riscv/kvm/vcpu.c:649:2: error: implicit declaration of function 'get_cpu_vector_context'; did you mean 'get_cpu_device'? [-Werror=implicit-function-declaration]
arch/riscv/kvm/vcpu.c:653:2: error: implicit declaration of function 'put_cpu_vector_context'; did you mean 'put_io_context'? [-Werror=implicit-function-declaration]
arch/riscv/kvm/vcpu.c:825:3: error: implicit declaration of function '__kvm_riscv_vector_restore'; did you mean '__kvm_riscv_fp_d_restore'? [-Werror=implicit-function-declaration]
```

— and `arch/riscv/kvm/vcpu.c` is byte-identical to the release (`cmp` clean, and it is not among the
27 changed paths), so this is the release's defect with the series absent, not a consequence of it.
Building the owned directories compiles the series' code and never enters `arch/riscv/kvm`.

## (d) Pristine → clean equality

The reproduction gate is stricter than "applies": after `git apply` and again after `git am`, every
one of the 27 paths must be byte-identical to pristine 7.3.5 with `clean/tree-fixes.patch` applied
to the snapshot the patches were cut from. Both runs printed `PASS reproduction … 27 paths
byte-identical to the cleaned tree` (in the block above). A difference would have been printed as a
unified diff of the offending path and the run would have exited nonzero.

This is what makes the series *the tree we run* rather than merely a tree that compiles: it says the
patches reproduce the delta exactly, including the debranded text (`R01DBG`/`R01EXPERIMENT` removed
by `clean/tree-fixes.patch`), and that no hunk was dropped, duplicated or silently reordered.

## (e) The selector split, and its negative tests

`arch/riscv/boot/dts/allwinner/Makefile` carries one added line per board and the path diff emits
both as a single hunk, so 0018 and 0019 split it by index: `Makefile@d527beec#1` and `#2`. The
assertion is that the picked indices of a hunk, in series order, are exactly `1..n`:

```
log: changing 0019's selector from #2 to #1 (a duplicate) and regenerating
regen: fatal: arch/riscv/boot/dts/allwinner/Makefile: hunk @@ -9,3 +9,5 @@ (d527beec) adds 2 line(s) but the selectors pick [1, 1]; the selected lines, in series order, must reproduce the hunk exactly
NEGATIVE_EXIT=2
```

Nothing was published: `series/` was not touched, and the half-built `series.tmp/` was never moved
into place. The unit tests cover the rest of the grammar without needing a kernel tree:

```
log: python3 tools/test_selectors.py
test_hunk_id_is_stable_and_sensitive ... ok
test_two_line_split_reproduces_the_hunk ... ok
test_index_past_the_last_added_line_fails ... ok
test_split_of_a_hunk_that_deletes_lines_fails ... ok
test_selected_lines_must_reproduce_the_hunk ... ok
test_ordered_split_is_accepted ... ok
test_unknown_hunk_id_fails ... ok
test_whole_path_beats_no_one_and_two_owners_are_rejected ... ok
Ran 8 tests ... OK
```

and `regen.sh --check` regenerates into a temporary directory and compares every produced file byte
for byte with `series/`, so a patch edited by hand in `series/` is a failing check (`log: check:
series/ is byte-identical to a fresh regeneration (22 files compared)`).

## What this run does not prove

* That the kernel boots, that the DSI panel lights up, that the codec is audible, that Bluetooth
  associates. None of it was measured here; the board was not touched.
* That the shipped configuration is buildable — `ci/boot-config.fragment` is a gate fragment, and
  the shipped config is `uconsole-r01-kernel-arch`'s.
* That the `Image` fits the boot partition, or that `boot.scr` selects the `-bt` device tree; that
  is the packaging repo's check.
* Anything about `patch -p1` on a non-git consumer beyond "the series is plain unified diff with
  `a/`…`b/` prefixes", which `git apply --check` exercises but a `patch` run would not.
