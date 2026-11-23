#!/usr/bin/env python3
"""Generate and check the uconsole-r01 kernel patch series.

The design of record is docs/design-patches.md in the lab tree.  This file is the
implementation of its section 5 (regen.sh contract) and section 6 (verification):

  series/manifest.tsv   hand-authored: numbering, subjects, path/hunk ownership,
                        provenance, sign-off, mail date and From hash
  bodies/NNNN.txt       hand-authored: the patch body (what breaks without it)
  clean/tree-fixes.patch  the debris scrub applied to the --tree snapshot before
                        any hunk is cut (the design's section 3.2)
  series/               generated: NNNN-<slug>.patch, series, .regen-state

Every path reaches a patch only through the manifest, so a build output cannot
enter the series even if the tree diff would have produced it.
"""

import argparse
import atexit
import difflib
import fnmatch
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SUBSYSTEMS = (
    "riscv: dts", "riscv", "mfd", "power", "mmc", "phy", "clk",
    "ASoC", "drm/sun4i", "drm/panel", "video",
)
FORBIDDEN = re.compile(r"R01DBG|R01EXPERIMENT|XXX|TODO|/home/|\.orig|\.config")
DEBRIS = ("*.orig", "*.rej", "*~")


class Fatal(Exception):
    pass


def fatal(msg):
    raise Fatal(msg)


