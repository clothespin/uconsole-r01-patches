# uconsole-r01-patches

The canonical patch series for running Linux 7.3.5 on the ClockworkPi uConsole with the
ClockworkPi R-01 module (Allwinner D1, single-core T-Head C906, RISC-V).

`series/` is *generated*, not authored. The design of record is `series/manifest.tsv` (which
patch owns which path and which hunks of it) plus `bodies/NNNN.txt` (each patch's prose). `regen.sh`
cuts the patches from two trees and refuses to write anything if the result would not reproduce
the measured delta exactly. CI (`.github/workflows/ci.yml`) checks on every push that the series
is well formed and that every patch applies, in order, to the pristine 7.3.5 release.
`regen.sh --check` and `regen.sh --verify`, run where the two trees are, prove two more things: the
series reproduces the tree it was cut from, and the patched tree builds `Image dtbs`. None of it
proves the kernel boots or that the panel lights up; that is `uconsole-r01-kernel-arch`'s CI and
the hardware.

## What it owns

* the 20-patch series and its ordering, at the granularity of individual hunks (0020, the
  I2C controller kept resumed through shutdown so the PMIC can power the board off, was added on
  2026-12-02 after `systemctl poweroff` left the board running about half the time);
* `regen.sh` and the checks that make the series reproducible from the two trees.

## What it must never contain

* a `.config` or any build product (the shipped config belongs to `uconsole-r01-kernel-arch`);
* a lab path, hostname or IP in a patch body, and no debugging debris: no `.orig`, `.config.old`,
  `.version`, no `R01DBG` prints, no `R01EXPERIMENT` marker, no empty `else` left from an
  experiment. Patch 0017 is a rewritten change, not a copied marker;
* an invented licence (`NOTICE-inheritance.md`).

## Layout

```
series/            manifest.tsv (the design of record), series (apply order),
                   NNNN-<slug>.patch (generated), .regen-state (what --check compares)
bodies/NNNN.txt    the prose of each patch: headers, what breaks without it, evidence
clean/tree-fixes.patch  debris removed from the measured tree before hunks are cut
compat/            upstream-versions.txt: the release and the tarball sha256 regen checks
ci/                exclude.txt: artifact patterns for the path audit
                   boot-config.fragment: the config the build gate merges onto defconfig
tools/             series.py (the generator), test_selectors.py (selector tests)
```

## Ordering invariants

The order is the point of the series; each of these is enforced, not documented.

1. **Every patch applies and builds on its own.** Each one is self-consistent: a patch that
   references a symbol or a DT property adds it itself. The DTS that instantiates a driver comes
   later, never earlier.
2. **Exactly one owner per hunk.** Two patches never claim the same hunk. For a shared path the
   manifest names hunks by `path@<hunk-id>`; adjacent added lines that must land in different
   patches are named by `path@<hunk-id>#k`, and the selected lines, in series order, must
   reproduce the hunk byte-for-byte.
3. **No patch may depend on a hunk a later patch adds**, and no hunk may be left unowned. Both
   would show up as a patch that does not apply in series order.
4. **Fixed headers.** `From`, `Date` and `Signed-off-by` come from the manifest, so regenerating
   twice gives byte-identical files and `--check` means "nobody hand-edited the result".

## Use

```
./regen.sh --pristine build/linux-7.3.5.tar.xz --tree /path/to/build/linux-7.3.5
./regen.sh --check  --pristine ... --tree ...      # nonzero if series/ was hand-edited
./regen.sh --audit  --pristine ... --tree ...      # report only; unassigned paths/hunks, debris
./regen.sh --verify --pristine ... --tree ... [--cross-compile .../riscv64-unknown-linux-gnu-]
python3 tools/test_selectors.py                    # the selector and line-split tests
```

`--tree` is read-only for the tools: it is a live build tree, so they copy the paths they need
and diff from that snapshot, and they report the build-output count they saw. Applying the series
to a release tree:

```
git am series/*.patch        # or: git apply series/*.patch
```

`VERIFY.md` is the transcript of the last acceptance run: the tarball digest diffed against, the
`git apply --check`, the `git am`, the byte-for-byte reproduction of the 27 changed paths, and the
build.

## Provenance and licence

Patches here are ours; the files they touch are the Linux kernel's. See
`NOTICE-inheritance.md` for which patches came from which earlier patch file, the upstream
attribution that has to survive regeneration, and the two licence gaps that are recorded rather
than papered over. `LICENSE` is the kernel release's own `COPYING`.
