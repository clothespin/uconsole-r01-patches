# Licence inheritance

This repo ships patches, not source. Every patch here is a diff against the Linux kernel
release 7.3.5, so every hunk edits or adds a file inside the kernel tree. The licensing of this
repo is therefore *inherited*, not chosen:

* The kernel is `GPL-2.0 WITH Linux-syscall-note` (`LICENSE` is the release's own `COPYING`,
  copied byte-for-byte; sha256 `fb5a425bd3b3cd6071a3a9aff9909a859e7c1158d54d32e07658398cd67eb6a0`).
* No licence is asserted for the patch files themselves beyond that inheritance. Nothing here
  adds an SPDX identifier to a file, re-licenses a hunk, or claims authorship of upstream code.
* Added files keep the SPDX line they have in the tree they were cut from, and those lines differ
  (`GPL-2.0+`, `GPL-2.0`, `GPL-2.0+ OR MIT` for the board DTS, `GPL-2.0-only OR BSD-2-Clause`
  for the binding). The series reproduces the measured tree byte-for-byte, so those lines were
  carried, not re-chosen.
* gpl-2.0 text shipped is the kernel's; gpl-2.0-only material (the codec YAML) is covered by the
  same `COPYING` plus its own SPDX dual-licence option, which the YAML already states.

## Where the content comes from

This is the mapping the series uses from each patch to where its content came from: either new
in this project, or one of the project's earlier patch files, which the series replaced and which
are named here only as provenance. `series/manifest.tsv` column `from` is the same data.

| patches | source |
|---|---|
| 0001-0005, 0011-0013, 0017, 0019 | new in this project: the change is ours and had no earlier patch file |
| 0006-0010 | `patches/mainline-d1-uconsole-audio.patch` (5 hunks in `ccu-sun20i-d1.c`, the codec bindings, the codec driver, the D1 dtsi) |
| 0014, 0015 | `patches/mainline-d1-lcd-b79-to-b81.patch` (DSI vblank/mod-clock, crtc, TCON timing path) |
| 0016 | `patches/mainline-d1-lcd-orientation.patch` (the `rotation` handling of the DSI host) |
| 0018 | the DTS hunks of all three of the above, merged into one board file |

## Attribution that must survive regeneration

The audio source file opens with this provenance, and it is the one piece of attribution in the
whole set that names an upstream author:

> Based on Maksim Kiselev's D1/T113s codec series (2023-08-05) from
> OpenWrt 25.12.
>
> Link: https://patchew.org/linux/20230805180506.718364-1-bigunclemax%40gmail.com/

It belongs to patches 0006-0010 and to 0018's codec-related DTS hunks.

## Known gaps, not resolved here

* `patches/mainline-d1-lcd-b79-to-b81.patch` and `patches/mainline-d1-lcd-orientation.patch` have
  **no header**: no author, no description, no licence statement. Their hunks inherit GPL-2.0 by
  being edits to GPL-2.0 files, which is all that can be said from the evidence. Patches 0014,
  0015, 0016 and part of 0018 derive from them. If an author is later established, it belongs in
  those four patch bodies, not here.
* `build/linux-7.3.5.tar.xz` has no recorded download URL.
  `compat/upstream-versions.txt` records the digest that was measured from the lab copy, which is
  enough to prove two people diff against the same bytes and not enough to prove the bytes came
  from kernel.org.