def say(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- small helpers

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read()


def lines_of(path):
    """File content as a list of lines, each keeping its newline; [] if absent."""
    if not os.path.exists(path):
        return None
    return read_text(path).splitlines(keepends=True)


def run(cmd, cwd=None, env=None, capture=True):
    p = subprocess.run(cmd, cwd=cwd, env=env,
                       stdout=subprocess.PIPE if capture else None,
                       stderr=subprocess.STDOUT if capture else None,
                       text=True)
    return p.returncode, (p.stdout or "")


# ---------------------------------------------------------------- unified diff

def unified(prefix_a, prefix_b, a_lines, b_lines):
    """Unified diff with a/ b/ headers and 3 lines of context.

    a_lines is None for a file the pristine tree does not have, which produces
    the /dev/null header git uses for an added file.
    """
    return list(difflib.unified_diff(
        a_lines or [], b_lines or [],
        fromfile="/dev/null" if a_lines is None else prefix_a,
        tofile=prefix_b,
        n=3,
    ))


def split_hunks(diff_lines):
    """[(header, [body lines])] for a diff without file headers."""
    hunks = []
    header, body = None, []
    for line in diff_lines:
        if line.startswith("@@"):
            if header is not None:
                hunks.append((header, body))
            header, body = line.rstrip("\n"), []
        elif header is not None:
            body.append(line)
    if header is not None:
        hunks.append((header, body))
    return hunks


def hunk_id(header, body):
    """First 8 hex of the SHA-1 of the @@ header plus the +/- lines, no fuzzing.

    Any edit to the hunk changes the id, so a selector cannot be silently
    reassigned to a different change.
    """
    data = [header] + [l.rstrip("\n") for l in body if l[:1] in "+-"]
    return hashlib.sha1(("\n".join(data) + "\n").encode()).hexdigest()[:8]


RE_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_hunk(header, body):
    m = RE_HUNK.match(header)
    if not m:
        fatal(f"unparsable hunk header: {header}")
    old_start = int(m.group(1))
    old_count = 1 if m.group(2) is None else int(m.group(2))
    new_start = int(m.group(3))
    new_count = 1 if m.group(4) is None else int(m.group(4))
    old = []
    new = []
    for line in body:
        tag, text = line[:1], line[1:]
        if tag == " ":
            old.append(text)
            new.append(text)
        elif tag == "-":
            old.append(text)
        elif tag == "+":
            new.append(text)
        elif tag == "\\":          # "\ No newline at end of file"
            if old:
                old[-1] = old[-1].rstrip("\n")
            if new:
                new[-1] = new[-1].rstrip("\n")
        else:
            fatal(f"unexpected diff line {line!r} in hunk {header}")
    if len(old) != old_count or len(new) != new_count:
        fatal(f"hunk {header} declares {old_count}/{new_count} lines but carries "
              f"{len(old)}/{len(new)}")
    return old_start, old, new


def apply_hunks(base, hunks, path):
    """Apply hunks (in file order) to base with no fuzz.

    The hunks were cut against the pristine file; by the time a later patch on
    the same path is cut, earlier patches have moved the line numbers.  So each
    hunk is located by exact text match at the recorded offset, then by a
    bounded outward search -- offsets are accepted, approximations are not.
    """
    current = list(base)
    delta = 0
    for idx, (header, body) in enumerate(hunks):
        old_start, old, new = parse_hunk(header, body)
        want = old_start - 1 + delta
        pos = find_block(current, old, want)
        if pos is None:
            pos = find_block_near(current, old, want, 400)
        if pos is None:
            fatal(f"{path}: hunk {header} (#{idx + 1} of {len(hunks)}) does not "
                  f"apply to the current tree; the tree moved under the series")
        current[pos:pos + len(old)] = new
        delta += len(new) - len(old)
    return current


def find_block(hay, needle, pos):
    if pos < 0 or pos + len(needle) > len(hay):
        return None
    return pos if hay[pos:pos + len(needle)] == needle else None


def find_block_near(hay, needle, pos, radius):
    if not needle:
        return max(0, min(pos, len(hay)))
    for off in range(1, radius + 1):
        for cand in (pos - off, pos + off):
            found = find_block(hay, needle, cand)
            if found is not None:
                return found
    return None


# ---------------------------------------------------------------- manifest

def load_manifest(path):
    rows = []
    for lineno, raw in enumerate(read_text(path).splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        cols = raw.split("\t")
        if len(cols) != 7:
            fatal(f"{path}:{lineno}: expected 7 tab-separated columns, got {len(cols)}")
        n, subject, paths, provenance, sob, date, commit = cols
        if not re.fullmatch(r"\d{4}", n):
            fatal(f"{path}:{lineno}: number {n!r} is not four digits")
        owned = []
        for item in paths.split():
            item = item.strip()
            if not item:
                continue
            if "@" in item:
                rel, sels = item.split("@", 1)
                owned.append((rel, parse_selectors(rel, sels, f"{path}:{lineno}")))
            else:
                owned.append((item, None))
        rows.append(dict(n=n, subject=subject, paths=owned, provenance=provenance,
                         sob=sob, date=date, commit=commit, line=lineno))
    if not rows:
        fatal(f"{path}: empty manifest")
    numbers = [r["n"] for r in rows]
    want = [f"{i:04d}" for i in range(1, len(rows) + 1)]
    if numbers != want:
        fatal(f"{path}: numbering must be contiguous {want[0]}..{want[-1]}, "
              f"got {' '.join(numbers)}")
    return rows


def parse_selectors(rel, spec, where):
    """`hid+hid` or `hid#k` -> [(hid, k|None)]; k selects one added line."""
    out = []
    for token in spec.split("+"):
        if not token:
            fatal(f"{where}: empty hunk selector in {rel}@{spec}")
        if "#" in token:
            hid, k = token.split("#", 1)
            if not re.fullmatch(r"[0-9a-f]{8}", hid):
                fatal(f"{where}: {rel}@{token}: hunk id must be 8 lowercase hex")
            if not k.isdigit() or int(k) < 1:
                fatal(f"{where}: {rel}@{token}: #k must be a 1-based added-line "
                      f"index")
            out.append((hid, int(k)))
        else:
            if not re.fullmatch(r"[0-9a-f]{8}", token):
                fatal(f"{where}: {rel}@{token}: hunk id must be 8 lowercase hex")
            out.append((token, None))
    return out


def added_lines(body):
    return [l[1:] for l in body if l.startswith("+")]


def sub_hunk(header, body, k, rel, n):
    """The hunk restricted to its k-th added line (a pure-addition hunk only).

    The k-th line has to land after the k-1 lines the earlier patches already
    inserted at the same point, so the sub-hunk's old block is the context plus
    those earlier lines and the new block adds this one line after them.
    """
    adds = added_lines(body)
    if not adds:
        fatal(f"{rel}: patch {n} uses @{hunk_id(header, body)}#{k} but the hunk "
              f"adds no lines")
    if any(l.startswith("-") for l in body):
        fatal(f"{rel}: patch {n} uses @{hunk_id(header, body)}#{k}, a line split of "
              f"a hunk that also deletes lines; #k is only defined for pure "
              f"additions")
    if k > len(adds):
        fatal(f"{rel}: patch {n} selects added line #{k} of {hunk_id(header, body)}, "
              f"which adds only {len(adds)} line(s)")
    old_start = int(RE_HUNK.match(header).group(1))
    old_block, pos, seen, kth = [], None, 0, None
    for line in body:
        if line.startswith("+"):
            seen += 1
            if seen < k:
                # already in the file when this patch is cut: context, not addition
                old_block.append(" " + line[1:])
            elif seen == k:
                pos, kth = len(old_block), line
        else:
            old_block.append(line)
    new_block = old_block[:pos] + [kth] + old_block[pos:]
    # Keep the section heading ("@@ ... @@ <nearest symbol>") as the diff had it.
    heading = RE_HUNK.match(header).string[RE_HUNK.match(header).end():]
    new_header = (f"@@ -{old_start},{len(old_block)} "
                  f"+{old_start},{len(new_block)} @@{heading}")
    return new_header, list(new_block)


def manifest_paths(rows):
    seen = []
    for row in rows:
        for p, _ in row["paths"]:
            if p not in seen:
                seen.append(p)
    return seen


# ---------------------------------------------------------------- trees

def resolve_pristine(src, workdir):
    """Return (path to extracted pristine tree, sha256 of the tarball or None)."""
    if os.path.isdir(src):
        return src, None
    if not os.path.isfile(src):
        fatal(f"--pristine {src}: not a file or directory")
    digest = sha256_file(src)
    recorded = None
    for line in read_text(os.path.join(REPO, "compat/upstream-versions.txt")).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        ver, sha = line.split()[:2]
        if ver == "7.3.5":
            recorded = sha
    if recorded and digest != recorded:
        fatal(f"--pristine: sha256 {digest} does not match the recorded 7.3.5 "
              f"release {recorded}")
    dest = os.path.join(workdir, "pristine")
    os.makedirs(dest, exist_ok=True)
    say(f"regen: extracting {os.path.basename(src)} (sha256 {digest})")
    with tarfile.open(src) as tf:
        tf.extractall(dest, filter="data")
    entries = [e for e in os.listdir(dest) if os.path.isdir(os.path.join(dest, e))]
    if len(entries) != 1:
        fatal(f"--pristine: expected one top-level directory, found {entries}")
    return os.path.join(dest, entries[0]), digest


def tree_version(tree):
    text = read_text(os.path.join(tree, "Makefile"))
    ver = {}
    for line in text.splitlines()[:10]:
        m = re.match(r"^(VERSION|PATCHLEVEL|SUBLEVEL|EXTRAVERSION)\s*=\s*(\S*)", line)
        if m:
            ver[m.group(1)] = m.group(2)
    return f"{ver.get('VERSION')}.{ver.get('PATCHLEVEL')}.{ver.get('SUBLEVEL')}"


def load_excludes():
    pats = []
    for line in read_text(os.path.join(REPO, "ci/exclude.txt")).splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            pats.append(line)
    return pats


def excluded(rel, pats):
    base = os.path.basename(rel)
    for pat in pats:
        if pat.endswith("/"):
            if rel == pat[:-1] or rel.startswith(pat):
                return True
            continue
        if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(base, pat):
            return True
    return False


def walk_files(root, pats):
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir
        keep = []
        for d in dirnames:
            rel = f"{rel_dir}/{d}" if rel_dir else d
            if not excluded(rel, pats):
                keep.append(d)
        dirnames[:] = sorted(keep)
        for name in filenames:
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if excluded(rel, pats) or name in DEBRIS:
                continue
            out[rel] = os.path.join(dirpath, name)
    return out


def audit(pristine, tree, pats):
    """(changed, deleted) paths between the two trees under the exclude filter."""
    p_files = walk_files(pristine, pats)
    t_files = walk_files(tree, pats)
    changed, deleted = [], []
    for rel, tpath in t_files.items():
        ppath = p_files.get(rel)
        if ppath is None:
            changed.append(rel)
        elif os.path.getsize(tpath) != os.path.getsize(ppath) or \
                sha256_file(tpath) != sha256_file(ppath):
            changed.append(rel)
    for rel in p_files:
        if rel not in t_files:
            deleted.append(rel)
    return sorted(changed), sorted(deleted)


def snapshot(tree, paths, workdir):
    """Copy the owned paths out of the live build tree (which is never written)."""
    snap = os.path.join(workdir, "clean")
    for rel in paths:
        src = os.path.join(tree, rel)
        dst = os.path.join(snap, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.exists(src):
            shutil.copyfile(src, dst)
    return snap


def apply_tree_fixes(snap, path):
    """Apply clean/tree-fixes.patch to the snapshot, no fuzz (git apply has none)."""
    rc, out = run(["git", "apply", "--check", "-p1", path], cwd=snap)
    if rc != 0:
        fatal(f"clean/tree-fixes.patch does not apply to the --tree snapshot:\n{out}")
    rc, out = run(["git", "apply", "-p1", path], cwd=snap)
    if rc != 0:
        fatal(f"clean/tree-fixes.patch failed to apply:\n{out}")


# ---------------------------------------------------------------- generation

def load_body(n):
    path = os.path.join(REPO, "bodies", f"{n}.txt")
    if not os.path.isfile(path):
        fatal(f"bodies/{n}.txt: missing patch body")
    text = read_text(path).replace("\r\n", "\n").strip("\n")
    if not text:
        fatal(f"bodies/{n}.txt: empty patch body")
    return text.split("\n")


def slug(subject):
    s = subject.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


def diffstat(per_path):
    rows = []
    total_add = total_del = 0
    for path, adds, dels in per_path:
        total_add += adds
        total_del += dels
        n = adds + dels
        bar = "+" * adds + "-" * dels
        if len(bar) > 60:
            bar = "+" * round(adds * 60 / n) + "-" * (60 - round(adds * 60 / n))
        rows.append(f" {path} | {n} {bar}")
    files = len(per_path)
    plural = "" if files == 1 else "s"
    rows.append(f" {files} file{plural} changed, {total_add} insertion"
                f"{'' if total_add == 1 else 's'}(+), {total_del} deletion"
                f"{'' if total_del == 1 else 's'}(-)")
    return rows


def build_inventory(rows, pristine, snap):
    """Pristine->clean hunks for every manifest path, with their hunk ids."""
    inv = {}
    for rel in manifest_paths(rows):
        base = lines_of(os.path.join(pristine, rel))
        clean = lines_of(os.path.join(snap, rel))
        if base is None and clean is None:
            fatal(f"{rel}: path is in the manifest but in neither tree")
        inv[rel] = {
            "new": base is None,
            "hunks": split_hunks(unified(f"a/{rel}", f"b/{rel}", base, clean)),
            "clean": clean,
        }
    return inv


def validate_claims(rows, inv):
    """Assertions 3, 4 and 5: every hunk of every path has exactly one owner."""
    owners = {}
    for row in rows:
        for rel, sels in row["paths"]:
            owners.setdefault(rel, []).append((row["n"], sels))
    for rel, who in owners.items():
        if len(who) > 1 and any(sels is None for _, sels in who):
            fatal(f"{rel}: shared by patches {', '.join(n for n, _ in who)} but "
                  f"not every row carries @<hunk-id> selectors")

    for rel, entries in owners.items():
        ids = [hunk_id(h, b) for h, b in inv[rel]["hunks"]]
        claims = {hid: [] for hid in ids}
        for n, sels in entries:
            if sels is None:
                for hid in ids:
                    claims[hid].append((n, None))
            else:
                for hid, k in sels:
                    if hid not in claims:
                        fatal(f"{rel}: patch {n} selector @{hid} matches no hunk of "
                              f"the pristine->clean diff (have: "
                              f"{' '.join(sorted(set(ids)))})")
                    claims[hid].append((n, k))
        for hid in ids:
            got = claims[hid]
            hdr, body = next((h, b) for h, b in inv[rel]["hunks"] if hunk_id(h, b) == hid)
            if not got:
                fatal(f"{rel}: hunk {hdr} ({hid}) is unassigned; a new change in "
                      f"the tree needs a manifest row")
            if all(k is None for _, k in got):
                if len(got) != 1:
                    fatal(f"{rel}: hunk {hdr} ({hid}) is claimed whole by "
                          f"{len(got)} patches ({', '.join(n for n, _ in got)})")
                continue
            if any(k is None for _, k in got):
                fatal(f"{rel}: hunk {hdr} ({hid}) is claimed whole by one patch and "
                      f"line-by-line by another; use one form")
            ordered = [k for _, k in sorted(got, key=lambda x: x[1])]
            adds = added_lines(body)
            if ordered != list(range(1, len(adds) + 1)):
                fatal(f"{rel}: hunk {hdr} ({hid}) adds {len(adds)} line(s) but the "
                      f"selectors pick {ordered}; the selected lines, in series "
                      f"order, must reproduce the hunk exactly")
    return owners


def build_series(rows, pristine, snap, out):
    """Cut every patch into out/; returns the ordered list of filenames."""
    total = len(rows)
    inv = build_inventory(rows, pristine, snap)
    validate_claims(rows, inv)
    state = {rel: lines_of(os.path.join(pristine, rel)) for rel in inv}

    last_owner = {}
    for idx, row in enumerate(rows):
        for rel, _ in row["paths"]:
            last_owner[rel] = idx

    emitted = []
    for idx, row in enumerate(rows):
        per_path = []
        chunks = []
        for rel, sels in row["paths"]:
            if sels is None:
                hunks = inv[rel]["hunks"]
            else:
                by_id = {hunk_id(h, b): (h, b) for h, b in inv[rel]["hunks"]}
                hunks = []
                for hid, k in sels:
                    h, b = by_id[hid]
                    hunks.append((h, b) if k is None else sub_hunk(h, b, k, rel, row["n"]))
            if not hunks:
                fatal(f"{rel}: patch {row['n']} selected no hunk")
            base = state[rel]
            new = apply_hunks(base or [], hunks, rel)
            diff = unified(f"a/{rel}", f"b/{rel}", base, new)
            if not diff:
                fatal(f"{rel}: patch {row['n']} would emit an empty diff")
            adds = sum(1 for l in diff if l.startswith("+") and not l.startswith("+++"))
            dels = sum(1 for l in diff if l.startswith("-") and not l.startswith("---"))
            per_path.append((rel, adds, dels))
            if inv[rel]["new"] and not base:
                chunks.append(f"diff --git a/{rel} b/{rel}\n"
                              f"new file mode 100644\n" + "".join(diff))
            else:
                chunks.append(f"diff --git a/{rel} b/{rel}\n" + "".join(diff))
            state[rel] = new

        # Assertion 2, end to end: once the last owner of a path has run, the
        # series state must equal the cleaned tree.
        for rel, _ in row["paths"]:
            if last_owner[rel] == idx and state[rel] != inv[rel]["clean"]:
                fatal(f"{rel}: after patch {row['n']} the series state differs from "
                      f"the cleaned tree; ownership is incomplete")

        name = f"{row['n']}-{slug(row['subject'])}.patch"
        emitted.append(name)
        header = [f"From {row['commit']} Mon Sep 17 00:00:00 2001",
                  f"From: {row['sob']}",
                  f"Date: {row['date']}",
                  f"Subject: [PATCH {row['n']}/{total}] {row['subject']}",
                  ""]
        header += load_body(row["n"])
        header += ["", f"Signed-off-by: {row['sob']}", "---"]
        header += diffstat(per_path)
        header.append("")
        with open(os.path.join(out, name), "w", encoding="utf-8",
                  errors="surrogateescape", newline="") as f:
            f.write("\n".join(header) + "\n")
            f.write("".join(chunks))

    index = ["# uconsole-r01 series - apply order is the line order",
             "# generated by regen.sh from series/manifest.tsv; do not edit"]
    index += emitted
    with open(os.path.join(out, "series"), "w") as f:
        f.write("\n".join(index) + "\n")
    return emitted, inv


# ---------------------------------------------------------------- assertions

def check_subjects(rows):
    for row in rows:
        subj = row["subject"]
        if len(subj) > 72:
            fatal(f"patch {row['n']}: subject is {len(subj)} chars (max 72)")
        if subj.rstrip().endswith("."):
            fatal(f"patch {row['n']}: subject ends with a period")
        if not any(subj.startswith(s + ": ") for s in SUBSYSTEMS):
            fatal(f"patch {row['n']}: subject {subj!r} does not start with an "
                  f"allowed subsystem ({', '.join(SUBSYSTEMS)})")
        if not re.match(r"^[a-z]", subj.split(":")[-1].strip()):
            fatal(f"patch {row['n']}: summary does not start lowercase: {subj!r}")


def check_series_text(out):
    """Assertions 7 and 9 over every generated file.

    Assertion 7 is applied to what the series *adds* -- the mail header and body
    and the '+' lines of every diff.  Context and '-' lines are the release's own
    text, byte for byte, so they cannot carry a leak from this work; upstream's
    own TODO comments sit in that text and are not ours to edit.
    """
    for name in sorted(os.listdir(out)):
        path = os.path.join(out, name)
        if not os.path.isfile(path):
            continue
        text = read_text(path)
        if "\r" in text:
            fatal(f"{name}: contains CR (CRLF line endings)")
        in_diff = False
        for lineno, line in enumerate(text.splitlines(), 1):
            if line.startswith("diff --git "):
                in_diff = True
            added = not in_diff or (line.startswith("+") and
                                    not line.startswith("+++"))
            if not added:
                continue
            m = FORBIDDEN.search(line)
            if m:
                fatal(f"{name}:{lineno}: debris/leak {m.group(0)!r} in "
                      f"{line.strip()[:120]}")
            if line.startswith("+") and line != line.rstrip():
                fatal(f"{name}:{lineno}: trailing whitespace on an added line")


# ---------------------------------------------------------------- state

def write_state(out, digest, snap_id, changed, deleted, inventory, rows):
    lines = [f"pristine_sha256 {digest or 'unknown'}",
             "pristine_version 7.3.5",
             f"tree_snapshot_id {snap_id}",
             f"audit_changed {len(changed)}",
             f"audit_deleted {len(deleted)}",
             f"series_paths {len(inventory)}"]
    for row in rows:
        parts = []
        for rel, sels in row["paths"]:
            total = len(inventory[rel]["hunks"])
            if sels is None:
                parts.append(f"{rel}=all({total})")
            else:
                picked = "+".join(h if k is None else f"{h}#{k}" for h, k in sels)
                parts.append(f"{rel}={picked}")
        lines.append(f"patch {row['n']} " + " ".join(parts))
    with open(os.path.join(out, ".regen-state"), "w") as f:
        f.write("\n".join(lines) + "\n")


def inventory_of(rows, pristine, snap):
    out = {}
    for rel in manifest_paths(rows):
        base = lines_of(os.path.join(pristine, rel))
        clean = lines_of(os.path.join(snap, rel))
        out[rel] = {"hunks": split_hunks(unified(f"a/{rel}", f"b/{rel}", base, clean))}
    return out


def snap_id(snap, paths):
    h = hashlib.sha256()
    for rel in paths:
        h.update(rel.encode())
        h.update(b"\0")
        p = os.path.join(snap, rel)
        h.update(sha256_file(p).encode() if os.path.exists(p) else b"absent")
        h.update(b"\n")
    return h.hexdigest()[:16]


# ---------------------------------------------------------------- commands

def prepare(args):
    rows = load_manifest(args.manifest)
    paths = manifest_paths(rows)
    workdir = tempfile.mkdtemp(prefix="r01-regen.")
    # When --pristine is a tarball this holds a full 1.8 GB extraction, and the
    # snapshot lives here too; leaving it behind on a build host with a tmpfs
    # /tmp is how a regeneration run meets the per-uid quota on the next one.
    atexit.register(shutil.rmtree, workdir, True)
    pristine, digest = resolve_pristine(args.pristine, workdir)
    if not os.path.isdir(args.tree):
        fatal(f"--tree {args.tree}: not a directory")
    if tree_version(pristine) != "7.3.5":
        fatal(f"--pristine: Makefile says {tree_version(pristine)}, expected 7.3.5")
    if tree_version(args.tree) != "7.3.5":
        fatal(f"--tree: Makefile says {tree_version(args.tree)}, expected 7.3.5")

    # Assertion 2: every manifest path exists in the tree (a path that is only
    # in the release is a deletion and has no owner here).
    for rel in paths:
        if not os.path.exists(os.path.join(args.tree, rel)):
            fatal(f"{rel}: missing from the --tree")
    snap = snapshot(args.tree, paths, workdir)
    apply_tree_fixes(snap, os.path.join(REPO, "clean/tree-fixes.patch"))
    for rel in paths:
        if lines_of(os.path.join(pristine, rel)) == lines_of(os.path.join(snap, rel)):
            fatal(f"{rel}: the tree diff for this path is empty; the tree has "
                  f"already reverted it")

    # Assertion 6: the audit count and the nothing-else set.
    pats = load_excludes()
    changed, deleted = audit(pristine, args.tree, pats)
    if deleted:
        fatal("the tree deletes paths the filter does not cover: "
              + ", ".join(deleted[:10]))
    if len(changed) != len(paths):
        extra = [p for p in changed if p not in paths]
        missing = [p for p in paths if p not in changed]
        detail = []
        if extra:
            detail.append("unassigned: " + ", ".join(extra[:10]))
        if missing:
            detail.append("unchanged: " + ", ".join(missing[:10]))
        fatal(f"audit: the filtered tree diff has {len(changed)} paths, the "
              f"manifest has {len(paths)}; " + "; ".join(detail))
    return rows, pristine, digest, snap, changed, deleted


def cmd_regen(args):
    rows, pristine, digest, snap, changed, deleted = prepare(args)
    out = args.out
    tmp = out.rstrip("/") + ".tmp"
    if os.path.isdir(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp)
    shutil.copyfile(args.manifest, os.path.join(tmp, "manifest.tsv"))
    emitted, inventory = build_series(rows, pristine, snap, tmp)
    check_subjects(rows)
    write_state(tmp, digest, snap_id(snap, manifest_paths(rows)), changed,
                deleted, inventory, rows)
    check_series_text(tmp)
    old = out.rstrip("/") + ".old"
    if os.path.isdir(old):
        shutil.rmtree(old)
    if os.path.isdir(out):
        os.rename(out, old)
    os.rename(tmp, out)
    if os.path.isdir(old):
        shutil.rmtree(old)
    say(f"regen: wrote {len(emitted)} patches + series + .regen-state to {out}/")
    say(f"regen: {len(inventory)} paths, {sum(len(v['hunks']) for v in inventory.values())} hunks, "
        f"audit {len(changed)} changed / {len(deleted)} deleted paths")
    return 0


def cmd_check(args):
    """Regenerate into a temp dir and compare byte-for-byte against the repo."""
    tmpdir = tempfile.mkdtemp(prefix="r01-check.")
    try:
        gen = os.path.join(tmpdir, "series")
        os.makedirs(gen)
        rows, pristine, digest, snap, changed, deleted = prepare(args)
        shutil.copyfile(args.manifest, os.path.join(gen, "manifest.tsv"))
        build_series(rows, pristine, snap, gen)
        check_subjects(rows)
        write_state(gen, digest, snap_id(snap, manifest_paths(rows)), changed,
                    deleted, inventory_of(rows, pristine, snap), rows)
        check_series_text(gen)
        rc = 0
        diffstats = []
        committed = args.out
        want = sorted(os.listdir(committed)) if os.path.isdir(committed) else []
        got = sorted(os.listdir(gen))
        for name in sorted(set(want) | set(got)):
            a = os.path.join(committed, name)
            b = os.path.join(gen, name)
            if not os.path.exists(b):
                say(f"check: {name} is in the repo but not produced by regen "
                    f"(hand-added)")
                rc = 1
                continue
            if not os.path.exists(a):
                say(f"check: {name} is produced by regen but missing from the repo")
                rc = 1
                continue
            ta, tb = read_text(a), read_text(b)
            if name == ".regen-state" and digest is None:
                # An extracted pristine tree has no tarball digest to record.
                ta = "\n".join(l for l in ta.splitlines()
                               if not l.startswith("pristine_sha256 "))
                tb = "\n".join(l for l in tb.splitlines()
                               if not l.startswith("pristine_sha256 "))
            if ta != tb:
                say(f"check: {name} differs from a fresh regeneration (hand-edited?)")
                diffstats.append(name)
                rc = 1
        if rc:
            for name in diffstats:
                say(f"check: git diff --no-index {os.path.join(committed, name)} "
                    f"{os.path.join(gen, name)}")
                rc2, out = run(["git", "diff", "--no-index", "--exit-code", "--",
                                os.path.join(committed, name),
                                os.path.join(gen, name)])
                for line in out.splitlines()[:40]:
                    say(f"check:   {line}")
        else:
            # The per-file loop above is the authority: it compares every name in
            # either directory and normalises the one line (pristine_sha256) that
            # depends on whether --pristine was a tarball or an extraction.  A
            # directory-level `git diff --no-index` would re-compare that line raw
            # and so fail for the documented extraction input.
            say("check: series/ is byte-identical to a fresh regeneration "
                f"({len(got)} files compared)")
        return rc
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def cmd_audit(args):
    """Report only: excluded-path count, unassigned hunks, debris.  Writes nothing."""
    rows = load_manifest(args.manifest)
    paths = manifest_paths(rows)
    pats = load_excludes()
    if not os.path.isdir(args.pristine):
        fatal("--audit needs --pristine as an extracted directory")
    changed, deleted = audit(args.pristine, args.tree, pats)
    rc = 0
    extra = [p for p in changed if p not in paths]
    missing = [p for p in paths if p not in changed]
    say(f"audit: {len(changed)} changed paths inside the exclude filter, "
        f"{len(deleted)} deleted, manifest owns {len(paths)}")
    for p in extra:
        say(f"audit: unassigned path {p} (a new artifact class needs a pattern in "
            f"ci/exclude.txt, a new source change needs a manifest row)")
        rc = 1
    for p in missing:
        say(f"audit: manifest path with an empty tree diff {p}")
        rc = 1
    for p in deleted:
        say(f"audit: deleted path {p}")
        rc = 1
    workdir = tempfile.mkdtemp(prefix="r01-audit.")
    try:
        snap = snapshot(args.tree, paths, workdir)
        apply_tree_fixes(snap, os.path.join(REPO, "clean/tree-fixes.patch"))
        inv = build_inventory(rows, args.pristine, snap)
        for rel in paths:
            for hdr, body in inv[rel]["hunks"]:
                say(f"audit: hunk {rel} {hdr} {hunk_id(hdr, body)}")
        try:
            validate_claims(rows, inv)
            say(f"audit: all {sum(len(v['hunks']) for v in inv.values())} hunks have "
                f"exactly one owner")
        except Fatal as exc:
            say(f"audit: {exc}")
            rc = 1
        # Assertion 7, over what the series adds -- not over the release's own
        # text, which carries upstream "TODO"/"XXX"/".config" comments that are
        # not ours to scrub.  The snapshot has clean/tree-fixes.patch applied, so
        # a marker still present here is debris that would ship in a patch.
        for rel in paths:
            for hdr, body in inv[rel]["hunks"]:
                for line in added_lines(body):
                    m = FORBIDDEN.search(line)
                    if m:
                        say(f"audit: {rel} hunk {hunk_id(hdr, body)} adds "
                            f"{m.group(0)!r} ({line.strip()[:80]!r}); "
                            f"clean/tree-fixes.patch must scrub it")
                        rc = 1
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return rc


def requested_symbols(fragment):
    """The exact `CONFIG_x=v` lines a fragment asks for, in file order."""
    out = []
    for line in read_text(fragment).splitlines():
        line = line.strip()
        if line.startswith("CONFIG_") and "=" in line:
            out.append(line)
    return out


def cmd_verify(args):
    """The acceptance run: release -> apply -> am -> reproduce -> build.

    One scratch tree, built from the release tarball and nothing else, so the
    build cannot borrow a header or an object file from the lab tree.
    """
    work = tempfile.mkdtemp(prefix="r01-verify.")
    say(f"verify: work dir {work}")
    tree = os.path.join(work, "linux-7.3.5")
    if os.path.isdir(args.pristine):
        shutil.copytree(args.pristine, tree, symlinks=True)
        digest = None
    else:
        digest = sha256_file(args.pristine)
        with tarfile.open(args.pristine) as tf:
            tf.extractall(work, filter="data")
    if tree_version(tree) != "7.3.5":
        fatal(f"verify: {tree} is not 7.3.5")

    series = [l for l in read_text(os.path.join(args.out, "series")).splitlines()
              if l.strip() and not l.startswith("#")]
    gen = os.path.join(work, "series")
    os.makedirs(gen)
    args.out = gen
    rows, pristine, digest, snap, changed, deleted = prepare(args)
    shutil.copyfile(args.manifest, os.path.join(gen, "manifest.tsv"))
    build_series(rows, pristine, snap, gen)
    check_series_text(gen)

    env = dict(os.environ, GIT_AUTHOR_NAME="verify", GIT_AUTHOR_EMAIL="verify@local",
               GIT_COMMITTER_NAME="verify", GIT_COMMITTER_EMAIL="verify@local")
    git = ["git", "-c", "advice.detachedHead=false"]
    for cmd in (["init", "-q", "-b", "pristine"], ["add", "-A"],
                ["commit", "-q", "-m", "linux-7.3.5 release"]):
        rc, out = run(git + cmd, cwd=tree, env=env)
        if rc != 0:
            fatal(f"verify: git {cmd[0]} failed:\n{out}")
    rc, out = run(git + ["rev-parse", "HEAD"], cwd=tree, env=env)
    say(f"verify: scratch clone at {tree}, release commit {out.strip()}")

    paths = manifest_paths(rows)

    def reproduces(label):
        bad = [rel for rel in paths
               if lines_of(os.path.join(tree, rel)) != lines_of(os.path.join(snap, rel))]
        if bad:
            say(f"verify: FAIL reproduction after {label}:")
            for rel in bad:
                rc2, d = run(["diff", "-u", os.path.join(snap, rel),
                              os.path.join(tree, rel)])
                say(d[:2000])
            return False
        say(f"verify: PASS reproduction after {label}, {len(paths)} paths "
            f"byte-identical to the cleaned tree")
        return True

    # 1. git apply --check and apply, in series order.
    for name in series:
        patch = os.path.join(gen, name)
        rc, out = run(git + ["apply", "--check", patch], cwd=tree, env=env)
        if rc != 0:
            say(f"verify: FAIL git apply --check {name}\n{out}")
            return 1
        rc, out = run(git + ["apply", patch], cwd=tree, env=env)
        if rc != 0:
            say(f"verify: FAIL git apply {name}\n{out}")
            return 1
    say(f"verify: PASS git apply --check + apply, {len(series)} patches in series order")
    if not reproduces("git apply"):
        return 1

    # 2. git am the same series from the release state.
    # git apply leaves the files it created untracked; reset alone would keep
    # them and the new-file patches would then fail in git am.
    for cmd in (["reset", "-q", "--hard", "HEAD"], ["clean", "-q", "-fd"]):
        rc, out = run(git + cmd, cwd=tree, env=env)
        if rc != 0:
            fatal(f"verify: git {cmd[0]} failed:\n{out}")
    rc, out = run(git + ["status", "--porcelain"], cwd=tree, env=env)
    if out.strip():
        fatal(f"verify: the tree is not clean after reset:\n{out[:2000]}")
    say("verify: reset the scratch tree to the release state for git am")
    for name in series:
        rc, out = run(git + ["am", "--no-3way", os.path.join(gen, name)], cwd=tree, env=env)
        if rc != 0:
            run(git + ["am", "--abort"], cwd=tree, env=env)
            say(f"verify: FAIL git am {name}\n{out}")
            return 1
    rc, out = run(git + ["log", "--format=%h %s", "HEAD"], cwd=tree, env=env)
    lines = out.strip().splitlines()
    # git am commits on the branch it was started from, so the release commit is
    # the last line: the series is everything above it.
    commits = len(lines) - 1
    if commits != len(series):
        fatal(f"verify: git am produced {commits} commits for "
              f"{len(series)} patches")
    say(f"verify: PASS git am, {commits} commits on the release commit "
        f"{lines[-1] if lines else '?'}, head {lines[0] if lines else '?'}")
    if not reproduces("git am"):
        return 1

    # 3. Build gate.  The release defconfig does not enable the drivers the
    # series adds, so the fragment is merged first: without it the build would
    # compile the device trees and every touched driver would be dead text.
    if not args.cross_compile:
        say("verify: SKIP build (set R01_CROSS_COMPILE or --cross-compile)")
        return 0
    cc = args.cross_compile
    fragment = os.path.join(REPO, "ci/boot-config.fragment")
    merge = [os.path.join(tree, "scripts/kconfig/merge_config.sh"), "-m",
             "arch/riscv/configs/defconfig", fragment]
    for cmd in (merge,
                ["make", "ARCH=riscv", f"CROSS_COMPILE={cc}", "olddefconfig"],
                ["make", "ARCH=riscv", f"CROSS_COMPILE={cc}", "Image", "dtbs",
                 f"-j{args.jobs}"]):
        rc, out = run(cmd, cwd=tree, env=dict(os.environ, ARCH="riscv",
                                              CROSS_COMPILE=cc))
        say(f"verify: {'PASS' if rc == 0 else 'FAIL'} {' '.join(cmd)}")
        if rc != 0:
            say(out[-6000:])
            return 1
    config = os.path.join(tree, ".config")
    set_lines = set(read_text(config).split("\n"))
    for want in requested_symbols(fragment):
        if want not in set_lines:
            say(f"verify: FAIL ci/boot-config.fragment asked for {want} and "
                f"olddefconfig did not keep it (a dependency is unmet)")
            return 1
    say(f"verify: {len(requested_symbols(fragment))} fragment symbol(s) hold the "
        f"requested value in the built .config")
    # The whole-tree targets do not compile a module, and arch/riscv/configs/
    # defconfig has DRM=m, so build the directory of every owned path directly.
    # The list is derived from the manifest, not written out again: a patch that
    # adds a path adds its directory to this gate by itself.  (A plain
    # `make modules` cannot stand in: pristine 7.3.5's arch/riscv/kvm/vcpu.c
    # fails to compile with or without the series.)
    dirs = sorted({os.path.dirname(rel) + "/" for rel in paths})
    cmd = ["make", "ARCH=riscv", f"CROSS_COMPILE={cc}"] + dirs + [f"-j{args.jobs}"]
    rc, out = run(cmd, cwd=tree, env=dict(os.environ, ARCH="riscv",
                                          CROSS_COMPILE=cc))
    say(f"verify: {'PASS' if rc == 0 else 'FAIL'} make {len(dirs)} owned-object "
        f"directories")
    if rc != 0:
        say(out[-6000:])
        return 1
    for rel in ("arch/riscv/boot/Image",
                "arch/riscv/boot/dts/allwinner/sun20i-d1-clockworkpi-uconsole.dtb",
                "arch/riscv/boot/dts/allwinner/sun20i-d1-clockworkpi-uconsole-bt.dtb"):
        path = os.path.join(tree, rel)
        if not os.path.exists(path):
            say(f"verify: FAIL build did not produce {rel}")
            return 1
        say(f"verify: artefact {rel} {os.path.getsize(path)} bytes")
    say("verify: PASS build (Image dtbs)")
    say(f"verify: scratch tree kept at {tree}")
    return 0


# ---------------------------------------------------------------- entry point

def main(argv):
    ap = argparse.ArgumentParser(prog="regen.sh", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pristine", default=os.environ.get("R01_PRISTINE"),
                    help="linux-7.3.5 release tarball or its extraction")
    ap.add_argument("--tree", default=os.environ.get("R01_TREE"),
                    help="the modified kernel tree (read-only)")
    ap.add_argument("--manifest", default=os.path.join(REPO, "series/manifest.tsv"))
    ap.add_argument("--out", default=os.path.join(REPO, "series"))
    ap.add_argument("--check", action="store_true", help="verify series/ is unedited")
    ap.add_argument("--audit", action="store_true", help="report only, write nothing")
    ap.add_argument("--verify", action="store_true", help="full section 6 run")
    ap.add_argument("--cross-compile", default=os.environ.get("R01_CROSS_COMPILE"))
    ap.add_argument("--jobs", default=os.environ.get("R01_JOBS", "16"))
    args = ap.parse_args(argv)
    if not args.pristine:
        ap.error("--pristine is required (or set R01_PRISTINE)")
    if not args.tree:
        ap.error("--tree is required (or set R01_TREE)")
    try:
        if args.audit:
            return cmd_audit(args)
        if args.check:
            return cmd_check(args)
        if args.verify:
            return cmd_verify(args)
        return cmd_regen(args)
    except Fatal as exc:
        print(f"regen: fatal: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
